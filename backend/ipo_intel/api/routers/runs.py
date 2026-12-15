"""Research runs: start/list/detail/cancel + SSE event stream (DB-polled) and polling fallback."""
from __future__ import annotations

import asyncio
import json
import importlib
import logging
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from ...contracts import AgentEnvelope, ResearchPlan
from ...db import models as m
from ...db.session import SessionLocal
from .. import queries
from ..deps import effective, get_db, get_db_url, lazy, llm_configured, load_overrides, num
from ..schemas import RunDetail, RunIn, RunSummary, TaskOut

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["runs"])

POLL_SECONDS = 0.5          # module-level so tests can speed it up
PING_SECONDS = 15
TERMINAL_EVENTS = {"run.completed", "run.failed"}
TERMINAL_RUN_STATUS = {"succeeded", "failed", "cancelled", "partial", "blocked"}


def _need_run(db: Session, run_id: int) -> m.ResearchRun:
    r = db.get(m.ResearchRun, run_id)
    if r is None:
        raise HTTPException(404, f"run {run_id} not found")
    return r


@router.post("/runs", status_code=201)
def start_run(body: RunIn, db: Session = Depends(get_db), db_url: str = Depends(get_db_url)) -> dict[str, int]:
    if body.ipo_id is not None and db.get(m.IPO, body.ipo_id) is None:
        raise HTTPException(404, f"ipo {body.ipo_id} not found")
    fn = lazy("ipo_intel.agents.runtime", "start_run")
    budget = body.budget_usd if body.budget_usd is not None else load_overrides().get("run_budget_usd")
    run_id = fn(body.query, ipo_id=body.ipo_id, mode=body.mode, budget_usd=budget, db_url=db_url)
    return {"run_id": int(run_id)}


@router.post("/discover/upcoming", status_code=201)
def discover_upcoming(db_url: str = Depends(get_db_url)) -> dict[str, int]:
    rt = lazy("ipo_intel.agents.runtime")
    if not rt.llm_configured():
        raise HTTPException(409, "LLM not configured: set ANTHROPIC_API_KEY (or an `ant` profile) in the server "
                                 "environment. Discovery needs Claude web research and cannot run without it.")
    if not effective("web_research_enabled"):
        raise HTTPException(409, "web research is disabled in settings (web_research_enabled=false)")
    return {"run_id": int(rt.start_discovery(db_url=db_url))}


@router.get("/runs", response_model=list[RunSummary])
def list_runs(limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)) -> list[RunSummary]:
    runs = list(db.execute(select(m.ResearchRun).order_by(m.ResearchRun.created_at.desc(), m.ResearchRun.id.desc())
                           .limit(limit)).scalars())
    return queries.run_summaries(db, runs)


