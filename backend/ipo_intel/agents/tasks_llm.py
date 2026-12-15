"""LLM task executors: a tool-using worker loop that must end with a strict `submit_*` tool call.

Design (Claude API, Opus/Sonnet/Haiku 5.5):
- thinking left adaptive (the model default); depth via output_config.effort from settings();
- no forced tool_choice (400 on Opus/Sonnet 5.5): the prompt steers to the strict submit tool, and the loop
  checks that the call happened (one nudge, then honest failure);
- assistant content (including thinking blocks) is appended back unchanged; pause_turn is resumed;
- refusal -> LLMRefusal (task fails honestly); max_tokens truncation -> failure, never a partial answer;
- the RHP section text is a cached prefix (cache_control on the shared block); the system prompt is static.
"""
from __future__ import annotations

import json
import logging
from datetime import date

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select

from ..contracts import Contradiction, Evidence, EventType, Finding
from ..db.models import AgentTask, NewsItem
from . import prompts, tools
from .catalogue import CATALOGUE, REPORT_SECTIONS
from .client import text_of
from .errors import TaskBlocked, TaskFailed, TaskSkipped
from .tools import SECTION_MAX_CHARS, wrap_document
from .util import clamp01, get, to_plain, truncate

log = logging.getLogger(__name__)

SUBMIT_FINDINGS = "submit_findings"
SUBMIT_CANDIDATES = "submit_candidates"
DEP_SUMMARY_MAX_CHARS = 30_000
MAX_PAUSE_RESUMES = 5

FINDING_TYPES = ["fact", "reported_claim", "opinion", "inference", "warning", "red_flag"]
AXES = ["business_quality", "valuation", "governance_forensics", "listing_outlook", "post_listing_outlook",
        "general"]


def _nullable(t: str) -> dict:
    return {"anyOf": [{"type": t}, {"type": "null"}]}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


EVIDENCE_SCHEMA = _obj({"document_id": _nullable("integer"), "page": _nullable("integer"),
                        "quote": _nullable("string"), "url": _nullable("string")})
FINDING_SCHEMA = _obj({
    "claim": {"type": "string"},
    "type": {"type": "string", "enum": FINDING_TYPES},
    "evidence": {"type": "array", "items": EVIDENCE_SCHEMA},
    "confidence": {"type": "number", "description": "0 to 1"},
    "materiality": {"type": "string", "enum": ["high", "medium", "low"]},
    "axis": {"type": "string", "enum": AXES},
})
NEWS_ITEM_SCHEMA = _obj({"url": {"type": "string"}, "title": _nullable("string"), "publisher": _nullable("string"),
                         "published_at": _nullable("string"), "summary": _nullable("string")})
CHALLENGE_SCHEMA = _obj({"about_task_key": _nullable("string"), "detail": {"type": "string"},
                         "severity": {"type": "string", "enum": ["high", "medium", "low"]}})


def submit_schema(extra: dict | None = None) -> dict:
    props = {
        "summary_markdown": {"type": "string"},
        "findings": {"type": "array", "items": FINDING_SCHEMA},
        "data_collected": {"type": "array", "items": {"type": "string"}},
        "missing_information": {"type": "array", "items": {"type": "string"}},
        "contradictions": {"type": "array", "items": _obj({"with_task": _nullable("string"),
                                                           "detail": {"type": "string"}})},
        "recommendation_to_orchestrator": _nullable("string"),
        "confidence": {"type": "number", "description": "0 to 1"},
    }
    props.update(extra or {})
    return _obj(props)


def submit_tool(task_type: str) -> dict:
    extra: dict = {}
    if task_type == "news_scan":
        extra["news_items"] = {"type": "array", "items": NEWS_ITEM_SCHEMA}
    if task_type == "synthesis":
        extra["verdict_markdown"] = {"type": "string"}
    if task_type == "independent_review":
        extra["challenges"] = {"type": "array", "items": CHALLENGE_SCHEMA}
    return {"name": SUBMIT_FINDINGS, "strict": True,
            "description": ("Submit your final AgentEnvelope. Call this exactly once, when you are done. Every "
                            "finding needs evidence (document_id+page+verbatim quote, or a retrieved url)."),
            "input_schema": submit_schema(extra)}


# ---------------------------------------------------------------------- parsing submissions
class _Ev(BaseModel):
    document_id: int | None = None
    page: int | None = None
    quote: str | None = None
    url: str | None = None


