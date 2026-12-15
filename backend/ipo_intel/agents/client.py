"""Thin, accountable wrapper over `anthropic.Anthropic` (Messages API).

Every call:
- is routed to a model/effort tier from settings() (orchestrator | analyst | extractor), never inline;
- is checked against the run budget before it is sent (estimated) and after it returns (actual);
- is retried with exponential backoff on 429 / 529 / 5xx / connection errors (the SDK's own retries are
  disabled so the retry count is ours and every retry is visible as a `warning` event);
- is streamed when max_tokens is large (also gives heartbeats from live stream events);
- is recorded as an LLMCall row plus an `llm.call` event (tokens incl. cache read/write, web searches,
  latency, cost from pricing.py), and added to the run's running totals;
- fails honestly on `stop_reason == "refusal"` (warning event + LLMRefusal).

Credentials are resolved by the SDK itself (ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / `ant` profile). This
module never reads, logs, prints or stores them. Tests inject a fake transport with `set_client()`.
"""
from __future__ import annotations

import contextlib
import json
import logging
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from sqlalchemy import select, update

from ..config import settings
from ..contracts import EventType
from ..db import session_scope
from ..db.models import LLMCall, ResearchRun
from . import pricing
from .errors import (NOT_CONFIGURED, BudgetExhausted, LLMCallError, LLMNotConfigured, LLMRefusal, LLMUnavailable,
                     TaskStopped)
from .events import emit
from .util import get, sha256_json

log = logging.getLogger(__name__)

TIERS = ("orchestrator", "analyst", "extractor")
STREAM_MIN_MAX_TOKENS = 16_000     # stream at or above this max_tokens (SDK guidance: stream above ~16K)
MAX_ATTEMPTS = 5                   # 1 try + 4 retries on transient errors
MAX_BACKOFF_S = 60.0
CHARS_PER_TOKEN_ESTIMATE = 3.0     # conservative (newer tokenizers count ~30% more tokens than older ones)
EST_OUTPUT_CAP = 8_000             # output tokens assumed by the pre-call estimate


def route(tier: str) -> tuple[str, str]:
    """(model id, effort) for a tier. Change routing in config.Settings, never here."""
    if tier not in TIERS:
        raise ValueError(f"unknown model tier {tier!r}")
    s = settings()
    return getattr(s, f"model_{tier}"), getattr(s, f"effort_{tier}")


_cred_cache: tuple[float, bool] | None = None
_cred_lock = threading.Lock()


def credentials_present(max_age_s: float = 10.0) -> bool:
    """True iff the Anthropic SDK can resolve credentials. Never reveals them."""
    global _cred_cache
    with _cred_lock:
        now = time.monotonic()
        if _cred_cache and now - _cred_cache[0] < max_age_s:
            return _cred_cache[1]
        try:
            import anthropic
            c = anthropic.Anthropic(max_retries=0)
            ok = bool(c.api_key or c.auth_token or getattr(c, "credentials", None) is not None)
        except Exception:  # noqa: BLE001 - any failure to resolve means "not configured"
            ok = False
        _cred_cache = (now, ok)
        return ok


@dataclass
class CallScope:
    """Where a call is accounted and how it reports liveness."""
    run_id: int | None
    task_id: int | None = None
    db_url: str | None = None
    purpose: str = ""
    on_activity: Callable[[], None] = lambda: None
    should_stop: Callable[[], bool] = lambda: False
    on_usage: Callable[[dict], None] = lambda u: None


@dataclass
class CallUsage:
    model: str
    effort: str | None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cache_write_1h_tokens: int = 0
    web_search_requests: int = 0
    web_fetch_requests: int = 0
    cost_usd: float = 0.0
    price_known: bool = True
    latency_ms: int | None = None
    stop_reason: str | None = None
    extra: dict = field(default_factory=dict)


