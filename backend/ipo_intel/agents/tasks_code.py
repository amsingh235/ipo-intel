"""Deterministic (code) tasks. Each takes a TaskContext and returns a contracts.AgentEnvelope.

Sibling modules (documents, analytics, ML) are imported lazily; when one is missing the task fails with
"dependency unavailable: <module>.<func>: <error>" instead of producing stand-in output.
"""
from __future__ import annotations

import logging
import math
import re
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..contracts import Calculation, Contradiction, Evidence, EventType, Finding
from ..db.models import (IPO, Assessment, Company, Document, DocumentSection, FinancialLine,
                         GMPObservation, ListingOutcome, PeerMapping, Prediction, Source, SubscriptionSnapshot,
                         ValuationSnapshot)
from .errors import DependencyUnavailable, TaskFailed, TaskSkipped, require
from .tools import ipo_facts
from .util import get, to_plain

log = logging.getLogger(__name__)

DOC_PRIORITY = {"RHP": 0, "prospectus": 1, "addendum": 2, "DRHP": 3}
_STOP = {"ipo", "research", "analyse", "analyze", "analysis", "the", "of", "on", "for", "limited", "ltd", "ltd.",
         "pvt", "private", "report", "company", "please", "deep", "dive", "into", "about", "a", "an"}
ACTIVE_STATUSES = ("open", "upcoming", "rhp_filed", "drhp_filed", "closed")
NUM_FIELDS = ("price_band_low", "price_band_high", "issue_price", "lot_size", "face_value", "issue_size_cr",
              "fresh_issue_cr", "ofs_cr", "promoter_holding_pre", "promoter_holding_post")


# ---------------------------------------------------------------------- helpers
def _load_ipo(ctx, s: Session) -> IPO:
    if ctx.state.ipo_id is None:
        raise TaskFailed("no IPO resolved for this run")
    ipo = s.get(IPO, ctx.state.ipo_id)
    if ipo is None:
        raise TaskFailed(f"IPO {ctx.state.ipo_id} not found")
    return ipo


def _norm_query(q: str) -> list[str]:
    toks = re.findall(r"[a-z0-9&]+", (q or "").lower())
    return [t for t in toks if t not in _STOP]


def find_ipo(s: Session, ipo_id: int | None, query: str) -> tuple[IPO | None, list[dict]]:
    """Resolve the run's IPO. Exact name/symbol match first, then all-token partial match.
    Returns (ipo or None, other candidates)."""
    if ipo_id is not None:
        return s.get(IPO, ipo_id), []
    toks = _norm_query(query)
    if not toks:
        return None, []
    phrase = " ".join(toks)
    exact = s.execute(select(IPO).join(Company).where(or_(
        func.lower(Company.legal_name) == phrase, func.lower(Company.short_name) == phrase,
        func.lower(Company.nse_symbol) == phrase, func.lower(Company.legal_name) == phrase + " limited",
        func.lower(Company.legal_name) == phrase + " ltd"))).scalars().all()
    rows = exact
    if not rows:
        conds = [or_(Company.legal_name.ilike(f"%{t}%"), Company.short_name.ilike(f"%{t}%"),
                     Company.nse_symbol.ilike(t)) for t in toks]
        rows = s.execute(select(IPO).join(Company).where(*conds).limit(50)).scalars().all()
    if not rows:
        return None, []

    def rank(i: IPO) -> tuple:
        return (0 if i.status in ACTIVE_STATUSES else 1,
                -(i.open_date.toordinal() if i.open_date else 0), -(i.id or 0))
    rows = sorted(rows, key=rank)
    alts = [{"ipo_id": r.id, "company": r.company.legal_name, "status": r.status,
             "open_date": r.open_date.isoformat() if r.open_date else None} for r in rows[1:10]]
    return rows[0], alts


def _primary_doc_id(ctx) -> int | None:
    out = ctx.dep_output("load_documents") or {}
    pid = out.get("primary_document_id")
    return int(pid) if pid else None


def _lines_for(s: Session, ipo_id: int, ids: list[int] | None = None) -> list[FinancialLine]:
    q = select(FinancialLine)
    q = q.where(FinancialLine.id.in_(ids)) if ids else q.where(FinancialLine.ipo_id == ipo_id)
    return list(s.execute(q.order_by(FinancialLine.period_index, FinancialLine.id)).scalars().all())


def _persist_new(s: Session, objs: list[Any], **defaults: Any) -> None:
    """Add objects returned by a service that are not yet in the session; fill provenance links if empty."""
    from sqlalchemy import inspect as sa_inspect
    for o in objs:
        for k, v in defaults.items():
            if hasattr(o, k) and getattr(o, k, None) is None and v is not None:
                setattr(o, k, v)
        st = sa_inspect(o, raiseerr=False)
        if st is not None and (st.transient or st.detached):
            s.merge(o) if st.detached else s.add(o)
    s.flush()