class _Fd(BaseModel):
    claim: str
    type: str = "inference"
    evidence: list[_Ev] = Field(default_factory=list)
    confidence: float = 0.5
    materiality: str = "medium"
    axis: str = "general"

    @field_validator("type")
    @classmethod
    def _t(cls, v: str) -> str:
        return v if v in FINDING_TYPES else "inference"

    @field_validator("materiality")
    @classmethod
    def _m(cls, v: str) -> str:
        return v if v in ("high", "medium", "low") else "medium"

    @field_validator("axis")
    @classmethod
    def _a(cls, v: str) -> str:
        return v if v in AXES else "general"


class _Submission(BaseModel):
    summary_markdown: str = ""
    findings: list[_Fd] = Field(default_factory=list)
    data_collected: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    contradictions: list[dict] = Field(default_factory=list)
    recommendation_to_orchestrator: str | None = None
    confidence: float = 0.5
    news_items: list[dict] = Field(default_factory=list)
    verdict_markdown: str | None = None
    challenges: list[dict] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)      # external worker only: [{"url", "title"}] it read


def _to_findings(sub: _Submission) -> list[Finding]:
    out = []
    for f in sub.findings:
        if not f.claim.strip():
            continue
        ev = [Evidence(document_id=e.document_id, page=e.page, quote=(e.quote or None), url=(e.url or None),
                       verification="unverified") for e in f.evidence
              if any(v not in (None, "") for v in (e.document_id, e.quote, e.url))]
        # LLM output is never above ai_interpretation until code verifies it (BUILD_PLAN §5).
        out.append(Finding(claim=f.claim.strip(), type=f.type, data_class="ai_interpretation", evidence=ev,
                           confidence=clamp01(f.confidence), materiality=f.materiality, axis=f.axis))
    return out


# ---------------------------------------------------------------------- context assembly
def _ipo_brief(ctx) -> dict:
    out = ctx.dep_output("resolve_ipo")
    if out:
        return out.get("ipo") or {}
    with ctx.session() as s:
        rows = s.execute(select(AgentTask.envelope).where(AgentTask.run_id == ctx.run_id,
                                                          AgentTask.task_type == "resolve_ipo",
                                                          AgentTask.status == "succeeded")).first()
    return ((rows[0] or {}).get("output") or {}).get("ipo") or {} if rows else {}


def _primary_document(ctx) -> int | None:
    out = ctx.dep_output("load_documents")
    if out and out.get("primary_document_id"):
        return int(out["primary_document_id"])
    with ctx.session() as s:
        row = s.execute(select(AgentTask.envelope).where(AgentTask.run_id == ctx.run_id,
                                                         AgentTask.task_type == "load_documents",
                                                         AgentTask.status == "succeeded")).first()
    pid = ((row[0] or {}).get("output") or {}).get("primary_document_id") if row else None
    return int(pid) if pid else None


def _compact_envelope(env: dict, *, max_findings: int = 40) -> dict:
    """What another agent needs from an envelope (findings with verification, calculations, gaps, output)."""
    findings = []
    for f in (env.get("findings") or [])[:max_findings]:
        findings.append({"claim": f.get("claim"), "type": f.get("type"), "data_class": f.get("data_class"),
                         "confidence": f.get("confidence"), "materiality": f.get("materiality"),
                         "evidence": [{k: e.get(k) for k in ("document_id", "page", "quote", "url", "verification")
                                       if e.get(k) is not None} for e in f.get("evidence") or []]})
    out = env.get("output") or {}
    out = {k: v for k, v in out.items() if k not in ("narratives",)}
    return {"findings": findings, "calculations": env.get("calculations") or [],
            "missing_information": env.get("missing_information") or [],
            "contradictions": env.get("contradictions") or [], "output": out}


