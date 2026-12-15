"""Reviewer code checks (Blueprint §7.3 trust rules), run as the `verify` task.

1. Every document quote is string-matched with documents.service.verify_quote. A miss downgrades the finding to
   data_class 'unverified' (evidence 'quote_mismatch') and emits `review.challenge`; a quote found on a
   different page than cited is corrected and emits `review.challenge` + `review.resolved`.
   Fully quote-matched facts/reported claims take the document's data class (BUILD_PLAN §5).
2. Web evidence must be a URL the task actually retrieved, otherwise the finding is downgraded.
3. Findings without any evidence: facts are dropped, everything else is downgraded to 'unverified'.
4. Calculations are recomputed through ipo_intel.analytics (ratios, valuation) and compared.
5. Numbers that disagree across tasks (issue terms from the IPO record vs. the offer document) are flagged.
Updated envelopes are written back to the tasks they belong to, so the API and the report show the downgrade.
"""
from __future__ import annotations

import logging
import math
import re
from typing import Any

from sqlalchemy import select

from ..contracts import AgentEnvelope, Calculation, EventType, Finding
from ..db.models import AgentTask, Document, FinancialLine, IPO, Source
from .errors import DependencyUnavailable, require
from .util import to_plain

log = logging.getLogger(__name__)

SKIP_TYPES = {"verify", "synthesis", "independent_review", "assemble_report"}
REL_TOL = 0.005
DOC_CLASS_FALLBACK = None   # unknown document class -> keep ai_interpretation


def _num(x: Any) -> float | None:
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _close(a: float, b: float, rel: float = REL_TOL) -> bool:
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-9)


class _Challenges:
    def __init__(self, ctx, prefix: str = "verify"):
        self.ctx = ctx
        self.prefix = prefix
        self.items: list[dict] = []

    def raise_(self, kind: str, *, task_key: str | None, detail: str, severity: str = "medium",
               resolved: bool = False, resolution: str | None = None, **extra: Any) -> dict:
        ch = {"challenge_id": f"{self.prefix}-{len(self.items) + 1}", "kind": kind, "task_key": task_key, "detail": detail,
              "severity": severity, "source": "verify", "resolved": resolved, **extra}
        self.items.append(ch)
        self.ctx.emit(EventType.REVIEW_CHALLENGE, {k: v for k, v in ch.items() if k != "resolution"})
        if resolved:
            ch["resolution"] = resolution
            self.ctx.emit(EventType.REVIEW_RESOLVED, {"challenge_id": ch["challenge_id"], "task_key": task_key,
                                                      "resolution": resolution})
        return ch


def _doc_classes(s, doc_ids: set[int]) -> dict[int, str | None]:
    out: dict[int, str | None] = {}
    for d in s.execute(select(Document).where(Document.id.in_(doc_ids))).scalars().all() if doc_ids else []:
        src = s.get(Source, d.source_id) if d.source_id else None
        out[d.id] = src.data_class if src else DOC_CLASS_FALLBACK
    return out


# ---- citing the platform's own computed outputs ------------------------------------------------------------------
# An LLM worker may cite a number computed by a code task of the same run as evidence {url: "system://<task_key>"}.
# It is accepted only if that task is a succeeded code task, and every number in the claim is found in the task's
# stored output (dates, years and small integers excepted). Otherwise the finding is downgraded with a challenge.
_SYS_URL = re.compile(r"^system://([a-z0-9_]+)$")
_DATE = re.compile(r"\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+\d{4}\b", re.I)
_NUM_TOK = re.compile(r"(?<![A-Za-z])[-+]?\d[\d,]*(?:\.\d+)?%?")


def _system_output(ctx, task_key: str) -> dict | None:
    with ctx.session() as s:
        row = s.execute(select(AgentTask.envelope, AgentTask.status, AgentTask.executor).where(
            AgentTask.run_id == ctx.state.run_id, AgentTask.key == task_key)).first()
    if row is None or row[1] != "succeeded" or row[2] != "code":
        return None
    return row[0] or {}


def _numbers(obj: Any, out: list[float]) -> list[float]:
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        if math.isfinite(obj):
            out.append(float(obj))
    elif isinstance(obj, str):
        for t in _NUM_TOK.findall(obj):
            try:
                out.append(float(t.replace(",", "").rstrip("%")))
            except ValueError:
                pass
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _numbers(str(k).replace("_", " "), out)     # thresholds live in keys, e.g. 'gain_gt_10'
            _numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _numbers(v, out)
    return out