def _calcs_from_mapping(prefix: str, mapping: dict, version: str | None = None) -> list[Calculation]:
    """Turn {name: RatioValue-like dict} analytics output into Calculations (formula_ref = code reference)."""
    out = []
    for name, v in (mapping or {}).items():
        if isinstance(v, dict) and ("value" in v or "result" in v):
            inputs = dict(v.get("inputs") or {})
            if v.get("formula"):
                inputs["formula"] = v["formula"]
            if v.get("period"):
                inputs["period"] = v["period"]
            out.append(Calculation(name=str(name), formula_ref=f"{prefix}.{name}" + (f"@{version}" if version else ""),
                                   inputs=inputs, result=v.get("value", v.get("result")), unit=v.get("unit")))
    return out


def _evidence_list(raw: Any) -> list[Evidence]:
    out = []
    for e in raw or []:
        d = to_plain(e)
        if isinstance(d, dict):
            try:
                out.append(Evidence.model_validate({k: d.get(k) for k in Evidence.model_fields if k in d}))
            except Exception:  # noqa: BLE001
                continue
    return out


def _issue_context(s: Session, ipo: IPO) -> Any:
    """analytics.context.load_issue_context: IPO + financial lines + subscription + peer mappings."""
    load = require("ipo_intel.analytics.context", "load_issue_context")
    return load(s, ipo.id)


# ---------------------------------------------------------------------- resolve / documents
def resolve_ipo(ctx):
    with ctx.session() as s:
        ipo, alts = find_ipo(s, ctx.state.ipo_id, ctx.state.query)
        if ipo is None:
            raise TaskFailed(f"No IPO in the database matches {ctx.state.query!r}. Add it via manual entry "
                             "(POST /api/ipos) or run discovery first; nothing was assumed.")
        src = s.get(Source, ipo.source_id)
        facts = ipo_facts(ipo, src)
        ipo_id, company = ipo.id, ipo.company.legal_name
        source_ev = Evidence(source_id=ipo.source_id, title=src.name if src else None, url=src.url if src else None)
        data_class = ipo.data_class
    with ctx.state.lock:
        ctx.state.ipo_id = ipo_id
    ctx.emit(EventType.SOURCE_FETCHED, {"source_id": facts.get("source_id"), "title": source_ev.title,
                                        "data_class": data_class, "via": "ipo record"})
    if alts:
        ctx.emit(EventType.WARNING, {"kind": "ambiguous_ipo_match", "chosen": {"ipo_id": ipo_id, "company": company},
                                     "alternatives": alts})
    missing = [f"{f} not recorded" for f in ("price_band_low", "price_band_high", "lot_size", "issue_size_cr",
                                             "open_date", "close_date") if facts.get(f) is None]
    calcs = [Calculation(name=f, formula_ref=f"db.ipo.{f}", inputs={"source_id": facts.get("source_id"),
                                                                     "data_class": data_class},
                         result=facts[f], unit="INR crore" if f.endswith("_cr") else None)
             for f in NUM_FIELDS if facts.get(f) is not None]
    return ctx.envelope(inputs={"query": ctx.state.query, "ipo_id": ipo_id},
                        data_collected=[f"IPO record #{ipo_id} ({company})"], sources=[source_ev],
                        calculations=calcs, confidence=1.0, missing=missing,
                        output={"ipo_id": ipo_id, "company_name": company, "ipo": facts, "alternatives": alts})