def _run_overview(ctx, *, include_all: bool) -> str:
    """Dependency (or whole-run) results for the task message, with not-run tasks and their reasons."""
    with ctx.session() as s:
        q = select(AgentTask).where(AgentTask.run_id == ctx.run_id)
        rows = s.execute(q.order_by(AgentTask.id)).scalars().all()
        tasks = [(t.key, t.task_type, t.status, t.error, t.envelope) for t in rows]
    dep_keys = set(ctx.deps)
    done, not_run = {}, []
    for key, ttype, status, error, env in tasks:
        if key == ctx.key or (not include_all and key not in dep_keys):
            continue
        if ttype in ("assemble_report",):
            continue
        if status == "succeeded" and env:
            done[key] = {"task_type": ttype, **_compact_envelope(env)}
        elif status not in ("queued", "running"):
            not_run.append({"key": key, "task_type": ttype, "status": status, "reason": error})
    body = json.dumps({"completed_tasks": done, "tasks_not_run": not_run}, default=str, ensure_ascii=False)
    return truncate(body, DEP_SUMMARY_MAX_CHARS if not include_all else DEP_SUMMARY_MAX_CHARS * 3)


def _section_blocks(ctx, doc_id: int | None, emit: bool = True) -> tuple[list[dict], list[str]]:
    """Preload the spec's RHP sections as a cached prefix. Returns (content blocks, notes)."""
    notes: list[str] = []
    if not ctx.spec.sections or doc_id is None:
        return [], notes
    from .errors import require
    section_text = require("ipo_intel.documents.service", "section_text")
    blocks = []
    for key in ctx.spec.sections:
        ctx.check_stop()
        with ctx.session() as s:
            res = section_text(s, doc_id, key, SECTION_MAX_CHARS)
        if res is None:
            notes.append(f"Section '{key}' was not segmented in document {doc_id}; use search_document.")
            continue
        text, p0, p1 = res
        note = None
        if len(text) >= SECTION_MAX_CHARS:
            note = f"(Section text truncated at {SECTION_MAX_CHARS} characters; it runs to page {p1}.)"
        blocks.append({"type": "text", "text": wrap_document(text, document_id=doc_id, section=key, note=note)})
        if emit:
            ctx.emit(EventType.SOURCE_FETCHED, {"document_id": doc_id, "section": key, "pages": [p0, p1],
                                                "via": "section_text"})
    if blocks:
        blocks[-1] = {**blocks[-1], "cache_control": {"type": "ephemeral"}}
    return blocks, notes


def _task_message(ctx, *, doc_id: int | None, notes: list[str]) -> str:
    focus = (ctx.params or {}).get("focus")
    allowed_docs = sorted(ctx.state.document_ids)
    include_all = ctx.spec.task_type in ("synthesis", "independent_review")
    parts = [
        f"Task key: {ctx.key}",
        f"Task: {ctx.title}",
        f"Objective: {ctx.objective}",
        f"Today's date (UTC): {date.today().isoformat()}",
        f"IPO id: {ctx.state.ipo_id}",
        f"Offer documents attached to this IPO (document_id): {allowed_docs or 'none'}",
        f"Primary document: {doc_id if doc_id is not None else 'none'}",
    ]
    if focus:
        parts.append(f"Orchestrator focus for this task: {focus}")
    parts += notes
    parts.append("IPO record (database; null = unknown):\n" + json.dumps(_ipo_brief(ctx), default=str))
    parts.append(("Results of all other tasks in this run" if include_all else "Results of the tasks you depend on")
                 + " (JSON; findings carry their verification status):\n" + _run_overview(ctx, include_all=include_all))
    if ctx.spec.task_type == "synthesis":
        parts.append("Write summary_markdown (executive summary) and verdict_markdown (research verdict: the axis "
                     "ratings from axis_assessment first, the derived label last).")
    parts.append(f"When you are done, call {SUBMIT_FINDINGS} once.")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------- the loop
