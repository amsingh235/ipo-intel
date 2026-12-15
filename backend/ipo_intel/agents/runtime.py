"""Public entry points of the agent runtime (BUILD_PLAN §4.4).

    llm_configured() -> bool
    start_run(query, *, ipo_id=None, mode="full", budget_usd=None, db_url=None) -> run_id   (background thread)
    start_discovery(*, db_url=None) -> run_id
    cancel_run(run_id, *, db_url=None) -> status string
    recover_stalled(db_url=None) -> number of tasks marked 'stalled'

Helpers for callers: join(run_id, timeout) waits for an in-process run; planner_of(plan_json) -> "llm"|"rules".
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from ..config import settings
from ..contracts import EventType
from ..db import session_scope
from ..db.models import AgentEvent, AgentTask, ResearchRun
from . import client
from .errors import AWAITING_WORKER
from .events import emit
from .executor import RunExecutor, active
from .util import aware, utcnow

log = logging.getLogger(__name__)

MODES = ("full", "code_only", "external")
EXTERNAL_ENV = "IPO_EXTERNAL_WORKER"
TERMINAL_RUN = ("succeeded", "partial", "failed", "cancelled", "blocked")
_threads: dict[int, threading.Thread] = {}
_threads_lock = threading.Lock()


def llm_configured() -> bool:
    """True iff Claude calls can be made (the SDK resolves credentials; nothing is revealed)."""
    return client.llm_configured()


def _launch(ex: RunExecutor) -> threading.Thread:
    t = threading.Thread(target=ex.execute, name=f"ipo-run-{ex.run_id}", daemon=True)
    ex.thread = t
    with _threads_lock:
        _threads[ex.run_id] = t
    t.start()
    return t


def effective_mode(mode: str) -> str:
    """`full` becomes `external` when no Claude credentials exist and IPO_EXTERNAL_WORKER=1."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if mode == "full" and os.environ.get(EXTERNAL_ENV) == "1" and not llm_configured():
        return "external"
    return mode


def create_run(query: str, *, ipo_id: int | None = None, mode: str = "full", budget_usd: float | None = None,
               db_url: str | None = None) -> int:
    """Insert the research_run row (status 'created') and emit run.created. Does not execute anything."""
    mode = effective_mode(mode)
    query = (query or "").strip()
    if not query and ipo_id is None:
        raise ValueError("query or ipo_id is required")
    budget = float(budget_usd if budget_usd is not None else settings().run_budget_usd)
    if not budget > 0:
        raise ValueError("budget_usd must be positive")
    with session_scope(db_url) as s:
        run = ResearchRun(query=query or f"ipo:{ipo_id}", ipo_id=ipo_id, mode=mode, status="created",
                          budget_usd=budget)
        s.add(run)
        s.flush()
        run_id = run.id
        emit(s, run_id, EventType.RUN_CREATED, payload={"query": run.query, "ipo_id": ipo_id, "mode": mode,
                                                        "budget_usd": budget, "llm_configured": llm_configured()})
    return run_id


def start_run(query: str, *, ipo_id: int | None = None, mode: str = "full", budget_usd: float | None = None,
              db_url: str | None = None, **executor_opts: Any) -> int:
    """Create a research run and execute it in a background thread. Returns the run id immediately.
    mode: full | code_only | external (LLM tasks wait for a Claude Code worker; see agents/external.py)."""
    run_id = create_run(query, ipo_id=ipo_id, mode=mode, budget_usd=budget_usd, db_url=db_url)
    _launch(RunExecutor(run_id, db_url=db_url, **executor_opts))
    return run_id


def start_discovery(*, db_url: str | None = None) -> int:
    from .discovery import start_discovery as _start
    return _start(db_url=db_url)


def join(run_id: int, timeout: float | None = None) -> bool:
    """Wait for an in-process run thread to finish. True if finished (or not running here)."""
    with _threads_lock:
        t = _threads.get(run_id)
    if t is None:
        return True
    t.join(timeout)
    return not t.is_alive()