def load_documents(ctx):
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        docs = s.execute(select(Document).where(Document.ipo_id == ipo.id)).scalars().all()
        usable = [d for d in docs if not (d.status or "").startswith("failed")]
        failed = [d for d in docs if (d.status or "").startswith("failed")]
        if not usable:
            extra = f" ({len(failed)} failed to parse)" if failed else ""
            raise TaskSkipped("No offer document (DRHP/RHP) ingested for this IPO" + extra +
                              "; upload one via POST /api/ipos/{id}/documents")
        usable.sort(key=lambda d: (DOC_PRIORITY.get(d.doc_type, 9),
                                   -(d.published_on.toordinal() if d.published_on else 0), -d.id))
        out_docs = []
        for i, d in enumerate(usable, 1):
            secs = s.execute(select(DocumentSection).where(DocumentSection.document_id == d.id)
                             .order_by(DocumentSection.page_start)).scalars().all()
            src = s.get(Source, d.source_id) if d.source_id else None
            out_docs.append({"document_id": d.id, "doc_type": d.doc_type, "title": d.title, "n_pages": d.n_pages,
                             "status": d.status, "published_on": to_plain(d.published_on), "url": d.url,
                             "source_id": d.source_id, "data_class": src.data_class if src else None,
                             "sections": [{"key": x.key, "title": x.title, "page_start": x.page_start,
                                           "page_end": x.page_end, "confidence": x.confidence} for x in secs]})
            ctx.progress(i, len(usable), "documents")
    with ctx.state.lock:
        ctx.state.document_ids.update(d["document_id"] for d in out_docs)
    for d in out_docs:
        ctx.emit(EventType.SOURCE_FETCHED, {"document_id": d["document_id"], "title": d["title"],
                                            "doc_type": d["doc_type"], "n_pages": d["n_pages"],
                                            "data_class": d["data_class"], "via": "document store"})
    primary = out_docs[0]
    missing = []
    if not primary["sections"]:
        missing.append(f"document {primary['document_id']} has no segmented sections")
    missing += [f"document {d.id} failed to parse: {d.status}" for d in failed]
    return ctx.envelope(inputs={"ipo_id": ctx.state.ipo_id},
                        data_collected=[f"{len(out_docs)} document(s); primary {primary['doc_type']} "
                                        f"#{primary['document_id']} ({primary['n_pages']} pages)"],
                        sources=[Evidence(document_id=d["document_id"], title=d["title"], url=d["url"],
                                          source_id=d["source_id"]) for d in out_docs],
                        confidence=1.0, missing=missing,
                        output={"primary_document_id": primary["document_id"], "documents": out_docs})


def offer_terms(ctx):
    doc_id = _primary_doc_id(ctx)
    if doc_id is None:
        raise TaskSkipped("no offer document available")
    extract = require("ipo_intel.documents.service", "extract_offer_terms")
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        facts = list(extract(s, doc_id) or [])
        _persist_new(s, facts, ipo_id=ipo.id, run_id=ctx.run_id, task_id=ctx.task_id)
        rows = [{"fact_id": f.id, "field": f.field, "value": to_plain(f.value), "unit": f.unit, "page": f.page,
                 "quote": f.quote, "data_class": f.data_class, "verification": f.verification,
                 "extracted_by": f.extracted_by, "document_id": f.document_id} for f in facts]
        db_vals = {k: getattr(ipo, k) for k in NUM_FIELDS}
    contradictions, calcs = [], []
    for i, r in enumerate(rows, 1):
        ctx.emit(EventType.FACT_EXTRACTED, {k: r[k] for k in ("fact_id", "field", "value", "page", "verification",
                                                              "data_class")})
        if i % 10 == 0 or i == len(rows):
            ctx.progress(i, len(rows), "facts")
        for name, v in _comparable(r["field"], r["value"]):
            if name not in db_vals:
                continue
            calcs.append(Calculation(name=name, formula_ref=f"documents.extract_offer_terms:{r['extracted_by']}",
                                     inputs={"document_id": r["document_id"], "page": r["page"],
                                             "field": r["field"]}, result=v, unit=r["unit"]))
            dbv = db_vals[name]
            if dbv is not None and _differs(float(dbv), float(v)):
                contradictions.append(Contradiction(with_task="resolve_ipo",
                                                    detail=f"{name}: document p.{r['page']} says {v}, "
                                                           f"IPO record says {dbv}"))
    if not rows:
        raise TaskSkipped("deterministic extractor found no offer terms in the primary document")
    return ctx.envelope(inputs={"document_id": doc_id}, data_collected=[f"{len(rows)} offer-term fact(s)"],
                        sources=[Evidence(document_id=doc_id)], calculations=calcs, confidence=0.9,
                        contradictions=contradictions, output={"facts": rows})


_FACT_TO_IPO = {"offer_size_cr": "issue_size_cr", "issue_size_cr": "issue_size_cr", "fresh_issue_cr": "fresh_issue_cr",
                "ofs_cr": "ofs_cr", "lot_size": "lot_size", "face_value": "face_value"}


def _comparable(field: str, value: Any) -> list[tuple[str, float]]:
    """Map an extracted offer-term fact onto IPO-record field names for cross-checking (numbers only)."""
    def num(x: Any) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    if field == "price_band" and isinstance(value, dict):
        return [(f"price_band_{k}", float(value[k])) for k in ("low", "high") if num(value.get(k))]
    if field in _FACT_TO_IPO and num(value):
        return [(_FACT_TO_IPO[field], float(value))]
    return []


def _differs(a: float, b: float, rel: float = 0.005) -> bool:
    return abs(a - b) > rel * max(abs(a), abs(b), 1e-9)