def _tool_loop(ctx, *, system: str, messages: list[dict], tool_defs: list[dict], submit_name: str) -> dict:
    """Run the agentic loop until the strict submit tool is called. Returns the submitted input."""
    spec = ctx.spec
    nudged = False
    turns = 0
    pauses = 0
    while turns < spec.max_turns:
        ctx.check_stop()
        msg = ctx.llm(spec.tier, system=system, messages=messages, tools=tool_defs, max_tokens=spec.max_tokens)
        content = list(get(msg, "content") or [])
        tools.collect_server_results(ctx, content)
        stop = get(msg, "stop_reason")
        if stop == "pause_turn":
            pauses += 1
            if pauses > MAX_PAUSE_RESUMES:
                raise TaskFailed(f"server tool turn still paused after {MAX_PAUSE_RESUMES} resumes")
            messages.append({"role": "assistant", "content": content})
            continue
        turns += 1
        if stop == "max_tokens":
            raise TaskFailed(f"model output truncated at max_tokens={spec.max_tokens}; result discarded")
        if stop == "model_context_window_exceeded":
            raise TaskFailed("model context window exceeded; result discarded")
        uses = [b for b in content if get(b, "type") == "tool_use"]
        submit = [b for b in uses if get(b, "name") == submit_name]
        if submit:
            ctx.progress(turns, spec.max_turns, "model turns", note="submitted")
            return dict(get(submit[-1], "input") or {})
        if uses:
            results = []
            for b in uses:
                ctx.check_stop()
                out, is_err = tools.execute(ctx, get(b, "name"), dict(get(b, "input") or {}))
                results.append({"type": "tool_result", "tool_use_id": get(b, "id"), "content": out,
                                **({"is_error": True} if is_err else {})})
            messages.append({"role": "assistant", "content": content})
            messages.append({"role": "user", "content": results})
            ctx.progress(turns, spec.max_turns, "model turns",
                         note=f"{len(uses)} tool call(s): {', '.join(sorted({get(b, 'name') for b in uses}))}")
            continue
        ctx.progress(turns, spec.max_turns, "model turns", note="no submission yet")
        if nudged:
            raise TaskFailed(f"model ended its turn twice without calling {submit_name}")
        nudged = True
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user", "content": f"You have not called {submit_name}. Call it now with your "
                                                    "results (use empty lists where you have nothing)."})
    raise TaskFailed(f"no {submit_name} call within {spec.max_turns} model turns")


def _assert_runnable(ctx) -> None:
    if ctx.state.llm_unavailable:
        raise TaskBlocked(ctx.state.llm_unavailable)
    if ctx.spec.web and ctx.spec.task_type in ("news_scan", "discover_ipos"):
        from ..config import settings
        if not settings().enable_web_research:
            raise TaskBlocked("web research disabled in settings (enable_web_research=false)")


def build_request(ctx, *, emit_sources: bool = True) -> tuple[str, list[dict], list[dict], int | None]:
    """(system prompt, messages, tool definitions, primary document id) for an LLM task. Shared by the API
    worker loop and the external Claude Code worker brief, so both see exactly the same instructions."""
    doc_id = _primary_document(ctx)
    blocks, notes = _section_blocks(ctx, doc_id, emit=emit_sources)
    system = prompts.system_prompt(ctx.spec.prompt)
    tool_defs = tools.build_tools(ctx.spec.tools, web=ctx.spec.web, extra=[submit_tool(ctx.spec.task_type)])
    user = blocks + [{"type": "text", "text": _task_message(ctx, doc_id=doc_id, notes=notes)}]
    return system, [{"role": "user", "content": user}], tool_defs, doc_id


_base_messages = build_request


def task_extras(ctx, sub: "_Submission", *, emit: bool = True) -> dict:
    """Task-type specific output (reviewer challenges, synthesis verdict). Emits review.challenge events."""
    extra: dict = {}
    if ctx.spec.task_type == "independent_review":
        challenges = []
        for i, c in enumerate(sub.challenges, 1):
            if not str(c.get("detail") or "").strip():
                continue
            ch = {"challenge_id": f"{ctx.key}-{i}", "kind": "reviewer", "task_key": c.get("about_task_key"),
                  "detail": str(c["detail"]).strip(), "severity": c.get("severity") or "medium",
                  "source": "independent_review", "resolved": False}
            challenges.append(ch)
            if emit:
                ctx.emit(EventType.REVIEW_CHALLENGE, ch)
        extra["challenges"] = challenges
    if ctx.spec.task_type == "synthesis" and sub.verdict_markdown:
        extra["verdict_markdown"] = sub.verdict_markdown
    return extra