@router.get("/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: int, db: Session = Depends(get_db), db_url: str = Depends(get_db_url)) -> RunDetail:
    r = _need_run(db, run_id)
    if r.mode == "external" and r.status not in TERMINAL_RUN_STATUS:
        try:  # claimed external tasks whose worker went silent are shown as stalled, never as running
            importlib.import_module("ipo_intel.agents.external").sweep_stalled(run_id, db_url)
            db.expire_all()
        except Exception as e:  # noqa: BLE001
            log.warning("external stall sweep skipped: %s", e)
    base = queries.run_summaries(db, [r])[0]
    tasks = db.execute(select(m.AgentTask).where(m.AgentTask.run_id == run_id).order_by(m.AgentTask.id)).scalars().all()
    tasks_out = []
    for t in tasks:
        env = None
        if t.envelope:
            try:
                env = AgentEnvelope.model_validate(t.envelope)
            except Exception as e:
                log.warning("task %s envelope does not match contract: %s", t.id, e)
        tasks_out.append(TaskOut(id=t.id, key=t.key, role=t.role, task_type=t.task_type, title=t.title,
                                 objective=t.objective, depends_on=[str(x) for x in (t.depends_on or [])],
                                 executor=t.executor, model=t.model, status=t.status, progress=num(t.progress),
                                 weight=num(t.weight), attempt=t.attempt, started_at=t.started_at,
                                 finished_at=t.finished_at, heartbeat_at=t.last_heartbeat_at, error=t.error, envelope=env))
    plan = None
    planner = None
    if r.plan:
        try:
            plan = ResearchPlan.model_validate({k: v for k, v in r.plan.items() if k in ("rationale", "tasks")})
        except Exception as e:
            log.warning("run %s plan does not match contract: %s", run_id, e)
        planner = r.plan.get("planner")
    if planner is None:
        ev = db.execute(select(m.AgentEvent.payload).where(m.AgentEvent.run_id == run_id,
                                                            m.AgentEvent.type == "plan.proposed")
                        .order_by(m.AgentEvent.id.desc()).limit(1)).scalar()
        planner = (ev or {}).get("planner")
    if planner not in ("llm", "rules"):
        planner = None
    usage: dict[str, dict[str, float | int]] = {}
    for model, calls, i, o, c in db.execute(
            select(m.LLMCall.model, func.count(), func.sum(m.LLMCall.input_tokens), func.sum(m.LLMCall.output_tokens),
                   func.sum(m.LLMCall.cost_usd)).where(m.LLMCall.run_id == run_id).group_by(m.LLMCall.model)):
        usage[model] = {"calls": int(calls), "input_tokens": int(i or 0), "output_tokens": int(o or 0),
                        "cost_usd": float(c or 0.0)}
    return RunDetail(**base.model_dump(), plan=plan, planner=planner, tasks=tasks_out, usage_by_model=usage,
                     budget_usd=num(r.budget_usd), error=r.error)


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: int, db: Session = Depends(get_db), db_url: str = Depends(get_db_url)) -> dict[str, str]:
    _need_run(db, run_id)
    fn = lazy("ipo_intel.agents.runtime", "cancel_run")
    return {"status": str(fn(run_id, db_url=db_url))}


# ------------------------------------------------------------------ events
def _parse_id(v: str | int | None) -> int:
    try:
        return max(int(v), 0) if v is not None and str(v).strip() != "" else 0
    except ValueError:
        raise HTTPException(400, f"invalid event id: {v!r}")


def _fetch(db_url: str, events_after: Any, run_id: int, after: int) -> tuple[list[dict[str, Any]], str | None]:
    """One short-lived session per poll: run status first, then the events after `after`."""
    with SessionLocal(db_url)() as s:
        status = s.execute(select(m.ResearchRun.status).where(m.ResearchRun.id == run_id)).scalar()
        evs = events_after(s, run_id, after)
        return [e.model_dump(mode="json") if hasattr(e, "model_dump") else dict(e) for e in evs], status


@router.get("/runs/{run_id}/events.json")
def events_json(run_id: int, after: int = Query(0, ge=0), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    _need_run(db, run_id)
    events_after = lazy("ipo_intel.agents.events", "events_after")
    return [e.model_dump(mode="json") if hasattr(e, "model_dump") else dict(e) for e in events_after(db, run_id, after)]


@router.get("/runs/{run_id}/events")
async def events_sse(run_id: int, after: int | None = Query(None, ge=0),
                     last_event_id: str | None = Header(None, alias="Last-Event-ID"),
                     db: Session = Depends(get_db), db_url: str = Depends(get_db_url)) -> EventSourceResponse:
    _need_run(db, run_id)
    events_after = lazy("ipo_intel.agents.events", "events_after")   # 503 before the stream starts if missing
    db.close()
    cursor = _parse_id(last_event_id) if last_event_id not in (None, "") else _parse_id(after)

    async def gen() -> AsyncIterator[dict[str, Any]]:
        nonlocal cursor
        while True:
            events, status = await asyncio.to_thread(_fetch, db_url, events_after, run_id, cursor)
            for e in events:
                cursor = max(cursor, int(e["id"]))
                yield {"id": str(e["id"]), "event": str(e["type"]), "data": json.dumps(e)}
                if e["type"] in TERMINAL_EVENTS:
                    return
            if not events and status in TERMINAL_RUN_STATUS:
                return   # run is finished and fully drained (e.g. resumed after the terminal event was already seen)
            await asyncio.sleep(POLL_SECONDS)

    return EventSourceResponse(gen(), ping=PING_SECONDS, headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