def _untraced_number(claim: str, values: list[float]) -> str | None:
    """First number in the claim that does not appear in the cited output (as value or percentage), else None."""
    text = _DATE.sub(" ", claim)
    for tok in _NUM_TOK.findall(text):
        t = tok.replace(",", "").lstrip("+")
        pct = t.endswith("%")
        try:
            x = float(t.rstrip("%"))
        except ValueError:
            continue
        if not pct and x.is_integer() and (abs(x) <= 12 or 1900 <= abs(x) <= 2100):
            continue                                   # quarters, small counts, years
        cands = [x / 100, x] if pct else [x, x / 100]     # "10%" may appear as 0.10 or as the 10 in gain_gt_10
        if not any(abs(c - v) <= max(0.0006, 0.005 * abs(v)) for c in cands for v in values):
            return tok
    return None


def _check_finding(ctx, ch: _Challenges, key: str, f: Finding, *, retrieved: set[str], vq: Any,
                   doc_class: dict[int, str | None], stats: dict) -> Finding | None:
    stats["checked"] += 1
    has_doc = [e for e in f.evidence if e.document_id is not None and e.quote]
    has_url = [e for e in f.evidence if e.url]
    # Code-derived findings may cite a database record (source_id); LLM findings cannot (no such schema field).
    has_ref = [e for e in f.evidence if e.source_id] if f.data_class == "derived" else []
    if not has_doc and not has_url and not has_ref:
        stats["no_evidence"] += 1
        if f.type == "fact":
            ch.raise_("no_evidence", task_key=key, severity="medium",
                      detail=f"fact without evidence dropped: {f.claim[:200]}")
            stats["dropped"] += 1
            return None
        ch.raise_("no_evidence", task_key=key, severity="low",
                  detail=f"finding without evidence downgraded to unverified: {f.claim[:200]}")
        return f.model_copy(update={"data_class": "unverified", "confidence": min(f.confidence, 0.3)})
    ok = True
    for e in f.evidence:
        if e.document_id is not None and e.quote:
            if e.document_id not in ctx.state.document_ids:
                e.verification = "quote_mismatch"
                ok = False
                ch.raise_("foreign_document", task_key=key, severity="high", claim=f.claim[:200],
                          detail=f"cites document {e.document_id}, which is not attached to this IPO")
                continue
            with ctx.session() as s:
                res = vq(s, e.document_id, e.page, e.quote)
            found, page_no = bool(getattr(res, "found", False)), getattr(res, "page_no", None)
            if found and (e.page is None or page_no in (None, e.page)):
                e.verification = "quote_matched"
                stats["quote_matched"] += 1
                if e.page is None and page_no is not None:
                    e.page = page_no
            elif found:
                ch.raise_("page_mismatch", task_key=key, severity="low", resolved=True, claim=f.claim[:200],
                          detail=f"quote cited on page {e.page} was found on page {page_no}",
                          resolution=f"evidence page corrected to {page_no} (quote matched, method "
                                     f"{getattr(res, 'method', None)})")
                e.page, e.verification = page_no, "quote_matched"
                stats["quote_matched"] += 1
            else:
                e.verification = "quote_mismatch"
                ok = False
                stats["quote_mismatch"] += 1
                ch.raise_("quote_mismatch", task_key=key, severity="high" if f.materiality == "high" else "medium",
                          claim=f.claim[:200], document_id=e.document_id, page=e.page, quote=e.quote[:300],
                          score=getattr(res, "score", None),
                          detail="quoted text not found in the stored document (possible hallucination)")
        elif e.url and _SYS_URL.match(e.url):
            ref = _SYS_URL.match(e.url).group(1)
            out = _system_output(ctx, ref)
            if out is None:
                ok = False
                stats["url_not_retrieved"] += 1
                ch.raise_("system_ref_invalid", task_key=key, severity="medium", claim=f.claim[:200], url=e.url,
                          detail=f"cited platform output '{ref}' is not a succeeded code task of this run")
                continue
            bad = _untraced_number(f.claim, _numbers(out, []))
            if bad is not None:
                ok = False
                ch.raise_("untraced_number", task_key=key, severity="medium", claim=f.claim[:200], url=e.url,
                          detail=f"number {bad!r} in the claim does not appear in the output of '{ref}'")
                continue
            e.verification, e.source_id = "recomputed", f"task:{ref}"
            stats["system_traced"] = stats.get("system_traced", 0) + 1
        elif e.url:
            if e.url not in retrieved:
                ok = False
                stats["url_not_retrieved"] += 1
                ch.raise_("url_not_retrieved", task_key=key, severity="medium", claim=f.claim[:200], url=e.url,
                          detail="cited URL was not returned by this task's web_search/web_fetch calls")
    if not ok:
        return f.model_copy(update={"data_class": "unverified"})
    sys_ev = [e for e in f.evidence if e.url and _SYS_URL.match(e.url)]
    if sys_ev and len(sys_ev) == len([e for e in f.evidence if e.url or e.document_id is not None]):
        return f.model_copy(update={"data_class": "derived"})
    docs = {e.document_id for e in f.evidence if e.document_id is not None}
    if (f.type in ("fact", "reported_claim") and has_doc and not has_url
            and all(e.verification == "quote_matched" for e in has_doc)):
        classes = {doc_class.get(d) for d in docs}
        if len(classes) == 1 and None not in classes:
            return f.model_copy(update={"data_class": classes.pop()})
    return f