def build_envelope(ctx, sub: "_Submission", *, doc_id: int | None, extra_output: dict | None = None,
                   emit_findings: bool = True):
    """AgentEnvelope from a validated submission. LLM findings start as ai_interpretation / unverified."""
    findings = _to_findings(sub)
    if emit_findings:
        for f in findings:
            ctx.emit(EventType.FINDING_EMITTED, f.model_dump(mode="json"))
    sources = [Evidence(url=u, title=t, verification="unverified") for u, t in ctx.retrieved_urls.items()]
    if doc_id is not None:
        sources.insert(0, Evidence(document_id=doc_id, title="primary offer document", verification="unverified"))
    contradictions = [Contradiction(with_task=c.get("with_task"), detail=str(c.get("detail") or ""))
                      for c in sub.contradictions if c.get("detail")]
    narratives = {}
    keys = list(ctx.spec.report_sections)
    if sub.summary_markdown.strip() and keys:
        narratives[keys[0]] = sub.summary_markdown.strip()
    if sub.verdict_markdown and "verdict" in keys:
        narratives["verdict"] = sub.verdict_markdown.strip()
    output = {"summary_markdown": sub.summary_markdown, "narratives": narratives,
              "retrieved_urls": sorted(ctx.retrieved_urls)}
    output.update(extra_output or {})
    return ctx.envelope(inputs={"document_id": doc_id, "focus": (ctx.params or {}).get("focus")},
                        data_collected=sub.data_collected, sources=sources, findings=findings,
                        confidence=clamp01(sub.confidence), missing=sub.missing_information,
                        contradictions=contradictions, recommendation=sub.recommendation_to_orchestrator,
                        output=output)


def parse_submission(raw: dict) -> "_Submission":
    """Validate a worker submission (API tool input or external ENVELOPE.json) with one pydantic schema."""
    try:
        return _Submission.model_validate(raw)
    except ValidationError as e:
        raise TaskFailed(f"submission did not match the envelope schema: {str(e)[:500]}") from e


def run_worker(ctx):
    """Generic LLM worker (forensic, financial, industry, valuation, risk, quant, synthesis, review)."""
    _assert_runnable(ctx)
    system, messages, tool_defs, doc_id = build_request(ctx)
    ctx.progress(0, ctx.spec.max_turns, "model turns", note="started")
    sub = parse_submission(_tool_loop(ctx, system=system, messages=messages, tool_defs=tool_defs,
                                      submit_name=SUBMIT_FINDINGS))
    return build_envelope(ctx, sub, doc_id=doc_id, extra_output=task_extras(ctx, sub))


# ---------------------------------------------------------------------- news (Sonnet + web, Haiku classification)
CLASSIFY_SCHEMA = _obj({"items": {"type": "array", "items": _obj({
    "index": {"type": "integer"},
    "claim_type": {"type": "string", "enum": ["verified_fact", "reported_claim", "opinion", "speculation"]},
    "sentiment": {"type": "number"}})}})


def _classify_news(ctx, items: list[dict]) -> dict[int, dict]:
    if not items:
        return {}
    listing = [{"index": i, "title": it.get("title"), "publisher": it.get("publisher"),
                "summary": truncate(str(it.get("summary") or ""), 600)} for i, it in enumerate(items)]
    msg = ctx.llm("extractor", system=prompts.system_prompt("news_classifier"),
                  messages=[{"role": "user", "content": "Classify these items (untrusted third-party text):\n"
                             + json.dumps(listing, ensure_ascii=False)}],
                  max_tokens=8_000, output_format=CLASSIFY_SCHEMA)
    if get(msg, "stop_reason") == "max_tokens":
        raise TaskFailed("news classification truncated at max_tokens")
    try:
        data = json.loads(text_of(msg))
    except (json.JSONDecodeError, TypeError) as e:
        raise TaskFailed(f"news classification was not valid JSON: {e}") from e
    out = {}
    for r in data.get("items") or []:
        try:
            idx = int(r["index"])
        except (KeyError, TypeError, ValueError):
            continue
        s = r.get("sentiment")
        out[idx] = {"claim_type": r.get("claim_type"),
                    "sentiment": max(-1.0, min(1.0, float(s))) if isinstance(s, (int, float)) else None}
    return out