def cancel_run(run_id: int, *, db_url: str | None = None) -> str:
    """Request cancellation. In-process runs stop at their next checkpoint ("cancelling"); orphaned runs are
    marked cancelled immediately. Terminal runs are left as they are (their status is returned)."""
    ex = active(run_id)
    if ex is not None:
        ex.request_cancel()
        with session_scope(db_url) as s:
            emit(s, run_id, EventType.RUN_STATUS, payload={"status": "cancelling", "detail": "cancel requested"})
        return "cancelling"
    with session_scope(db_url) as s:
        run = s.get(ResearchRun, run_id)
        if run is None:
            raise LookupError(f"run {run_id} not found")
        if run.status in TERMINAL_RUN:
            return run.status
        tasks = [t for t in s.execute(select(AgentTask).where(
            AgentTask.run_id == run_id, AgentTask.status.in_(("queued", "running", "blocked")))).scalars().all()
            if t.status != "blocked" or t.error == AWAITING_WORKER]
        now = utcnow()
        for t in tasks:
            t.status, t.error, t.finished_at = "cancelled", "run cancelled", now
            emit(s, run_id, EventType.TASK_SKIPPED, task_id=t.id, payload={"status": "cancelled",
                                                                          "reason": "run cancelled"})
        run.status, run.finished_at, run.error = "cancelled", now, "cancelled by user"
        emit(s, run_id, EventType.RUN_STATUS, payload={"status": "cancelled"})
        emit(s, run_id, EventType.RUN_COMPLETED, payload={"status": "cancelled", "cost_usd": run.cost_usd,
                                                          "error": run.error})
    return "cancelled"


def recover_stalled(db_url: str | None = None) -> int:
    """Called on API startup. Running tasks whose heartbeat is older than settings().task_stall_seconds become
    'stalled'; non-terminal runs with no live executor and no recent activity are closed as 'failed'."""
    cutoff = utcnow() - timedelta(seconds=settings().task_stall_seconds)
    n = 0
    with session_scope(db_url) as s:
        # 1. find orphaned runs first (before this recovery writes any event of its own)
        orphans = []
        for run in s.execute(select(ResearchRun).where(ResearchRun.status.in_(("created", "planning", "running"))))\
                .scalars().all():
            if active(run.id) is not None:
                continue
            fresh = s.execute(select(func.count()).select_from(AgentTask).where(
                AgentTask.run_id == run.id, AgentTask.status == "running",
                AgentTask.last_heartbeat_at >= cutoff)).scalar()
            last_ev = aware(s.execute(select(func.max(AgentEvent.ts)).where(AgentEvent.run_id == run.id)).scalar())
            if not fresh and (last_ev is None or last_ev < cutoff):
                orphans.append(run)
        # 2. running tasks with stale heartbeats -> stalled
        ext_cutoff = utcnow() - timedelta(seconds=settings().external_stall_seconds)
        ext_runs = set(s.execute(select(ResearchRun.id).where(ResearchRun.mode == "external")).scalars().all())
        for t in s.execute(select(AgentTask).where(AgentTask.status == "running")).scalars().all():
            if active(t.run_id) is not None:
                continue
            last = aware(t.last_heartbeat_at) or aware(t.started_at)
            if last is None or last < (ext_cutoff if t.run_id in ext_runs else cutoff):
                t.status, t.finished_at = "stalled", utcnow()
                t.error = (f"no heartbeat since {last.isoformat() if last else 'start'} "
                           "(worker or executor stopped, e.g. process restart)")
                emit(s, t.run_id, EventType.TASK_STALLED, task_id=t.id, payload={"status": "stalled",
                                                                                "reason": t.error})
                n += 1
        # 3. close orphaned runs honestly
        for run in orphans:
            if run.mode == "external":
                continue      # external runs wait for a worker; `external finish` closes them
            for t in s.execute(select(AgentTask).where(AgentTask.run_id == run.id,
                                                       AgentTask.status == "queued")).scalars().all():
                t.status, t.error, t.finished_at = "cancelled", "run interrupted: executor stopped", utcnow()
                emit(s, run.id, EventType.TASK_SKIPPED, task_id=t.id, payload={"status": "cancelled",
                                                                              "reason": t.error})
            run.status, run.finished_at = "failed", utcnow()
            run.error = "executor stopped before the run finished (process restart); see task statuses"
            emit(s, run.id, EventType.RUN_FAILED, payload={"status": "failed", "error": run.error})
    return n


def planner_of(plan: dict | None) -> str | None:
    """'llm' | 'rules' for RunDetail.planner (stored in research_run.plan['planner'])."""
    return (plan or {}).get("planner")