def _usage_from(model: str, effort: str | None, usage: Any) -> CallUsage:
    cw = int(get(usage, "cache_creation_input_tokens") or 0)
    cc = get(usage, "cache_creation")
    cw_1h = int(get(cc, "ephemeral_1h_input_tokens") or 0)
    stu = get(usage, "server_tool_use")
    u = CallUsage(model=model, effort=effort,
                  input_tokens=int(get(usage, "input_tokens") or 0),
                  output_tokens=int(get(usage, "output_tokens") or 0),
                  cache_read_tokens=int(get(usage, "cache_read_input_tokens") or 0),
                  cache_write_tokens=cw, cache_write_1h_tokens=min(cw_1h, cw),
                  web_search_requests=int(get(stu, "web_search_requests") or 0),
                  web_fetch_requests=int(get(stu, "web_fetch_requests") or 0))
    u.cost_usd, u.price_known = pricing.cost_usd(
        model, input_tokens=u.input_tokens, output_tokens=u.output_tokens, cache_read_tokens=u.cache_read_tokens,
        cache_write_5m_tokens=u.cache_write_tokens - u.cache_write_1h_tokens,
        cache_write_1h_tokens=u.cache_write_1h_tokens, web_search_requests=u.web_search_requests,
        web_fetch_requests=u.web_fetch_requests)
    return u


def _retry_delay(exc: BaseException, attempt: int) -> float | None:
    """Seconds to wait before retrying, or None if the error is not transient."""
    import anthropic
    non_retry = tuple(c for c in (getattr(anthropic, n, None) for n in (
        "EnforcedSpendLimitReachedError", "ContractSpendLimitReachedError",
        "LinkedOrganizationSpendLimitReachedError")) if c)
    if non_retry and isinstance(exc, non_retry):
        return None
    transient = isinstance(exc, (anthropic.RateLimitError, anthropic.InternalServerError,
                                 anthropic.APIConnectionError))
    if not transient and getattr(exc, "type", None) not in ("overloaded_error", "rate_limit_error", "api_error"):
        return None
    delay = float(2 ** attempt) + random.random()
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    if headers is not None:
        try:
            ra = headers.get("retry-after")
            if ra is not None:
                delay = max(delay, float(ra))
        except (TypeError, ValueError):
            pass
    return min(delay, MAX_BACKOFF_S)


def _account_unavailable(exc: BaseException) -> str | None:
    """Reason string when the account itself cannot make calls (later LLM tasks get blocked)."""
    import anthropic
    names = {"AuthenticationError": "Claude API rejected the credentials (authentication error)",
             "PermissionDeniedError": "Claude API key lacks permission for this request",
             "EnforcedSpendLimitReachedError": "Anthropic spend limit reached for this account",
             "ContractSpendLimitReachedError": "Anthropic contract spend limit reached",
             "LinkedOrganizationSpendLimitReachedError": "Anthropic organization spend limit reached",
             "PaymentRequiredError": "Anthropic account requires payment",
             "OrganizationOnHoldError": "Anthropic organization is on hold"}
    for name, reason in names.items():
        cls = getattr(anthropic, name, None)
        if cls and isinstance(exc, cls):
            return reason
    return None


def _safe_error(exc: BaseException) -> str:
    status = getattr(exc, "status_code", None)
    etype = getattr(exc, "type", None)
    msg = getattr(exc, "message", None) or str(exc)
    msg = msg.replace("\n", " ")[:400]
    return f"{type(exc).__name__}" + (f" ({status}{' ' + etype if etype else ''})" if status else "") + f": {msg}"