def _new_stats() -> dict:
    return {"checked": 0, "quote_matched": 0, "quote_mismatch": 0, "no_evidence": 0, "dropped": 0,
            "url_not_retrieved": 0}


def _check_findings(ctx, ch: _Challenges, key: str, env: AgentEnvelope, *, vq: Any,
                    doc_class: dict[int, str | None], stats: dict, retrieved: set[str] | None = None) -> bool:
    """Check every finding of one envelope in place. Returns True if anything changed."""
    if retrieved is None:
        retrieved = {e.url for e in env.sources if e.url} | set((env.output or {}).get("retrieved_urls") or [])
    new: list[Finding] = []
    changed = False
    for f in env.findings:
        before = f.model_dump(mode="json")
        nf = _check_finding(ctx, ch, key, f.model_copy(deep=True), retrieved=retrieved, vq=vq,
                            doc_class=doc_class, stats=stats)
        if nf is None or nf.model_dump(mode="json") != before:
            changed = True
        if nf is not None:
            new.append(nf)
    env.findings = new
    return changed


def _needs_quotes(envs: list[AgentEnvelope]) -> bool:
    return any(e.document_id is not None and e.quote for env in envs for f in env.findings for e in f.evidence)


def check_envelope(ctx, key: str, env: AgentEnvelope, *, retrieved: set[str] | None = None,
                   prefix: str | None = None) -> tuple[AgentEnvelope, dict, list[dict]]:
    """Trust-rule checks for one submitted envelope (used for external Claude Code submissions): quote match,
    downgrade, evidence-less claims dropped/downgraded, review.challenge events. Raises DependencyUnavailable
    when quotes need checking but documents.service.verify_quote is missing."""
    vq = require("ipo_intel.documents.service", "verify_quote") if _needs_quotes([env]) else None
    with ctx.session() as s:
        doc_class = _doc_classes(s, {e.document_id for f in env.findings for e in f.evidence
                                     if e.document_id is not None})
    ch = _Challenges(ctx, prefix or f"{key}-check")
    stats = _new_stats()
    _check_findings(ctx, ch, key, env, vq=vq, doc_class=doc_class, stats=stats, retrieved=retrieved)
    return env, stats, ch.items


def _recompute(ctx, ch: _Challenges, envs: dict[str, tuple[str, AgentEnvelope]]) -> list[dict]:
    out: list[dict] = []
    by_type = {t: (k, e) for k, (t, e) in envs.items()}
    if "ratios" in by_type:
        key, env = by_type["ratios"]
        compute = require("ipo_intel.analytics.ratios", "compute_ratios")
        ids = env.inputs.get("line_ids") or []
        with ctx.session() as s:
            lines = list(s.execute(select(FinancialLine).where(FinancialLine.id.in_(ids))
                                   .order_by(FinancialLine.period_index, FinancialLine.id)).scalars().all()) if ids else []
            fresh = to_plain(compute(lines)) or {}
        out += _compare_calcs(ch, key, env.calculations, {k: (v or {}).get("value") for k, v in fresh.items()})
    if "valuation" in by_type:
        key, env = by_type["valuation"]
        at_band = require("ipo_intel.analytics.valuation", "valuation_at_band")
        ids = env.inputs.get("line_ids") or []
        with ctx.session() as s:
            ipo = s.get(IPO, ctx.state.ipo_id)
            lines = list(s.execute(select(FinancialLine).where(FinancialLine.id.in_(ids))
                                   .order_by(FinancialLine.period_index, FinancialLine.id)).scalars().all()) if ids else []
            fresh = to_plain(at_band(ipo, lines, shares_post_issue=ipo.post_issue_shares)) or {}
        out += _compare_calcs(ch, key, env.calculations,
                              {k: (v or {}).get("value") for k, v in (fresh.get("metrics") or {}).items()})
    return out