# ---------------------------------------------------------------------- financials, ratios, flags, valuation
def financial_extract(ctx):
    doc_id = _primary_doc_id(ctx)
    missing: list[str] = []
    new_ids: list[int] = []
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        existing = _lines_for(s, ipo.id)
    if doc_id is not None:
        try:
            extract = require("ipo_intel.documents.service", "extract_financial_tables")
            with ctx.session() as s:
                lines = list(extract(s, doc_id) or [])
                _persist_new(s, lines, ipo_id=ctx.state.ipo_id, document_id=doc_id)
                new_ids = [ln.id for ln in lines if ln.id is not None]
            if not lines:
                missing.append(f"no restated financial table parsed from document {doc_id}")
        except DependencyUnavailable as e:
            if not existing:
                raise
            missing.append(e.reason)
            ctx.emit(EventType.WARNING, {"kind": "dependency_unavailable", "detail": e.reason,
                                         "fallback": "using financial lines already in the database"})
    with ctx.session() as s:
        lines = _lines_for(s, ctx.state.ipo_id)
        rows = [{"id": ln.id, "period_label": ln.period_label, "period_end": to_plain(ln.period_end),
                 "period_months": ln.period_months, "statement": ln.statement, "line_item": ln.line_item,
                 "value": ln.value, "unit": ln.unit, "page": ln.page, "data_class": ln.data_class,
                 "verification": ln.verification, "document_id": ln.document_id, "source_id": ln.source_id}
                for ln in lines]
    if not rows:
        raise TaskSkipped("no financial lines available: " + (
            f"the deterministic parser found no restated financial table in document {doc_id}" if doc_id is not None
            else "no offer document") + " and the dataset has no financial lines for this IPO")
    ctx.progress(len(rows), len(rows), "financial lines")
    units = sorted({r["unit"] for r in rows if r["unit"]})
    if "unknown" in units:
        missing.append("some lines have an unknown unit")
    return ctx.envelope(inputs={"document_id": doc_id},
                        data_collected=[f"{len(rows)} financial line(s); {len(new_ids)} newly parsed"],
                        sources=[Evidence(document_id=doc_id)] if doc_id else [], confidence=0.8, missing=missing,
                        output={"line_ids": [r["id"] for r in rows], "lines": rows, "units": units,
                                "periods": sorted({r["period_label"] for r in rows if r["period_label"]})})


def ratios(ctx):
    compute = require("ipo_intel.analytics.ratios", "compute_ratios")
    ids = (ctx.dep_output("financial_extract") or {}).get("line_ids") or []
    with ctx.session() as s:
        lines = _lines_for(s, ctx.state.ipo_id, ids)
        res = compute(lines)
    out = to_plain(res) or {}
    calcs = _calcs_from_mapping("analytics.ratios", out)
    missing = [f"{k}: missing {', '.join(map(str, v.get('missing') or [])) or 'inputs'}"
               for k, v in out.items() if isinstance(v, dict) and v.get("value") is None]
    ctx.progress(len(out), len(out) or None, "ratios")
    return ctx.envelope(inputs={"line_ids": ids}, data_collected=[f"{len(calcs)} ratio(s) computed"],
                        calculations=calcs, confidence=0.9, missing=missing, output={"ratios": out})


_SEV = {"severe": "high", "concern": "high", "watch": "medium", "info": "low"}


def red_flags(ctx):
    evaluate_report = require("ipo_intel.analytics.red_flags", "evaluate_report")
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        ictx = _issue_context(s, ipo)
        rep = to_plain(evaluate_report(ictx)) or {}
    flags = rep.get("flags") or []
    findings = []
    for d in flags:
        findings.append(Finding(claim=f"{d.get('title')}: {d.get('detail')}", type="red_flag",
                                data_class="derived", evidence=_evidence_list(d.get("evidence")),
                                confidence=1.0, materiality=_SEV.get(str(d.get("severity")), "medium"),
                                axis="governance_forensics"))
    for fd in findings:
        ctx.emit(EventType.FINDING_EMITTED, fd.model_dump(mode="json"))
    not_eval = rep.get("not_evaluated") or []
    n_rules = len(flags) + len(not_eval) + len(rep.get("passed") or [])
    ctx.progress(n_rules, n_rules or None, "rules evaluated")
    calcs = [Calculation(name=f"red_flag.{d.get('rule_id')}", formula_ref=f"analytics.red_flags.{d.get('rule_id')}"
                         f"@{d.get('rule_version') or rep.get('rule_version')}",
                         inputs={"threshold": d.get("threshold")}, result=d.get("value")) for d in flags]
    return ctx.envelope(inputs={"ipo_id": ctx.state.ipo_id, "rule_version": rep.get("rule_version")},
                        data_collected=[f"{n_rules} rule(s): {len(flags)} triggered, {len(rep.get('passed') or [])} "
                                        f"passed, {len(not_eval)} not evaluated (missing inputs)"],
                        findings=findings, calculations=calcs, confidence=0.9,
                        missing=[f"rule {n.get('rule_id')} ({n.get('title')}) not evaluated: missing "
                                 f"{', '.join(n.get('missing') or [])}" for n in not_eval],
                        output={"flags": flags, "not_evaluated": not_eval, "passed": rep.get("passed") or [],
                                "rule_version": rep.get("rule_version")})


