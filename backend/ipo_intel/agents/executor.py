"""DAG executor: runs a validated ResearchPlan on a thread pool, persisting every state change first and then
emitting an event (events.emit).

Task lifecycle: queued -> running -> succeeded | failed | skipped | blocked | stalled | cancelled.
- A task starts only when all its dependencies are terminal. If a *required* dependency did not succeed, the task
  is skipped with the reason; soft dependencies only order work.
- LLM tasks are blocked (never "running") when Claude is not configured, the account is unavailable, or the run
  budget is exhausted; code tasks still run for real.
- Heartbeats come only from live work (progress, tool calls, stream events). The watchdog marks a running task
  'stalled' when its last heartbeat is older than settings().task_stall_seconds, asks it to stop, and discards a
  late result (with a warning). Nothing advances on a timer.
- Cancellation: queued tasks are cancelled immediately; running tasks stop at their next checkpoint.
- Budget: once the run's recorded cost reaches its budget, no further LLM task is started (reason recorded).
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, update

from ..config import settings
from ..contracts import AgentEnvelope, EventType
from ..db import session_scope
from ..db.models import AgentTask, LLMCall, ResearchRun
from .catalogue import CATALOGUE, TaskSpec
from .client import CallScope, llm_configured, route
from .context import DepResult, RunState, TaskContext
from .errors import AWAITING_WORKER, NOT_CONFIGURED, BudgetExhausted, LLMUnavailable, TaskOutcome, import_module
from .events import emit
from .planner import PlanOutcome, make_plan, planning_context
from .util import aware, utcnow
from . import discovery as _discovery, synthesis as _synthesis, tasks_code as _tc, tasks_llm as _tl, \
    verify as _verify

# Task modules are imported here, in the importing (main) thread, so worker threads never race on them.
_PREIMPORTED = (_discovery, _synthesis, _tc, _tl, _verify)

log = logging.getLogger(__name__)

TERMINAL = frozenset({"succeeded", "failed", "skipped", "blocked", "stalled", "cancelled"})
EVENT_FOR = {"succeeded": EventType.TASK_COMPLETED, "failed": EventType.TASK_FAILED,
             "skipped": EventType.TASK_SKIPPED, "blocked": EventType.TASK_BLOCKED,
             "stalled": EventType.TASK_STALLED, "cancelled": EventType.TASK_SKIPPED}
DEFAULT_WORKERS = 4
DEFERRED_EXTERNAL = frozenset({"assemble_report"})   # external runs assemble the report only on `finish`

ACTIVE: dict[int, "RunExecutor"] = {}
ACTIVE_LOCK = threading.Lock()


@dataclass
class TaskRec:
    key: str
    id: int
    spec: TaskSpec
    deps: list[str]
    title: str
    objective: str
    params: dict
    status: str = "queued"
    error: str | None = None


class RunExecutor:
    def __init__(self, run_id: int, *, db_url: str | None = None, max_workers: int = DEFAULT_WORKERS,
                 stall_seconds: float | None = None, tick_s: float = 0.2, plan: PlanOutcome | None = None,
                 resume: bool = False, finishing: bool = False):
        self.run_id = run_id
        self.resume = resume                 # continue an existing run from the DB (external worker mode)
        self.finishing = finishing           # external mode: run deferred tasks and finalize
        self.external = False
        self.transitions = 0                 # state changes made by this executor instance
        self.db_url = db_url
        self.max_workers = max(1, max_workers)
        self.stall_seconds = float(stall_seconds if stall_seconds is not None else settings().task_stall_seconds)
        self.tick_s = tick_s
        self.preset_plan = plan
        self.state: RunState | None = None
        self.tasks: dict[str, TaskRec] = {}
        self.order: list[str] = []
        self.ctxs: dict[str, TaskContext] = {}
        self.futures: dict[Future, str] = {}
        self.abandoned: dict[Future, str] = {}
        self.cancel = threading.Event()
        self.started = time.monotonic()
        self.planner = "rules"
        self._cancel_done = False
        self._last_poll = 0.0
        self.thread: threading.Thread | None = None

    # ------------------------------------------------------------------ small DB helpers
    def _emit(self, type: EventType, payload: dict, task_id: int | None = None) -> None:
        with session_scope(self.db_url) as s:
            emit(s, self.run_id, type, task_id=task_id, payload=payload)

    def _set_run(self, **values: Any) -> None:
        with session_scope(self.db_url) as s:
            s.execute(update(ResearchRun).where(ResearchRun.id == self.run_id).values(**values))

    def _finish_task(self, rec: TaskRec, status: str, reason: str | None, *, from_status: str,
                     envelope: dict | None = None, extra: dict | None = None) -> bool:
        """Conditional transition (from_status -> status) + event. Returns False if the row had moved on."""
        vals: dict[str, Any] = {"status": status, "error": reason, "finished_at": utcnow()}
        if envelope is not None:
            vals["envelope"] = envelope
        if status == "succeeded":
            vals["progress"] = 1.0
        with session_scope(self.db_url) as s:
            n = s.execute(update(AgentTask).where(AgentTask.id == rec.id, AgentTask.status == from_status)
                          .values(**vals)).rowcount
            if n:
                payload = {"status": status, "task_type": rec.spec.task_type, "reason": reason, **(extra or {})}
                emit(s, self.run_id, EVENT_FOR[status], task_id=rec.id, payload=payload)
        if n:
            rec.status, rec.error = status, reason
        return bool(n)

    # ------------------------------------------------------------------ lifecycle
    def execute(self) -> None:
        with ACTIVE_LOCK:
            ACTIVE[self.run_id] = self
        try:
            if self.resume:
                self._load_existing()
            else:
                self._setup()
            self._loop()
            if self.external and not self.finishing and self._outstanding():
                self._await_worker()
            else:
                self._finalize()
        except Exception as e:  # noqa: BLE001 - the run must end in an honest terminal state
            log.exception("run %s executor crashed", self.run_id)
            self._crash(f"executor error: {type(e).__name__}: {e}")
        finally:
            with ACTIVE_LOCK:
                ACTIVE.pop(self.run_id, None)

    def _setup(self) -> None:
        with session_scope(self.db_url) as s:
            run = s.get(ResearchRun, self.run_id)
            if run is None:
                raise RuntimeError(f"research run {self.run_id} not found")
            self.state = RunState(run_id=run.id, db_url=self.db_url, query=run.query, mode=run.mode,
                                  ipo_id=run.ipo_id, cancel=self.cancel)
            self.external = run.mode == "external"
            budget, mode, query = run.budget_usd, run.mode, run.query
            run.status, run.started_at = "planning", utcnow()
            emit(s, self.run_id, EventType.RUN_STATUS, payload={"status": "planning"})
        self._monthly_check()
        context: dict = {}
        if self.preset_plan is None:
            with session_scope(self.db_url) as s:
                context = planning_context(s, self.state.ipo_id, query)
            outcome = make_plan(CallScope(run_id=self.run_id, db_url=self.db_url, purpose="planner",
                                          should_stop=self.cancel.is_set),
                                query=query, mode=mode, context=context, budget_usd=budget,
                                use_llm=llm_configured() and not self.external)
        else:
            outcome = self.preset_plan
        self.planner = outcome.planner
        plan_json = {**outcome.plan.model_dump(mode="json"), "planner": outcome.planner,
                     "planner_note": outcome.note, "rejected": [r.as_dict() for r in outcome.rejected],
                     "context": context}
        llm_ok = llm_configured()
        with session_scope(self.db_url) as s:
            run = s.get(ResearchRun, self.run_id)
            run.plan = plan_json
            emit(s, self.run_id, EventType.PLAN_PROPOSED, payload={
                "planner": outcome.planner, "rationale": outcome.plan.rationale, "note": outcome.note,
                "tasks": [{"key": t.key, "task_type": t.task_type, "role": t.role.value, "depends_on": t.depends_on,
                           "title": t.title, "executor": CATALOGUE[t.task_type].executor, "weight": t.weight}
                          for t in outcome.plan.tasks],
                "rejected": [r.as_dict() for r in outcome.rejected]})
            for r in outcome.rejected:
                emit(s, self.run_id, EventType.PLAN_NODE_REJECTED, payload=r.as_dict())
            for t in outcome.plan.tasks:
                sp = CATALOGUE[t.task_type]
                model = route(sp.tier)[0] if sp.executor == "llm" and sp.tier and not self.external else None
                row = AgentTask(run_id=self.run_id, key=t.key, role=sp.role.value, task_type=t.task_type,
                                title=t.title, objective=t.objective, depends_on=list(t.depends_on),
                                executor=sp.executor, model=model, status="queued", weight=t.weight, progress=0.0)
                s.add(row)
                s.flush()
                self.tasks[t.key] = TaskRec(t.key, row.id, sp, list(t.depends_on), t.title, t.objective,
                                            dict(t.params or {}))
                self.order.append(t.key)
                emit(s, self.run_id, EventType.TASK_QUEUED, task_id=row.id, payload={
                    "status": "queued", "task_type": t.task_type, "role": sp.role.value, "executor": sp.executor,
                    "model": model, "depends_on": list(t.depends_on), "weight": t.weight})
            run.status = "running"
            emit(s, self.run_id, EventType.RUN_STATUS, payload={"status": "running", "planner": outcome.planner,
                                                                "tasks": len(outcome.plan.tasks)})
        if not llm_ok and not self.external:
            self._block_llm(NOT_CONFIGURED)

    def _load_existing(self) -> None:
        """Rebuild executor state from the DB (external mode: `advance` / `finish` in a later process)."""
        with session_scope(self.db_url) as s:
            run = s.get(ResearchRun, self.run_id)
            if run is None:
                raise RuntimeError(f"research run {self.run_id} not found")
            self.state = RunState(run_id=run.id, db_url=self.db_url, query=run.query, mode=run.mode,
                                  ipo_id=run.ipo_id, cancel=self.cancel)
            self.external = run.mode == "external"
            plan = run.plan or {}
            self.planner = plan.get("planner") or "rules"
            ptasks = {t.get("key"): t for t in plan.get("tasks") or []}
            rows = s.execute(select(AgentTask).where(AgentTask.run_id == self.run_id).order_by(AgentTask.id)).scalars().all()
            by_key = {t.key: t for t in rows}
            order = [k for k in ptasks if k in by_key] + [t.key for t in rows if t.key not in ptasks]
            for k in order:
                t = by_key[k]
                self.tasks[k] = TaskRec(k, t.id, CATALOGUE[t.task_type], list(t.depends_on or []), t.title,
                                        t.objective or "", dict((ptasks.get(k) or {}).get("params") or {}),
                                        status=t.status, error=t.error)
                self.order.append(k)
                if t.task_type == "load_documents" and t.status == "succeeded" and t.envelope:
                    docs = ((t.envelope.get("output") or {}).get("documents") or [])
                    self.state.document_ids.update(int(d["document_id"]) for d in docs)

    def _awaiting(self, rec: TaskRec) -> bool:
        return self.external and rec.status == "blocked" and rec.error == AWAITING_WORKER

    def _done(self, rec: TaskRec) -> bool:
        return rec.status in TERMINAL and not self._awaiting(rec)

    def _outstanding(self) -> list[str]:
        return [k for k in self.order if not self._done(self.tasks[k])]

    def _await_worker(self) -> None:
        awaiting = [k for k in self.order if self._awaiting(self.tasks[k])]
        running = [k for k in self.order if self.tasks[k].status == "running"]
        status = "running" if running else "awaiting_worker"
        with session_scope(self.db_url) as s:
            run = s.get(ResearchRun, self.run_id)
            if run.status == status and not self.transitions:
                return
            run.status = status
            emit(s, self.run_id, EventType.RUN_STATUS, payload={
                "status": status, "awaiting_worker": awaiting, "claimed": running,
                "detail": "LLM tasks wait for an external Claude Code worker; nothing runs until one claims them"})

    def _monthly_check(self) -> None:
        start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        with session_scope(self.db_url) as s:
            mtd = s.execute(select(func.coalesce(func.sum(LLMCall.cost_usd), 0.0))
                            .where(LLMCall.created_at >= start)).scalar() or 0.0
        cap = settings().monthly_budget_usd
        if mtd >= cap:
            self._emit(EventType.WARNING, {"kind": "monthly_soft_cap", "month_to_date_cost_usd": round(mtd, 4),
                                           "monthly_budget_usd": cap,
                                           "detail": "monthly soft cap reached (warning only; the per-run cap "
                                                     "still applies)"})

    def _block_llm(self, reason: str) -> None:
        if self.external:
            return
        for key in self.order:
            rec = self.tasks[key]
            if rec.status == "queued" and rec.spec.executor == "llm":
                self._finish_task(rec, "blocked", reason, from_status="queued")

    # ------------------------------------------------------------------ main loop
    def _loop(self) -> None:
        pool = ThreadPoolExecutor(max_workers=self.max_workers * 2, thread_name_prefix=f"ipo-run{self.run_id}")
        try:
            while True:
                self._poll_external()
                if self.cancel.is_set() and not self._cancel_done:
                    self._cancel_all()
                self._check_budget()
                self._collect()
                self._watchdog()
                progressed = self._dispatch(pool) if not self.cancel.is_set() else 0
                self.transitions += progressed
                queued = [k for k in self.order if self.tasks[k].status == "queued"]
                if not self.futures and not queued:
                    break
                if not self.futures and self.external and not progressed:
                    break        # the rest waits for an external worker (or for `finish`)
                if not self.futures and queued and self._busy() >= self.max_workers * 2:
                    for k in queued:
                        self._finish_task(self.tasks[k], "blocked", "worker pool exhausted by stalled tasks",
                                          from_status="queued")
                    continue
                if self.futures:
                    wait(list(self.futures), timeout=self.tick_s, return_when=FIRST_COMPLETED)
                else:
                    time.sleep(self.tick_s)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _busy(self) -> int:
        return sum(1 for f in list(self.futures) + list(self.abandoned) if not f.done())

    def _poll_external(self) -> None:
        now = time.monotonic()
        if now - self._last_poll < 1.0:
            return
        self._last_poll = now
        with session_scope(self.db_url) as s:
            st = s.execute(select(ResearchRun.status).where(ResearchRun.id == self.run_id)).scalar()
        if st == "cancelled" and not self.cancel.is_set():
            self.cancel.set()

    def _cancel_all(self) -> None:
        self._cancel_done = True
        for key in self.order:
            rec = self.tasks[key]
            if rec.status == "queued":
                self._finish_task(rec, "cancelled", "run cancelled", from_status="queued")
        for ctx in self.ctxs.values():
            ctx.request_stop("cancelled", "run cancelled")

    def _check_budget(self) -> None:
        if self.state.budget_exhausted:
            return
        with session_scope(self.db_url) as s:
            row = s.execute(select(ResearchRun.cost_usd, ResearchRun.budget_usd)
                            .where(ResearchRun.id == self.run_id)).first()
        if row and row[1] is not None and float(row[0] or 0) >= float(row[1]):
            self.state.budget_exhausted = f"run budget exhausted: spent ${float(row[0]):.4f} of ${float(row[1]):.2f}"
            self._emit(EventType.WARNING, {"kind": "budget_exhausted", "detail": self.state.budget_exhausted,
                                           "action": "no further LLM tasks will be started"})
            self._block_llm(self.state.budget_exhausted)

    def _dispatch(self, pool: ThreadPoolExecutor) -> int:
        """Start / skip / block every queued task whose dependencies are done. Returns transitions made."""
        progressed = 0
        for key in self.order:
            rec = self.tasks[key]
            if rec.status != "queued":
                continue
            dep_recs = [self.tasks[d] for d in rec.deps if d in self.tasks]
            if any(not self._done(d) for d in dep_recs):
                continue
            bad = [d for d in dep_recs if d.spec.task_type in rec.spec.requires and d.status != "succeeded"]
            if bad:
                d = bad[0]
                self._finish_task(rec, "skipped", f"dependency '{d.key}' {d.status}: {d.error or 'no reason'}",
                                  from_status="queued")
                progressed += 1
                continue
            if rec.spec.executor == "llm":
                if self.external:
                    self._finish_task(rec, "blocked", AWAITING_WORKER, from_status="queued",
                                      extra={"executor": "claude_code", "claimable": True})
                    progressed += 1
                    continue
                reason = (None if llm_configured() else NOT_CONFIGURED) or self.state.llm_unavailable \
                    or self.state.budget_exhausted
                if reason:
                    self._finish_task(rec, "blocked", reason, from_status="queued")
                    progressed += 1
                    continue
            if self.external and not self.finishing and rec.spec.task_type in DEFERRED_EXTERNAL:
                continue
            if len(self.futures) >= self.max_workers or self._busy() >= self.max_workers * 2:
                return progressed
            ctx = TaskContext(self.state, task_id=rec.id, key=rec.key, spec=rec.spec, title=rec.title,
                              objective=rec.objective, params=rec.params, deps=self._dep_results(rec))
            rec.status = "running"
            self.ctxs[key] = ctx
            self.futures[pool.submit(self._work, ctx)] = key
            progressed += 1
        return progressed

    def _dep_results(self, rec: TaskRec) -> dict[str, DepResult]:
        ids = {self.tasks[d].id: d for d in rec.deps if d in self.tasks}
        if not ids:
            return {}
        with session_scope(self.db_url) as s:
            rows = s.execute(select(AgentTask).where(AgentTask.id.in_(list(ids)))).scalars().all()
            return {t.key: DepResult(t.key, t.task_type, t.status, t.envelope, t.error) for t in rows}

    def _work(self, ctx: TaskContext) -> tuple[str, dict | None, str | None, BaseException | None]:
        """Runs in a pool thread."""
        now = utcnow()
        with session_scope(self.db_url) as s:
            n = s.execute(update(AgentTask).where(AgentTask.id == ctx.task_id, AgentTask.status == "queued")
                          .values(status="running", started_at=now, last_heartbeat_at=now, progress=0.0)).rowcount
            if n:
                emit(s, self.run_id, EventType.TASK_STARTED, task_id=ctx.task_id,
                     payload={"status": "running", "task_type": ctx.spec.task_type, "executor": ctx.spec.executor})
        if not n:
            return "noop", None, "task was no longer queued", None
        try:
            mod, fn = ctx.spec.fn.split(":")
            env = getattr(import_module(mod), fn)(ctx)
            if not isinstance(env, AgentEnvelope):
                raise TypeError(f"task returned {type(env).__name__}, expected AgentEnvelope")
            env.usage = ctx.usage
            return "succeeded", env.model_dump(mode="json"), None, None
        except TaskOutcome as e:
            return e.status, None, e.reason, e
        except Exception as e:  # noqa: BLE001 - recorded verbatim as the failure reason
            log.exception("task %s/%s failed", self.run_id, ctx.key)
            return "failed", None, f"{type(e).__name__}: {e}", e

    def _collect(self) -> None:
        for fut in [f for f in self.futures if f.done()]:
            key = self.futures.pop(fut)
            rec = self.tasks[key]
            self.ctxs.pop(key, None)
            try:
                status, env, reason, exc = fut.result()
            except Exception as e:  # noqa: BLE001
                status, env, reason, exc = "failed", None, f"{type(e).__name__}: {e}", e
            if status == "noop":
                with session_scope(self.db_url) as s:
                    t = s.get(AgentTask, rec.id)
                    rec.status, rec.error = t.status, t.error
                continue
            extra: dict = {}
            if env:
                extra = {"findings": len(env.get("findings") or []),
                         "calculations": len(env.get("calculations") or []),
                         "data_collected": (env.get("data_collected") or [])[:3], "usage": env.get("usage")}
            if not self._finish_task(rec, status, reason, from_status="running", envelope=env, extra=extra):
                with session_scope(self.db_url) as s:
                    cur = s.get(AgentTask, rec.id)
                    rec.status, rec.error = cur.status, cur.error
                self._emit(EventType.WARNING, {"kind": "late_result_discarded", "task_key": key,
                                               "result_status": status, "task_status": rec.status,
                                               "detail": "task finished after it was marked " + rec.status},
                           task_id=rec.id)
                continue
            if isinstance(exc, LLMUnavailable) and not self.state.llm_unavailable:
                self.state.llm_unavailable = reason
                self._block_llm(reason)
            if isinstance(exc, BudgetExhausted) and not self.state.budget_exhausted:
                self.state.budget_exhausted = reason
                self._emit(EventType.WARNING, {"kind": "budget_exhausted", "detail": reason,
                                               "action": "no further LLM tasks will be started"})
                self._block_llm(reason)
            if rec.spec.task_type == "resolve_ipo" and status == "succeeded" and self.state.ipo_id:
                self._set_run(ipo_id=self.state.ipo_id)
        for fut in [f for f in self.abandoned if f.done()]:
            key = self.abandoned.pop(fut)
            try:
                status = fut.result()[0]
            except Exception:  # noqa: BLE001
                status = "failed"
            self._emit(EventType.WARNING, {"kind": "late_result_discarded", "task_key": key, "result_status": status,
                                           "detail": "task returned after it was marked stalled; result discarded"},
                       task_id=self.tasks[key].id)

    def _watchdog(self) -> None:
        running = {self.tasks[k].id: (f, k) for f, k in self.futures.items()}
        if not running:
            return
        with session_scope(self.db_url) as s:
            rows = s.execute(select(AgentTask.id, AgentTask.status, AgentTask.last_heartbeat_at, AgentTask.started_at)
                             .where(AgentTask.id.in_(list(running)))).all()
        now = utcnow()
        for tid, status, hb, started in rows:
            last = aware(hb) or aware(started)
            if status != "running" or last is None:
                continue
            idle = (now - last).total_seconds()
            if idle <= self.stall_seconds:
                continue
            fut, key = running[tid]
            rec = self.tasks[key]
            reason = f"no heartbeat for {idle:.0f}s (threshold {self.stall_seconds:g}s)"
            if self._finish_task(rec, "stalled", reason, from_status="running"):
                ctx = self.ctxs.pop(key, None)
                if ctx:
                    ctx.request_stop("stalled", reason)
                self.futures.pop(fut, None)
                self.abandoned[fut] = key

    # ------------------------------------------------------------------ end of run
    def _finalize(self) -> None:
        with session_scope(self.db_url) as s:
            rows = s.execute(select(AgentTask).where(AgentTask.run_id == self.run_id)).scalars().all()
            counts: dict[str, int] = {}
            for t in rows:
                counts[t.status] = counts.get(t.status, 0) + 1
            resolve = next((t for t in rows if t.task_type == "resolve_ipo"), None)
            report = next((t for t in rows if t.task_type == "assemble_report" and t.status == "succeeded"), None)
            report_id = ((report.envelope or {}).get("output") or {}).get("report_id") if report else None
            blocked_reasons = sorted({t.error for t in rows if t.status == "blocked" and t.error})
            run = s.get(ResearchRun, self.run_id)
            n_ok = counts.get("succeeded", 0)
            if self.cancel.is_set():
                status = "cancelled"
            elif not rows:
                status = "failed"
            elif resolve is not None and resolve.status != "succeeded":
                status = "failed"
            elif n_ok == 0 and counts.get("blocked") and set(counts) <= {"blocked", "skipped"}:
                status = "blocked"     # nothing could run (e.g. discovery without Claude); reasons in error
            elif n_ok == len(rows):
                status = "succeeded"
            elif n_ok:
                status = "partial"
            else:
                status = "failed"
            errs = []
            if self.cancel.is_set():
                errs.append("cancelled by user")
            if resolve is not None and resolve.status != "succeeded":
                errs.append(f"resolve_ipo {resolve.status}: {resolve.error}")
            if self.state.budget_exhausted:
                errs.append(self.state.budget_exhausted)
            for r in blocked_reasons:
                n = sum(1 for t in rows if t.status == "blocked" and t.error == r)
                errs.append(f"{n} task(s) blocked: {r}")
            for st in ("failed", "stalled", "skipped"):
                if counts.get(st):
                    errs.append(f"{counts[st]} task(s) {st}")
            run.status = status
            run.finished_at = utcnow()
            run.error = "; ".join(dict.fromkeys(errs)) or None
            payload = {"status": status, "planner": self.planner, "cost_usd": round(run.cost_usd or 0.0, 6),
                       "input_tokens": run.input_tokens, "output_tokens": run.output_tokens,
                       "duration_s": round(time.monotonic() - self.started, 2), "tasks": counts,
                       "report_id": report_id, "error": run.error}
            emit(s, self.run_id, EventType.RUN_STATUS, payload={"status": status})
            emit(s, self.run_id, EventType.RUN_FAILED if status in ("failed", "blocked") else EventType.RUN_COMPLETED,
                 payload=payload)

    def _crash(self, reason: str) -> None:
        try:
            for key in self.order:
                rec = self.tasks[key]
                if rec.status == "queued":
                    self._finish_task(rec, "cancelled", "run aborted: " + reason, from_status="queued")
            with session_scope(self.db_url) as s:
                run = s.get(ResearchRun, self.run_id)
                if run is not None:
                    run.status, run.finished_at, run.error = "failed", utcnow(), reason
                    emit(s, self.run_id, EventType.RUN_FAILED, payload={"status": "failed", "error": reason})
        except Exception:  # noqa: BLE001
            log.exception("could not record crash of run %s", self.run_id)

    # ------------------------------------------------------------------ external control
    def request_cancel(self) -> None:
        self.cancel.set()


def active(run_id: int) -> RunExecutor | None:
    with ACTIVE_LOCK:
        return ACTIVE.get(run_id)