def _compare_calcs(ch: _Challenges, key: str, calcs: list[Calculation], fresh: dict[str, Any]) -> list[dict]:
    rows = []
    for c in calcs:
        if c.name not in fresh:
            continue
        a, b = _num(c.result), _num(fresh[c.name])
        match = (a is None and b is None) or (a is not None and b is not None and _close(a, b, 1e-9))
        rows.append({"task_key": key, "name": c.name, "original": c.result, "recomputed": fresh[c.name],
                     "match": match})
        if not match:
            ch.raise_("recompute_mismatch", task_key=key, severity="high",
                      detail=f"{c.name}: stored {c.result} but recomputation gives {fresh[c.name]}")
    return rows


def _cross_numbers(ch: _Challenges, envs: dict[str, tuple[str, AgentEnvelope]]) -> list[dict]:
    """Same-named numeric calculations from different tasks must agree (e.g. issue terms)."""
    seen: dict[str, list[tuple[str, float]]] = {}
    for key, (ttype, env) in envs.items():
        for c in env.calculations:
            v = _num(c.result)
            if v is not None:
                seen.setdefault(c.name, []).append((key, v))
    conflicts = []
    for name, vals in seen.items():
        keys = {k for k, _ in vals}
        if len(keys) < 2:
            continue
        base_k, base_v = vals[0]
        for k, v in vals[1:]:
            if k != base_k and not _close(base_v, v):
                conflicts.append({"name": name, "a": {"task": base_k, "value": base_v}, "b": {"task": k, "value": v}})
                ch.raise_("number_conflict", task_key=k, severity="medium",
                          detail=f"{name}: {base_k} has {base_v}, {k} has {v}")
    return conflicts


def run_verify(ctx) -> AgentEnvelope:
    with ctx.session() as s:
        rows = s.execute(select(AgentTask).where(AgentTask.run_id == ctx.run_id, AgentTask.status == "succeeded")
                         .order_by(AgentTask.id)).scalars().all()
        envs: dict[str, tuple[str, AgentEnvelope]] = {}
        task_ids: dict[str, int] = {}
        for t in rows:
            if t.task_type in SKIP_TYPES or not t.envelope:
                continue
            envs[t.key] = (t.task_type, AgentEnvelope.model_validate(t.envelope))
            task_ids[t.key] = t.id
    needs_quotes = _needs_quotes([env for _, env in envs.values()])
    vq = require("ipo_intel.documents.service", "verify_quote") if needs_quotes else None
    with ctx.session() as s:
        doc_class = _doc_classes(s, {e.document_id for _, env in envs.values() for f in env.findings
                                     for e in f.evidence if e.document_id is not None})
    ch = _Challenges(ctx)
    stats = _new_stats()
    total = sum(len(env.findings) for _, env in envs.values())
    done = 0
    for key, (ttype, env) in envs.items():
        ctx.check_stop()
        if not env.findings:
            continue
        n = len(env.findings)
        if (env.output or {}).get("verified_at_submit"):
            done += n          # external submission: already quote-checked when it was submitted
            continue
        if _check_findings(ctx, ch, key, env, vq=vq, doc_class=doc_class, stats=stats):
            with ctx.session() as s:
                t = s.get(AgentTask, task_ids[key])
                t.envelope = env.model_dump(mode="json")
        done += n
        ctx.progress(done, total or None, "findings checked", note=key)
    recomputed: list[dict] = []
    try:
        recomputed = _recompute(ctx, ch, envs)
    except DependencyUnavailable as e:
        ctx.emit(EventType.WARNING, {"kind": "recompute_unavailable", "detail": e.reason})
    conflicts = _cross_numbers(ch, envs)
    unresolved = [c for c in ch.items if not c["resolved"]]
    return ctx.envelope(
        inputs={"tasks_checked": sorted(envs)},
        data_collected=[f"{stats['checked']} finding(s) checked in {len(envs)} task(s)",
                        f"{len(recomputed)} calculation(s) recomputed"],
        calculations=[Calculation(name=f"recompute:{r['task_key']}.{r['name']}", formula_ref="agents.verify.recompute",
                                  inputs={"original": r["original"]}, result=r["recomputed"]) for r in recomputed],
        confidence=1.0,
        missing=[] if not unresolved else [f"{len(unresolved)} unresolved challenge(s)"],
        output={**stats, "challenges": ch.items, "recomputed": recomputed, "number_conflicts": conflicts,
                "quote_verification_available": vq is not None or not needs_quotes})
