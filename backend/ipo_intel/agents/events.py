"""Append-only run event log (agent_event). The live workspace renders from these rows only.

Ordering guarantee: for one run, event ids are allocated and committed in the same order, so a reader that
resumes with `id > last_seen` never misses an event. On PostgreSQL this is enforced across processes with a
per-run transaction-scoped advisory lock; within a process a per-run threading lock does the same (and is the
only mechanism on SQLite). After insert, PostgreSQL listeners on channel `ipo_run_events` are notified with
`{"run_id", "event_id", "type"}` (delivered on commit).
"""
from __future__ import annotations

import json
import logging
import threading
from collections import defaultdict

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..contracts import EventType, RunEvent
from ..db.models import AgentEvent, AgentTask
from .util import jsonable, utcnow

log = logging.getLogger(__name__)

NOTIFY_CHANNEL = "ipo_run_events"
_ADVISORY_NAMESPACE = 0x4950_4F45_0000_0000 >> 8   # 'IPOE' namespace, keeps keys well inside bigint
_locks: defaultdict[int, threading.Lock] = defaultdict(threading.Lock)
_locks_guard = threading.Lock()


def _run_lock(run_id: int) -> threading.Lock:
    with _locks_guard:
        return _locks[run_id]


def _is_pg(session: Session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


def emit(session: Session, run_id: int, type: EventType | str, *, task_id: int | None = None,
         payload: dict) -> AgentEvent:
    """Insert one AgentEvent and commit (together with anything else pending in `session`)."""
    etype = EventType(type).value
    clean = jsonable(payload or {})
    pg = _is_pg(session)
    with _run_lock(run_id):
        if pg:
            session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _ADVISORY_NAMESPACE + int(run_id)})
        ev = AgentEvent(run_id=run_id, task_id=task_id, type=etype, payload=clean, ts=utcnow())
        session.add(ev)
        session.flush()
        if pg:
            try:
                session.execute(text("SELECT pg_notify(:ch, :p)"),
                                {"ch": NOTIFY_CHANNEL,
                                 "p": json.dumps({"run_id": run_id, "event_id": ev.id, "type": etype})})
            except Exception:  # noqa: BLE001 - notification is best-effort; the row is the source of truth
                log.warning("pg_notify failed for run %s event %s", run_id, ev.id)
        session.commit()
    return ev


def events_after(session: Session, run_id: int, after_id: int, limit: int = 500) -> list[RunEvent]:
    """Events of a run with id > after_id, oldest first, as contracts.RunEvent (task_key resolved)."""
    rows = session.execute(
        select(AgentEvent, AgentTask.key)
        .outerjoin(AgentTask, AgentTask.id == AgentEvent.task_id)
        .where(AgentEvent.run_id == run_id, AgentEvent.id > after_id)
        .order_by(AgentEvent.id)
        .limit(limit)
    ).all()
    out: list[RunEvent] = []
    for ev, key in rows:
        try:
            etype = EventType(ev.type)
        except ValueError:
            log.warning("skipping event %s with unknown type %r", ev.id, ev.type)
            continue
        out.append(RunEvent(id=ev.id, run_id=ev.run_id, task_key=key, ts=ev.ts, type=etype,
                            payload=ev.payload or {}))
    return out