def _compute_valuation(s: Session, ipo: IPO, line_ids: list[int]) -> tuple[Any, Any, int, list[str]]:
    """(ValuationResult, PeerComparison | None, n_peers, notes) via analytics."""
    at_band = require("ipo_intel.analytics.valuation", "valuation_at_band")
    lines = _lines_for(s, ipo.id, line_ids)
    res = at_band(ipo, lines, shares_post_issue=ipo.post_issue_shares)
    maps = s.execute(select(PeerMapping).where(PeerMapping.ipo_id == ipo.id)).scalars().all()
    if not maps:
        return res, None, 0, ["no peer set recorded for this IPO (RHP 'Basis for Offer Price' peers not extracted)"]
    peers = require("ipo_intel.analytics.context", "peers_from_mappings")(maps)
    comp = require("ipo_intel.analytics.valuation", "peer_comparison")(res, peers)
    return res, comp, len(peers), []


def valuation(ctx):
    ids = (ctx.dep_output("financial_extract") or {}).get("line_ids") or []
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        res, comp, n_peers, notes = _compute_valuation(s, ipo, ids)
        val, cmp_ = to_plain(res) or {}, to_plain(comp)
        for sn in _valuation_snapshots(ctx.run_id, ipo.id, val, cmp_):
            s.add(sn)
    metrics = val.get("metrics") or {}
    calcs = _calcs_from_mapping("analytics.valuation", metrics, val.get("version"))
    missing = list(notes) + [str(r) for r in val.get("reasons") or []]
    ctx.progress(len(metrics), len(metrics) or None, "metrics")
    return ctx.envelope(inputs={"line_ids": ids, "ipo_id": ctx.state.ipo_id,
                                "shares_post_issue": val.get("shares_post_issue")},
                        calculations=calcs, confidence=0.85,
                        data_collected=[f"{sum(1 for m in metrics.values() if m.get('value') is not None)} of "
                                        f"{len(metrics)} metric(s) computed; {n_peers} peer(s)"],
                        missing=missing, output={"valuation": val, "peer_comparison": cmp_, "n_peers": n_peers})


def _valuation_snapshots(run_id: int, ipo_id: int, val: dict, comp: dict | None) -> list[ValuationSnapshot]:
    """Persist computed metrics (value not None) for the API's valuation view."""
    snaps = []
    comps = (comp or {}).get("comparisons") or {}
    for name, v in (val.get("metrics") or {}).items():
        if not isinstance(v, dict) or v.get("value") is None or len(name) > 20:
            continue
        base = name.rsplit("_", 1)[0] if name.endswith(("_high", "_low")) else name
        basis = "upper_band" if name.endswith("_high") else ("lower_band" if name.endswith("_low") else "upper_band")
        c = comps.get(base) if name.endswith("_high") else None
        snaps.append(ValuationSnapshot(ipo_id=ipo_id, run_id=run_id, basis=basis, metric=name, value=float(v["value"]),
                                       peer_median=(c or {}).get("peer_median"), premium_pct=(c or {}).get("premium_pct"),
                                       formula_version=str(val.get("version") or "val:v1")[:20],
                                       inputs={"formula": v.get("formula"), **(v.get("inputs") or {})},
                                       data_class="derived"))
    return snaps