class LLMClient:
    """Routing + budgets + retries + recording around a raw Anthropic-compatible transport."""

    def __init__(self, raw: Any | None = None, *, configured: bool | None = None,
                 sleep: Callable[[float], None] = time.sleep, timeout_s: float = 600.0):
        self._raw = raw
        self._configured = configured
        self._sleep = sleep
        self._timeout = timeout_s
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return self._configured if self._configured is not None else credentials_present()

    def raw(self) -> Any:
        with self._lock:
            if self._raw is None:
                import anthropic
                self._raw = anthropic.Anthropic(max_retries=0, timeout=self._timeout)
            return self._raw

    # ------------------------------------------------------------------ budget
    @staticmethod
    def _budget_state(scope: CallScope) -> tuple[float, float] | None:
        if scope.run_id is None:
            return None
        with session_scope(scope.db_url) as s:
            row = s.execute(select(ResearchRun.cost_usd, ResearchRun.budget_usd)
                            .where(ResearchRun.id == scope.run_id)).first()
        return (float(row[0] or 0.0), float(row[1] or 0.0)) if row else None

    def _precheck_budget(self, scope: CallScope, model: str, params: dict, max_tokens: int) -> None:
        st = self._budget_state(scope)
        if st is None:
            return
        spent, budget = st
        prompt_chars = len(json.dumps({k: params.get(k) for k in ("system", "messages", "tools")}, default=str))
        est = pricing.estimate_cost(model, prompt_tokens=int(prompt_chars / CHARS_PER_TOKEN_ESTIMATE),
                                    output_tokens=min(max_tokens, EST_OUTPUT_CAP))
        if spent >= budget:
            raise BudgetExhausted(f"run budget exhausted: spent ${spent:.4f} of ${budget:.2f}")
        if spent + est > budget:
            raise BudgetExhausted(f"run budget would be exceeded: spent ${spent:.4f} of ${budget:.2f}; "
                                  f"next {model} call estimated at ${est:.4f}")

    # ------------------------------------------------------------------ recording
    def _record(self, scope: CallScope, u: CallUsage, req_sha: str, attempt: int) -> None:
        payload = {"model": u.model, "effort": u.effort, "purpose": scope.purpose,
                   "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                   "cache_read_tokens": u.cache_read_tokens, "cache_write_tokens": u.cache_write_tokens,
                   "web_search_requests": u.web_search_requests, "web_fetch_requests": u.web_fetch_requests,
                   "cost_usd": u.cost_usd, "latency_ms": u.latency_ms, "stop_reason": u.stop_reason,
                   "attempt": attempt, "price_table": pricing.PRICE_TABLE_VERSION}
        if not u.price_known:
            payload["price_note"] = f"no price for {u.model}; costed at the highest known rate (upper bound)"
        with session_scope(scope.db_url) as s:
            s.add(LLMCall(run_id=scope.run_id, task_id=scope.task_id, model=u.model, effort=u.effort,
                          input_tokens=u.input_tokens, output_tokens=u.output_tokens,
                          cache_read_tokens=u.cache_read_tokens, cache_write_tokens=u.cache_write_tokens,
                          web_search_requests=u.web_search_requests, cost_usd=u.cost_usd,
                          latency_ms=u.latency_ms, stop_reason=(u.stop_reason or "")[:30] or None,
                          request_sha256=req_sha))
            if scope.run_id is not None:
                s.execute(update(ResearchRun).where(ResearchRun.id == scope.run_id).values(
                    cost_usd=ResearchRun.cost_usd + u.cost_usd,
                    input_tokens=ResearchRun.input_tokens + u.input_tokens,
                    output_tokens=ResearchRun.output_tokens + u.output_tokens))
                emit(s, scope.run_id, EventType.LLM_CALL, task_id=scope.task_id, payload=payload)
        scope.on_usage(payload)

    def _warn(self, scope: CallScope, payload: dict) -> None:
        if scope.run_id is None:
            log.warning("llm warning: %s", payload)
            return
        with session_scope(scope.db_url) as s:
            emit(s, scope.run_id, EventType.WARNING, task_id=scope.task_id, payload=payload)

    # ------------------------------------------------------------------ the call
    def call(self, scope: CallScope, *, tier: str, system: str | list[dict], messages: list[dict],
             max_tokens: int, tools: list[dict] | None = None, output_format: dict | None = None,
             cache_system: bool = True, auto_cache: bool = True) -> Any:
        """Send one Messages API request and return the final Message. Raises errors.* on honest failure."""
        if not self.configured:
            raise LLMNotConfigured(NOT_CONFIGURED)
        model, effort = route(tier)
        params = self.build_params(model=model, effort=effort, system=system, messages=messages,
                                   max_tokens=max_tokens, tools=tools, output_format=output_format,
                                   cache_system=cache_system, auto_cache=auto_cache)
        self._precheck_budget(scope, model, params, max_tokens)
        req_sha = sha256_json(params)
        last_exc: BaseException | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if scope.should_stop():
                raise TaskStopped("stopped before Claude call")
            t0 = time.monotonic()
            try:
                msg = self._send(scope, model, effort, params, max_tokens, t0, req_sha, attempt)
            except (TaskStopped, BudgetExhausted):
                raise
            except Exception as exc:  # noqa: BLE001 - classified below
                reason = _account_unavailable(exc)
                if reason:
                    self._warn(scope, {"kind": "llm_unavailable", "model": model, "reason": reason})
                    raise LLMUnavailable(reason) from exc
                delay = _retry_delay(exc, attempt)
                if delay is None or attempt == MAX_ATTEMPTS:
                    raise LLMCallError(f"Claude API error after {attempt} attempt(s): {_safe_error(exc)}") from exc
                last_exc = exc
                self._warn(scope, {"kind": "llm_retry", "model": model, "attempt": attempt,
                                   "next_attempt_in_s": round(delay, 1), "error": _safe_error(exc)})
                self._sleep(delay)
                continue
            stop = get(msg, "stop_reason")
            if stop == "refusal":
                details = get(msg, "stop_details")
                cat, expl = get(details, "category"), get(details, "explanation")
                self._warn(scope, {"kind": "refusal", "model": model, "category": cat, "explanation": expl})
                raise LLMRefusal(cat, expl)
            return msg
        raise LLMCallError(f"Claude API error: {_safe_error(last_exc) if last_exc else 'unknown'}")

    @staticmethod
    def build_params(*, model: str, effort: str | None, system: str | list[dict], messages: list[dict],
                     max_tokens: int, tools: list[dict] | None, output_format: dict | None,
                     cache_system: bool, auto_cache: bool) -> dict:
        """Request body. Thinking is left at the model default (adaptive on Opus/Sonnet/Haiku 5.5);
        depth is controlled with output_config.effort. No forced tool_choice (400 on Opus/Sonnet 5.5)."""
        if isinstance(system, str):
            sys_blocks = [{"type": "text", "text": system}]
        else:
            sys_blocks = [dict(b) for b in system]
        if cache_system and sys_blocks:
            sys_blocks[-1] = {**sys_blocks[-1], "cache_control": {"type": "ephemeral"}}
        output_config: dict = {}
        if effort:
            output_config["effort"] = effort
        if output_format:
            output_config["format"] = {"type": "json_schema", "schema": output_format}
        params: dict = {"model": model, "max_tokens": max_tokens, "system": sys_blocks, "messages": messages}
        if output_config:
            params["output_config"] = output_config
        if tools:
            params["tools"] = tools
        if auto_cache:
            params["cache_control"] = {"type": "ephemeral"}   # automatic breakpoint on the growing tail
        return params

    def _send(self, scope: CallScope, model: str, effort: str | None, params: dict, max_tokens: int,
              t0: float, req_sha: str, attempt: int) -> Any:
        raw = self.raw()
        if max_tokens >= STREAM_MIN_MAX_TOKENS:
            partial: dict[str, Any] = {"usage": None, "out": 0}
            try:
                with raw.messages.stream(**params) as stream:
                    for event in stream:
                        etype = get(event, "type")
                        if etype == "message_start":
                            partial["usage"] = get(get(event, "message"), "usage")
                        elif etype == "message_delta":
                            partial["out"] = int(get(get(event, "usage"), "output_tokens") or partial["out"])
                        scope.on_activity()
                        if scope.should_stop():
                            raise TaskStopped("stopped during Claude stream")
                    msg = stream.get_final_message()
            except TaskStopped:
                u = _usage_from(model, effort, partial["usage"] or {})
                u.output_tokens = max(u.output_tokens, partial["out"])
                u.cost_usd, u.price_known = pricing.cost_usd(
                    model, input_tokens=u.input_tokens, output_tokens=u.output_tokens,
                    cache_read_tokens=u.cache_read_tokens, cache_write_5m_tokens=u.cache_write_tokens)
                u.latency_ms, u.stop_reason = int((time.monotonic() - t0) * 1000), "client_cancelled"
                self._record(scope, u, req_sha, attempt)
                raise
        else:
            msg = raw.messages.create(**params)
            scope.on_activity()
        u = _usage_from(model, effort, get(msg, "usage"))
        u.latency_ms = int((time.monotonic() - t0) * 1000)
        u.stop_reason = get(msg, "stop_reason")
        self._record(scope, u, req_sha, attempt)
        return msg


# ---------------------------------------------------------------------- injection point
_client: LLMClient | None = None
_client_lock = threading.Lock()


def get_client() -> LLMClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = LLMClient()
        return _client


def set_client(client: LLMClient | None) -> None:
    """Replace the process-wide client (tests inject a fake transport here). None restores the default."""
    global _client
    with _client_lock:
        _client = client


@contextlib.contextmanager
def override_client(client: LLMClient) -> Iterator[LLMClient]:
    global _client
    with _client_lock:
        prev, _client = _client, client
    try:
        yield client
    finally:
        with _client_lock:
            _client = prev


def llm_configured() -> bool:
    """True iff Claude calls can be made (credentials present, or a configured client injected)."""
    return get_client().configured


def text_of(msg: Any) -> str:
    """Concatenated text blocks of a message (thinking blocks are skipped; read blocks by type)."""
    return "".join(get(b, "text") or "" for b in (get(msg, "content") or []) if get(b, "type") == "text")
