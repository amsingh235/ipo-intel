"""Exceptions that map a task's fate to an honest status (contracts.TaskStatus)."""
from __future__ import annotations

import importlib
import threading
from typing import Any

# Lazy imports happen inside worker threads; concurrent first imports of interdependent modules can trip
# Python's module-lock deadlock detection (_DeadlockError). Serialise them process-wide.
IMPORT_LOCK = threading.RLock()


def import_module(name: str) -> Any:
    with IMPORT_LOCK:
        return importlib.import_module(name)

NOT_CONFIGURED = "Claude API not configured (set ANTHROPIC_API_KEY)"
AWAITING_WORKER = "awaiting external Claude Code worker"
NO_WORKER = "no worker submitted"
EXTERNAL_MODEL = "claude-code-session"
# Optional, self-reported label of the Claude model a Claude Code worker used for a task (claim --model/--effort).
# Stored as e.g. "claude-code-session/sonnet" or "claude-code-session/opus@low"; the platform cannot verify it.
WORKER_MODELS = ("sonnet", "opus", "haiku")
WORKER_EFFORTS = ("low", "medium", "high")


def external_model(model: str | None = None, effort: str | None = None) -> str:
    if model is None:
        if effort is not None:
            raise ValueError("--effort needs --model")
        return EXTERNAL_MODEL
    if model not in WORKER_MODELS:
        raise ValueError(f"unknown worker model {model!r}; one of {list(WORKER_MODELS)}")
    if effort is not None and effort not in WORKER_EFFORTS:
        raise ValueError(f"unknown effort {effort!r}; one of {list(WORKER_EFFORTS)}")
    return f"{EXTERNAL_MODEL}/{model}" + (f"@{effort}" if effort else "")


class TaskOutcome(Exception):
    """Base for exceptions that end a task with a specific non-success status and a reason."""
    status = "failed"

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class TaskFailed(TaskOutcome):
    status = "failed"


class TaskSkipped(TaskOutcome):
    """Not needed / nothing to work on (e.g. no document ingested)."""
    status = "skipped"


class TaskBlocked(TaskOutcome):
    """Cannot run: a prerequisite is missing (no API key, budget exhausted, web research disabled)."""
    status = "blocked"


class LLMNotConfigured(TaskBlocked):
    def __init__(self, reason: str = NOT_CONFIGURED):
        super().__init__(reason)


class BudgetExhausted(TaskBlocked):
    pass


class LLMUnavailable(TaskBlocked):
    """The API rejected us for account reasons (auth, permission, spend limit); later LLM tasks are blocked too."""


class TaskStopped(TaskOutcome):
    """Execution stopped by the runtime (cancellation or stall); status carried explicitly."""

    def __init__(self, reason: str, status: str = "cancelled"):
        super().__init__(reason)
        self.status = status


class LLMRefusal(TaskFailed):
    def __init__(self, category: str | None, explanation: str | None):
        cat = category or "unspecified"
        super().__init__(f"Claude declined the request (stop_reason=refusal, category={cat})"
                         + (f": {explanation}" if explanation else ""))
        self.category = category


class LLMCallError(TaskFailed):
    pass


class DependencyUnavailable(TaskFailed):
    """A sibling module (documents, analytics, ML) is missing or broken. Never produce stand-in output."""

    def __init__(self, module: str, func: str, error: str):
        super().__init__(f"dependency unavailable: {module}.{func}: {error}")
        self.module, self.func = module, func


def require(module: str, attr: str) -> Any:
    """Import `module` lazily and return `attr` (dotted path allowed); raise DependencyUnavailable otherwise."""
    try:
        obj: Any = import_module(module)
    except Exception as e:  # noqa: BLE001 - any import failure means the dependency is unavailable
        raise DependencyUnavailable(module, attr, f"{type(e).__name__}: {e}") from e
    for part in attr.split("."):
        nxt = getattr(obj, part, None)
        if nxt is None:
            raise DependencyUnavailable(module, attr, "not found")
        obj = nxt
    return obj