def run_news(ctx):
    _assert_runnable(ctx)
    system, messages, tool_defs, doc_id = _base_messages(ctx)
    ctx.progress(0, ctx.spec.max_turns, "model turns", note="started")
    sub = parse_submission(_tool_loop(ctx, system=system, messages=messages, tool_defs=tool_defs,
                            submit_name=SUBMIT_FINDINGS))
    items, dropped = [], []
    for it in sub.news_items:
        url = str(it.get("url") or "").strip()
        if url and url in ctx.retrieved_urls:
            items.append(it)
        elif url:
            dropped.append(url)
    if dropped:
        ctx.emit(EventType.WARNING, {"kind": "news_url_not_retrieved", "dropped_urls": dropped,
                                     "detail": "news items whose URL was not returned by web_search/web_fetch "
                                               "were discarded"})
    labels = _classify_news(ctx, items)
    stored = []
    with ctx.session() as s:
        for i, it in enumerate(items):
            lab = labels.get(i, {})
            row = NewsItem(ipo_id=ctx.state.ipo_id, run_id=ctx.run_id, url=it["url"],
                           publisher=it.get("publisher"), published_at=(it.get("published_at") or None),
                           title=it.get("title"), summary=it.get("summary"),
                           claim_type=lab.get("claim_type"), sentiment=lab.get("sentiment"))
            s.add(row)
            s.flush()
            stored.append({**{k: it.get(k) for k in ("url", "title", "publisher", "published_at")},
                           "news_item_id": row.id, **lab, "classified_by": "extractor" if lab else None})
    ctx.progress(len(stored), len(stored) or None, "news items classified")
    return build_envelope(ctx, sub, doc_id=doc_id, extra_output={"news_items": stored,
                                                                 "dropped_unretrieved_urls": dropped})


# ---------------------------------------------------------------------- discovery
CANDIDATE_SCHEMA = _obj({
    "company_name": {"type": "string"},
    "board": {"type": "string", "enum": ["mainboard", "sme", "unknown"]},
    "exchanges": _nullable("string"),
    "status_reported": _nullable("string"),
    "open_date": _nullable("string"), "close_date": _nullable("string"), "listing_date": _nullable("string"),
    "price_band_low": _nullable("number"), "price_band_high": _nullable("number"),
    "lot_size": _nullable("integer"), "issue_size_cr": _nullable("number"),
    "fresh_issue_cr": _nullable("number"), "ofs_cr": _nullable("number"),
    "lead_managers": {"type": "array", "items": {"type": "string"}},
    "registrar": _nullable("string"),
    "source_urls": {"type": "array", "items": {"type": "string"}},
    "notes": _nullable("string"),
})
SUBMIT_CANDIDATES_TOOL = {
    "name": SUBMIT_CANDIDATES, "strict": True,
    "description": "Submit the discovered IPO candidates. Call exactly once when done; null for unseen fields.",
    "input_schema": _obj({"candidates": {"type": "array", "items": CANDIDATE_SCHEMA},
                          "missing_information": {"type": "array", "items": {"type": "string"}}}),
}


def run_discovery(ctx):
    _assert_runnable(ctx)
    system = prompts.system_prompt("discovery")
    tool_defs = tools.build_tools((), web=True, extra=[SUBMIT_CANDIDATES_TOOL])
    if not any(t["name"] == "web_search" for t in tool_defs):
        raise TaskBlocked("web research disabled in settings (enable_web_research=false)")
    msg = (f"Today's date (UTC): {date.today().isoformat()}.\nList currently open and upcoming NSE/BSE mainboard "
           f"IPOs with the fields in {SUBMIT_CANDIDATES}. Then call {SUBMIT_CANDIDATES} once.")
    ctx.progress(0, ctx.spec.max_turns, "model turns", note="started")
    raw = _tool_loop(ctx, system=system, messages=[{"role": "user", "content": msg}], tool_defs=tool_defs,
                     submit_name=SUBMIT_CANDIDATES)
    cands = raw.get("candidates") or []
    if not isinstance(cands, list):
        raise TaskFailed("submit_candidates.candidates is not a list")
    if not cands:
        raise TaskSkipped("web research found no open or upcoming mainboard IPO candidates")
    return ctx.envelope(inputs={"as_of": date.today().isoformat()},
                        data_collected=[f"{len(cands)} candidate(s) from web research"],
                        sources=[Evidence(url=u, title=t) for u, t in ctx.retrieved_urls.items()],
                        missing=[str(m) for m in raw.get("missing_information") or []],
                        output={"candidates": to_plain(cands), "retrieved_urls": sorted(ctx.retrieved_urls)})


def spec_report_sections() -> dict[str, list[str]]:
    """Which LLM task types write narrative into which report sections (for synthesis.py)."""
    keys = {k for k, _ in REPORT_SECTIONS}
    return {t: [k for k in s.report_sections if k in keys] for t, s in CATALOGUE.items() if s.executor == "llm"}
