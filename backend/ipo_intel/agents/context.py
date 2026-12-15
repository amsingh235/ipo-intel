"""Run state shared by the executor and its workers, and the per-task context handed to task functions.

Heartbeats are written only from live work: when a worker reports progress, calls a tool, or receives a
Claude stream event. Nothing here ticks on a timer.
"""
from __future__ import annotations

import contextlib
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterator

from sqlalchemy import update
from sqlalchemy.orm import Session

from ..contracts import AgentEnvelope, AgentRole, Calculation, Contradiction, Evidence, EventType, Executor, \
    Finding, Usage
from ..db import session_scope
from ..db.models import AgentTask
from .catalogue import TaskSpec
from .client import CallScope, get_client, route
from .errors import TaskStopped
from .events import emit
from .util import utcnow

HEARTBEAT_MIN_INTERVAL_S = 1.0


@dataclass
class RunState:
    run_id: int
    db_url: str | None
    query: str
    mode: str
    ipo_id: int | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    llm_unavailable: str | None = None          # reason later LLM tasks are blocked (auth, spend limit ...)
    budget_exhausted: str | None = None
    document_ids: set[int] = field(default_factory=set)   # documents attached to this run's IPO
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class DepResult:
    key: str
    task_type: str
    status: str
    envelope: dict | None
    error: str | None


class TaskContext:
    """Everything a task function may touch. Each DB interaction uses its own short session."""

    def __init__(self, state: RunState, *, task_id: int, key: str, spec: TaskSpec, title: str, objective: str,
                 params: dict, deps: dict[str, DepResult]):
        self.state = state
        self.task_id = task_id
        self.key = key
        self.spec = spec
        self.title = title
        self.objective = objective
        self.params = params or {}
        self.deps = deps
        self.stop_event = threading.Event()
        self.stop_reason: tuple[str, str] | None = None     # (status, reason)
        self._last_hb = 0.0
        self.usage = Usage()
        self.retrieved_urls: dict[str, str | None] = {}      # url -> title, from server tool results

    # ------------------------------------------------------------------ plumbing
    @property
    def run_id(self) -> int:
        return self.state.run_id

    @property
    def db_url(self) -> str | None:
        return self.state.db_url

    @contextlib.contextmanager
    def session(self) -> Iterator[Session]:
        with session_scope(self.db_url) as s:
            yield s

    def heartbeat(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_hb < HEARTBEAT_MIN_INTERVAL_S:
            return
        self._last_hb = now
        with self.session() as s:
            s.execute(update(AgentTask).where(AgentTask.id == self.task_id, AgentTask.status == "running")
                      .values(last_heartbeat_at=utcnow()))

    def progress(self, done: float, total: float | None, unit: str, note: str | None = None) -> None:
        """Real progress in real units (pages, findings, candidates...). Also a heartbeat."""
        frac = None
        if total:
            frac = max(0.0, min(1.0, float(done) / float(total)))
        with self.session() as s:
            vals: dict[str, Any] = {"last_heartbeat_at": utcnow()}
            if frac is not None:
                vals["progress"] = frac
            s.execute(update(AgentTask).where(AgentTask.id == self.task_id, AgentTask.status == "running")
                      .values(**vals))
            emit(s, self.run_id, EventType.TASK_PROGRESS, task_id=self.task_id,
                 payload={"status": "running", "done": done, "total": total, "unit": unit, "note": note})
        self._last_hb = time.monotonic()

    def emit(self, type: EventType, payload: dict) -> None:
        with self.session() as s:
            emit(s, self.run_id, type, task_id=self.task_id, payload=payload)

    def should_stop(self) -> bool:
        return self.stop_event.is_set() or self.state.cancel.is_set()

    def check_stop(self) -> None:
        if self.state.cancel.is_set():
            raise TaskStopped("run cancelled", "cancelled")
        if self.stop_event.is_set():
            status, reason = self.stop_reason or ("cancelled", "stopped by runtime")
            raise TaskStopped(reason, status)

    def request_stop(self, status: str, reason: str) -> None:
        self.stop_reason = (status, reason)
        self.stop_event.set()

    # ------------------------------------------------------------------ dependencies
    def dep(self, task_type: str) -> DepResult | None:
        for d in self.deps.values():
            if d.task_type == task_type:
                return d
        return None

    def dep_output(self, task_type: str) -> dict | None:
        d = self.dep(task_type)
        if d and d.status == "succeeded" and d.envelope:
            return (d.envelope or {}).get("output") or {}
        return None

    # ------------------------------------------------------------------ LLM
    def scope(self) -> CallScope:
        return CallScope(run_id=self.run_id, task_id=self.task_id, db_url=self.db_url, purpose=self.key,
                         on_activity=self.heartbeat, should_stop=self.should_stop, on_usage=self._add_usage)

    def _add_usage(self, p: dict) -> None:
        self.usage.input_tokens += int(p.get("input_tokens") or 0)
        self.usage.output_tokens += int(p.get("output_tokens") or 0)
        self.usage.cache_read_tokens += int(p.get("cache_read_tokens") or 0)
        self.usage.cost_usd = round(self.usage.cost_usd + float(p.get("cost_usd") or 0.0), 6)
        self.usage.llm_calls += 1

    def llm(self, tier: str, **kwargs: Any) -> Any:
        self.check_stop()
        return get_client().call(self.scope(), tier=tier, **kwargs)

    # ------------------------------------------------------------------ envelopes
    def envelope(self, *, inputs: dict | None = None, data_collected: list[str] | None = None,
                 sources: list[Evidence] | None = None, findings: list[Finding] | None = None,
                 calculations: list[Calculation] | None = None, confidence: float = 0.5,
                 missing: list[str] | None = None, contradictions: list[Contradiction] | None = None,
                 recommendation: str | None = None, output: dict | None = None) -> AgentEnvelope:
        if self.spec.executor == "llm" and self.spec.tier:
            model, effort = route(self.spec.tier)
            ex = Executor(kind="llm", model=model, effort=effort)
        else:
            ex = Executor(kind="code")
        return AgentEnvelope(task_key=self.key, role=AgentRole(self.spec.role), objective=self.objective,
                             executor=ex, inputs=inputs or {}, data_collected=data_collected or [],
                             sources=sources or [], findings=findings or [], calculations=calculations or [],
                             confidence=confidence, missing_information=missing or [],
                             contradictions=contradictions or [], recommendation_to_orchestrator=recommendation,
                             usage=self.usage, output=output or {})