# ---------------------------------------------------------------------- history, demand, prediction
def historical_analogs(ctx, k: int = 10):
    with ctx.session() as s:
        t = _load_ipo(ctx, s)
        cutoff = t.open_date or date.today()
        if not t.sector and not t.issue_size_cr:
            raise TaskSkipped("insufficient attributes for analogue search (sector and issue size unknown)")
        rows = s.execute(
            select(IPO, ListingOutcome).join(ListingOutcome, ListingOutcome.ipo_id == IPO.id)
            .where(IPO.id != t.id, IPO.board == t.board, IPO.issue_price.is_not(None),
                   IPO.listing_date.is_not(None), IPO.listing_date < cutoff)).all()
        best: dict[int, tuple[IPO, ListingOutcome]] = {}
        for ipo, lo in rows:   # prefer NSE listing price when both exchanges exist
            if lo.listing_price is None:
                continue
            if ipo.id not in best or lo.exchange == "NSE":
                best[ipo.id] = (ipo, lo)
        scored = []
        for i, (ipo, lo) in enumerate(best.values(), 1):
            sim = 0.0
            if t.sector and ipo.sector:
                sim += 1.0 if ipo.sector.strip().lower() == t.sector.strip().lower() else 0.0
            if t.issue_size_cr and ipo.issue_size_cr and t.issue_size_cr > 0 and ipo.issue_size_cr > 0:
                sim += math.exp(-abs(math.log(ipo.issue_size_cr / t.issue_size_cr)))
            years = (cutoff - ipo.listing_date).days / 365.25
            sim += 0.25 * math.exp(-years / 5.0)
            gain = lo.listing_price / ipo.issue_price - 1.0
            scored.append({"ipo_id": ipo.id, "company_name": ipo.company.legal_name, "year": ipo.listing_date.year,
                           "listing_gain": round(gain, 6), "similarity": round(sim, 4), "sector": ipo.sector,
                           "issue_size_cr": ipo.issue_size_cr, "exchange": lo.exchange,
                           "source_id": lo.source_id, "data_class": lo.data_class})
            if i % 200 == 0:
                ctx.progress(i, len(best), "candidates scored")
    if not scored:
        raise TaskSkipped("no earlier listed IPOs with listing outcomes in the database")
    ctx.progress(len(best), len(best), "candidates scored")
    scored.sort(key=lambda r: -r["similarity"])
    top = scored[:k]
    gains = sorted(r["listing_gain"] for r in top)
    n = len(gains)
    median = gains[n // 2] if n % 2 else (gains[n // 2 - 1] + gains[n // 2]) / 2
    summary = {"n": n, "median_listing_gain": round(median, 6),
               "share_listed_above_issue": round(sum(g > 0 for g in gains) / n, 4)}
    method = ("similarity = same sector (1) + exp(-|log size ratio|) + 0.25*exp(-years/5); only IPOs listed before "
              "the target's open date (point-in-time); listing gain = listing price / issue price - 1")
    return ctx.envelope(inputs={"cutoff": cutoff.isoformat(), "board": t.board, "sector": t.sector,
                                "issue_size_cr": t.issue_size_cr},
                        data_collected=[f"{len(scored)} candidate(s) scored; top {n} kept"],
                        calculations=[Calculation(name=f"analogs_{k}", formula_ref="agents.historical_analogs@v1",
                                                  inputs={"ipo_ids": [r["ipo_id"] for r in top]}, result=summary)],
                        confidence=0.6, missing=([] if t.sector else ["target sector unknown"])
                        + ([] if t.issue_size_cr else ["target issue size unknown"]),
                        output={"analogs": top, "summary": summary, "method": method,
                                "n_candidates": len(scored)})


def base_rates(ctx):
    svc_cls = require("ipo_intel.ml.service", "PredictionService")
    with ctx.session() as s:
        br = svc_cls().base_rates(s)
    out = to_plain(br) or {}
    ctx.progress(1, 1, "base-rate tables")
    return ctx.envelope(data_collected=["historical listing base rates"], confidence=0.9,
                        calculations=[Calculation(name="base_rates", formula_ref="ml.service.base_rates",
                                                  result={k: v for k, v in out.items()
                                                          if isinstance(v, (int, float, str))})],
                        output={"base_rates": out})


def subscription_demand(ctx):
    with ctx.session() as s:
        _load_ipo(ctx, s)
        snaps = s.execute(select(SubscriptionSnapshot).where(SubscriptionSnapshot.ipo_id == ctx.state.ipo_id)
                          .order_by(SubscriptionSnapshot.as_of, SubscriptionSnapshot.id)).scalars().all()
        rows = [{"category": x.category, "times_subscribed": x.times_subscribed, "applications": x.applications,
                 "as_of": to_plain(x.as_of), "issue_day": x.issue_day, "is_final": x.is_final,
                 "source_id": x.source_id, "data_class": x.data_class} for x in snaps]
    if not rows:
        raise TaskSkipped("no subscription data recorded for this IPO (post-subscription inputs unavailable)")
    latest: dict[str, dict] = {}
    for r in rows:   # later rows win; a final figure is never replaced by a non-final one
        cur = latest.get(r["category"])
        if cur is None or not cur["is_final"] or r["is_final"]:
            latest[r["category"]] = r
    ctx.progress(len(rows), len(rows), "snapshots")
    calcs = [Calculation(name=f"subscription_{c}", formula_ref="db.subscription_snapshot",
                         inputs={"as_of": r["as_of"], "is_final": r["is_final"], "source_id": r["source_id"]},
                         result=r["times_subscribed"], unit="times") for c, r in latest.items()]
    missing = [] if any(r["is_final"] for r in latest.values()) else ["no final subscription figures yet"]
    return ctx.envelope(data_collected=[f"{len(rows)} subscription snapshot(s)"], calculations=calcs,
                        confidence=0.9, missing=missing,
                        output={"latest": latest, "n_snapshots": len(rows), "final": not missing})


def prediction(ctx):
    svc_cls = require("ipo_intel.ml.service", "PredictionService")
    with ctx.session() as s:
        _load_ipo(ctx, s)
        res = svc_cls().predict(s, ctx.state.ipo_id) or {}
        out: dict[str, Any] = {}
        for stage in ("A", "B", "L"):
            p = res.get(stage)
            out[stage] = to_plain(p) if p is not None else None
            if p is not None:
                d = out[stage]
                s.add(Prediction(ipo_id=ctx.state.ipo_id, run_id=ctx.run_id, model_id=str(d.get("model_id")),
                                 stage=stage, cutoff=get(p, "cutoff"), payload=d,
                                 evidence_status=str(d.get("evidence_status") or "insufficient")))
    stages = [k for k, v in out.items() if v]
    if not stages:
        raise TaskSkipped("prediction service returned no stage for this IPO")
    ctx.progress(len(stages), 3, "stages")
    calcs = [Calculation(name=f"stage_{k}", formula_ref=f"ml:{v.get('model_id')}",
                         inputs={"cutoff": v.get("cutoff"), "evidence_status": v.get("evidence_status")},
                         result={"median_gain": v.get("median_gain"), "interval80": v.get("interval80"),
                                 "probabilities": v.get("probabilities")}) for k, v in out.items() if v]
    missing = [f"stage {k}: {', '.join(v.get('insufficient_reasons') or [])}" for k, v in out.items()
               if v and v.get("evidence_status") == "insufficient"]
    return ctx.envelope(data_collected=[f"prediction stages available: {', '.join(stages)}"], calculations=calcs,
                        confidence=0.7, missing=missing, output={"predictions": out, "stages": stages})


def gmp_view(ctx):
    pred = (ctx.dep_output("prediction") or {}).get("predictions") or {}
    calibrated = None
    for stage in ("L", "B", "A"):
        p = pred.get(stage) or {}
        if p.get("gmp"):
            calibrated = {"stage": stage, **p["gmp"]}
            break
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        obs = s.execute(select(GMPObservation).where(GMPObservation.ipo_id == ipo.id)
                        .order_by(GMPObservation.observed_on.desc().nulls_last(), GMPObservation.id.desc())
                        ).scalars().all()
        rows = [{"observed_on": to_plain(o.observed_on), "timing": o.timing, "gmp_low": o.gmp_low,
                 "gmp_high": o.gmp_high, "gmp_mid": o.gmp_mid, "tracker": o.tracker,
                 "issue_price_ref": o.issue_price_ref, "source_id": o.source_id, "data_class": "unverified"}
                for o in obs]
        ref_price = ipo.issue_price or ipo.price_band_high
    if not rows and not calibrated:
        raise TaskSkipped("no grey-market quotes recorded (GMP is only entered manually or from permissively "
                          "licensed trackers)")
    raw = None
    if rows:
        latest_day = rows[0]["observed_on"]
        same = [r for r in rows if r["observed_on"] == latest_day and r["gmp_mid"] is not None]
        mids = sorted(r["gmp_mid"] for r in same)
        mid = mids[len(mids) // 2] if mids else None
        ref = next((r["issue_price_ref"] for r in same if r["issue_price_ref"]), None) or ref_price
        raw = {"observed_on": latest_day, "n_quotes": len(same), "gmp_mid_median": mid,
               "implied_gain_raw": (mid / ref) if (mid is not None and ref) else None,
               "dispersion": ((mids[-1] - mids[0]) / ref) if (len(mids) > 1 and ref) else None,
               "stale_days": (date.today() - date.fromisoformat(latest_day)).days if latest_day else None,
               "reference_price": ref}
    ctx.progress(len(rows), len(rows) or None, "quotes")
    return ctx.envelope(data_collected=[f"{len(rows)} grey-market quote(s)"], confidence=0.3,
                        missing=[] if calibrated else ["no calibrated GMP view from the prediction service"],
                        output={"label": "Unofficial grey-market quote (not an exchange price)", "grade": "D",
                                "data_class": "unverified", "calibrated": calibrated, "raw_latest": raw,
                                "observations": rows[:50]})


def _best_prediction(ctx, *, need_point: bool) -> dict | None:
    preds = (ctx.dep_output("prediction") or {}).get("predictions") or {}
    for st in ("L", "B", "A"):
        p = preds.get(st)
        if p and (not need_point or p.get("point_forecast_shown")):
            return p
    return None


def allotment_ev(ctx):
    est_fn = require("ipo_intel.analytics.allotment", "estimate_retail_allotment")
    ev_fn = require("ipo_intel.analytics.allotment", "expected_listing_value")
    from ..contracts import PredictionOut
    demand = (ctx.dep_output("subscription_demand") or {}).get("latest") or {}
    retail = (demand.get("retail") or {}).get("times_subscribed")
    apps = (demand.get("retail") or {}).get("applications")
    pred = _best_prediction(ctx, need_point=True)
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        lot, price = ipo.lot_size, ipo.issue_price or ipo.price_band_high
    missing = [n for n, v in (("retail subscription", retail), ("stage B/L point forecast", pred),
                              ("lot size", lot), ("issue price", price)) if v is None]
    if missing:
        raise TaskSkipped("cannot compute allotment-adjusted value; missing: " + ", ".join(missing))
    est = to_plain(est_fn(float(retail), lots_applied=1, applications=apps)) or {}
    p = est.get("probability")
    ev = to_plain(ev_fn(PredictionOut.model_validate(pred), lot_size=int(lot), issue_price=float(price), p_allot=p))
    ctx.progress(2, 2, "computations")
    return ctx.envelope(inputs={"retail_times_subscribed": retail, "retail_applications": apps, "lot_size": lot,
                                "issue_price": price, "stage": pred.get("stage")},
                        data_collected=[f"allotment probability and expected value from stage {pred.get('stage')} "
                                        f"prediction, retail x{retail}"],
                        calculations=[Calculation(name="retail_allotment_probability",
                                                  formula_ref="analytics.allotment.estimate_retail_allotment",
                                                  inputs={"retail_times_subscribed": retail, "lots_applied": 1,
                                                          "applications": apps, "method": est.get("method")},
                                                  result=p),
                                      Calculation(name="expected_listing_value",
                                                  formula_ref="analytics.allotment.expected_listing_value",
                                                  inputs={"lot_size": lot, "issue_price": price, "p_allot": p,
                                                          "stage": pred.get("stage")}, result=ev)],
                        confidence=0.6, missing=[r for r in (est.get("reason"), (ev or {}).get("reason")) if r],
                        output={"allotment": est, "expected_value": ev, "stage": pred.get("stage")})


def axis_assessment(ctx):
    assess = require("ipo_intel.analytics.assessments", "assess_axes")
    from ..contracts import PredictionOut
    pred = _best_prediction(ctx, need_point=False)
    with ctx.session() as s:
        ipo = _load_ipo(ctx, s)
        ictx = _issue_context(s, ipo)
        val = None
        vd = ctx.dep("valuation")
        if vd and vd.status == "succeeded":
            ids = (ctx.dep_output("financial_extract") or {}).get("line_ids") or []
            val = _compute_valuation(s, ipo, ids)[0]
        flags = []
        fd = ctx.dep("red_flags")
        if fd and fd.status == "succeeded":
            flags = list(require("ipo_intel.analytics.red_flags", "evaluate")(ictx) or [])
        axes = list(assess(ictx, val, flags, PredictionOut.model_validate(pred) if pred else None) or [])
        rows = []
        for a in axes:
            d = to_plain(a) or {}
            rows.append(d)
            s.add(Assessment(ipo_id=ipo.id, run_id=ctx.run_id, axis=str(d.get("axis")), score=d.get("score"),
                             label=str(d.get("label"))[:40], rule_version=str(d.get("rule_version"))[:20],
                             rationale=d.get("rationale"), evidence=d.get("evidence") or []))
    ctx.progress(len(rows), len(rows) or None, "axes")
    inputs_used = {"valuation": val is not None, "red_flags": len(flags), "prediction_stage": (pred or {}).get("stage")}
    return ctx.envelope(inputs=inputs_used, data_collected=[f"{len(rows)} axis rating(s)"], confidence=0.8,
                        missing=[f"{r.get('axis')}: insufficient evidence" for r in rows if r.get("insufficient")],
                        output={"axes": rows})


# ---------------------------------------------------------------------- reviewer + report + discovery upsert
def verify(ctx):
    from .verify import run_verify
    return run_verify(ctx)


def assemble_report(ctx):
    from .synthesis import build_report
    return build_report(ctx)


def upsert_discovered(ctx):
    from .discovery import upsert_candidates
    return upsert_candidates(ctx)
