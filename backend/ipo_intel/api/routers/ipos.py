"""IPO list/detail, manual entry, predictions, valuation, risk, financials, analogs, document upload."""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...contracts import AxisAssessment, Evidence
from ...db import models as m
from .. import queries
from ..deps import build, get_db, lazy, lazy_first, num, to_jsonable
from ..schemas import (AnchorOut, CompanyOut, DocumentOut, FinancialLineOut, FinancialsOut, GMPIn, GMPObsOut, IPODetail,
                       IPOList, IPOPatch, ListingOut, PeerOut, RiskOut, SectionOut, SourceOut, SubscriptionIn,
                       SubscriptionOut, UploadOut, ValuationOut)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/ipos", tags=["ipos"])

DOC_TYPES = {"DRHP", "RHP", "prospectus", "addendum", "anchor", "basis_of_allotment", "annual_report", "presentation", "other"}
MAX_UPLOAD = 300 * 1024 * 1024


def _get_ipo(db: Session, ipo_id: int) -> m.IPO:
    ipo = db.get(m.IPO, ipo_id)
    if ipo is None:
        raise HTTPException(404, f"ipo {ipo_id} not found")
    return ipo


def doc_out(d: m.Document) -> DocumentOut:
    return DocumentOut(id=d.id, ipo_id=d.ipo_id, doc_type=d.doc_type, title=d.title, url=d.url, n_pages=d.n_pages,
                       sha256=d.sha256, retrieved_at=d.retrieved_at, status=d.status)


def _gain(open_: float | None, price: float | None) -> float | None:
    o, p = num(open_), num(price)
    return o / p - 1.0 if o is not None and p and p > 0 else None


def build_detail(db: Session, ipo_id: int) -> IPODetail:
    summ = queries.get_summary(db, ipo_id)
    if summ is None:
        raise HTTPException(404, f"ipo {ipo_id} not found")
    ipo = db.get(m.IPO, ipo_id)
    co = db.get(m.Company, ipo.company_id)
    subs = db.execute(select(m.SubscriptionSnapshot).where(m.SubscriptionSnapshot.ipo_id == ipo_id)
                      .order_by(m.SubscriptionSnapshot.as_of.asc().nulls_last(), m.SubscriptionSnapshot.id)).scalars().all()
    lst = db.execute(select(m.ListingOutcome).where(m.ListingOutcome.ipo_id == ipo_id)
                     .order_by(m.ListingOutcome.exchange)).scalars().all()
    gmps = db.execute(select(m.GMPObservation).where(m.GMPObservation.ipo_id == ipo_id)
                      .order_by(m.GMPObservation.observed_on.asc().nulls_first(), m.GMPObservation.id)).scalars().all()
    anchors = db.execute(select(m.AnchorAllocation).where(m.AnchorAllocation.ipo_id == ipo_id)
                         .order_by(m.AnchorAllocation.id)).scalars().all()
    docs = db.execute(select(m.Document).where(m.Document.ipo_id == ipo_id).order_by(m.Document.id)).scalars().all()
    peers = db.execute(select(m.PeerMapping).where(m.PeerMapping.ipo_id == ipo_id).order_by(m.PeerMapping.id)).scalars().all()
    run = db.execute(select(m.ResearchRun).where(m.ResearchRun.ipo_id == ipo_id)
                     .order_by(m.ResearchRun.created_at.desc(), m.ResearchRun.id.desc()).limit(1)).scalar()
    reps = db.execute(select(m.Report).where(m.Report.ipo_id == ipo_id).order_by(m.Report.id.desc())).scalars().all()

    def _ref(g: m.GMPObservation) -> float | None:
        return num(g.issue_price_ref) or num(ipo.issue_price) or num(ipo.price_band_high)

    gmp_out = []
    for g in gmps:
        mid = num(g.gmp_mid)
        if mid is None and g.gmp_low is not None:
            mid = (g.gmp_low + g.gmp_high) / 2 if g.gmp_high is not None else g.gmp_low
        ref = _ref(g)
        gmp_out.append(GMPObsOut(id=g.id, observed_on=g.observed_on, timing=g.timing, gmp_low=num(g.gmp_low),
                                 gmp_high=num(g.gmp_high), gmp_mid=num(g.gmp_mid),
                                 issue_price_ref=num(g.issue_price_ref),
                                 implied_gain=(mid / ref) if mid is not None and ref else None, tracker=g.tracker,
                                 source_id=g.source_id, data_class=g.data_class, notes=g.notes))
    listing_out = [ListingOut(exchange=r.exchange, listing_price=num(r.listing_price), open=num(r.open), high=num(r.high),
                              low=num(r.low), close=num(r.close), volume=r.volume,
                              listing_gain=_gain(r.open, ipo.issue_price), day1_return=_gain(r.close, ipo.issue_price),
                              source_id=r.source_id, data_class=r.data_class) for r in lst]
    # latest assessment per axis
    seen: dict[str, m.Assessment] = {}
    for a in db.execute(select(m.Assessment).where(m.Assessment.ipo_id == ipo_id)
                        .order_by(m.Assessment.created_at.desc(), m.Assessment.id.desc())).scalars():
        seen.setdefault(a.axis, a)
    assessments = [_assessment_out(a) for a in seen.values()]
    sids = {ipo.source_id} | {r.source_id for r in (*subs, *lst, *gmps, *anchors)} | {d.source_id for d in docs if d.source_id}
    srcs = db.execute(select(m.Source).where(m.Source.source_id.in_(sids))).scalars().all()
    return IPODetail(
        **summ.model_dump(),
        company=CompanyOut(id=co.id, legal_name=co.legal_name, cin=co.cin, isin=co.isin, website=co.website,
                           description=co.description),
        lot_size=ipo.lot_size, face_value=num(ipo.face_value), fresh_issue_cr=num(ipo.fresh_issue_cr),
        ofs_cr=num(ipo.ofs_cr), lead_managers=[str(x) for x in (ipo.lead_managers or [])], registrar=ipo.registrar,
        prospectus_url=ipo.prospectus_url,
        subscription=[SubscriptionOut(id=s.id, as_of=s.as_of, issue_day=s.issue_day, category=s.category,
                                      times_subscribed=num(s.times_subscribed), applications=s.applications,
                                      is_final=bool(s.is_final), source_id=s.source_id, data_class=s.data_class)
                      for s in subs],
        listing=listing_out, gmp_observations=gmp_out,
        anchors=[AnchorOut(id=a.id, investor=a.investor, investor_type=a.investor_type, shares=a.shares,
                           amount_cr=num(a.amount_cr), available_at=a.available_at, source_id=a.source_id)
                 for a in anchors],
        documents=[doc_out(d) for d in docs], peers=[_peer_out(p) for p in peers], assessments=assessments,
        latest_run=queries.run_summaries(db, [run])[0] if run else None, reports=queries.report_summaries(db, list(reps)),
        sources=[SourceOut(source_id=s.source_id, name=s.name, publisher=s.publisher, url=s.url, data_class=s.data_class,
                           reliability=s.reliability, license=s.license, retrieved_at=s.retrieved_at,
                           published_at=s.published_at, notes=s.notes) for s in srcs])


def _assessment_out(a: m.Assessment) -> AxisAssessment:
    ev = []
    for e in a.evidence or []:
        try:
            ev.append(Evidence.model_validate(e))
        except Exception:
            continue
    return AxisAssessment(axis=a.axis, label=a.label, score=num(a.score), rule_version=a.rule_version,
                          rationale=a.rationale or "", evidence=ev, insufficient=a.score is None)


def _peer_out(p: m.PeerMapping) -> PeerOut:
    return PeerOut(peer_name=p.peer_name, peer_symbol=p.peer_symbol, origin=p.origin, metrics=p.metrics or {},
                   page=p.page, rationale=p.rationale, source_id=p.source_id, data_class=p.data_class)


# ------------------------------------------------------------------ list / detail
@router.get("", response_model=IPOList)
def list_ipos(q: str | None = None, status: str | None = None, year: int | None = None, sector: str | None = None,
              board: str | None = None,
              sort: Literal["listing_date", "listing_gain", "issue_size"] = "listing_date",
              order: Literal["asc", "desc"] = "desc", page: int = Query(1, ge=1),
              page_size: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)) -> IPOList:
    items, total = queries.list_ipos(db, q=q, status=status, year=year, sector=sector, board=board, sort=sort,
                                     order=order, page=page, page_size=page_size)
    return IPOList(items=items, total=total)


@router.get("/{ipo_id}", response_model=IPODetail)
def get_ipo(ipo_id: int, db: Session = Depends(get_db)) -> IPODetail:
    return build_detail(db, ipo_id)


# ------------------------------------------------------------------ manual entry
@router.post("", response_model=IPODetail, status_code=201)
def create_ipo(payload: dict[str, Any], db: Session = Depends(get_db)) -> IPODetail:
    fn = lazy("ipo_intel.ingest.manual", "create_upcoming")
    try:
        ipo = fn(db, payload)
        db.commit()
    except (ValueError, KeyError, TypeError) as e:
        db.rollback()
        raise HTTPException(422, f"invalid IPO payload: {e}") from e
    return build_detail(db, ipo.id)


@router.patch("/{ipo_id}", response_model=IPODetail)
def patch_ipo(ipo_id: int, patch: IPOPatch, db: Session = Depends(get_db)) -> IPODetail:
    ipo = _get_ipo(db, ipo_id)
    if ipo.source_id != "manual_entry":
        raise HTTPException(409, "only manually entered IPOs (source 'manual_entry') can be edited via the API; "
                                 "loaded datasets are immutable")
    changes = patch.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(ipo, k, v)
    if {"fresh_issue_cr", "ofs_cr", "issue_size_cr"} & set(patch.model_dump(exclude_unset=True)):
        from ipo_intel.ingest.manual import derive_ofs_fraction
        ipo.ofs_fraction = derive_ofs_fraction(ipo.fresh_issue_cr, ipo.ofs_cr, ipo.issue_size_cr)
    db.commit()
    return build_detail(db, ipo_id)


@router.post("/{ipo_id}/subscription", response_model=IPODetail, status_code=201)
def add_subscription(ipo_id: int, body: SubscriptionIn, db: Session = Depends(get_db)) -> IPODetail:
    _get_ipo(db, ipo_id)
    fn = lazy("ipo_intel.ingest.manual", "add_subscription")
    try:
        fn(db, ipo_id, body.model_dump())
        db.commit()
    except (ValueError, KeyError, TypeError) as e:
        db.rollback()
        raise HTTPException(422, f"invalid subscription payload: {e}") from e
    return build_detail(db, ipo_id)


@router.post("/{ipo_id}/gmp", response_model=IPODetail, status_code=201)
def add_gmp(ipo_id: int, body: GMPIn, db: Session = Depends(get_db)) -> IPODetail:
    _get_ipo(db, ipo_id)
    fn = lazy("ipo_intel.ingest.manual", "add_gmp")
    try:
        fn(db, ipo_id, body.model_dump())
        db.commit()
    except (ValueError, KeyError, TypeError) as e:
        db.rollback()
        raise HTTPException(422, f"invalid GMP payload: {e}") from e
    return build_detail(db, ipo_id)


@router.post("/{ipo_id}/documents", response_model=UploadOut, status_code=201)
def upload_document(ipo_id: int, file: UploadFile = File(...), doc_type: str = Form(...),
                    db: Session = Depends(get_db)) -> UploadOut:
    _get_ipo(db, ipo_id)
    if doc_type not in DOC_TYPES:
        raise HTTPException(422, f"doc_type must be one of {sorted(DOC_TYPES)}")
    ingest_pdf = lazy("ipo_intel.documents.service", "ingest_pdf")
    with tempfile.TemporaryDirectory(prefix="ipo_upload_") as tmp:
        path = Path(tmp) / "upload.pdf"
        size = 0
        with path.open("wb") as fh:
            while chunk := file.file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, f"file larger than {MAX_UPLOAD // 2**20} MB")
                fh.write(chunk)
        with path.open("rb") as fh:
            if fh.read(5) != b"%PDF-":
                raise HTTPException(400, "file is not a PDF (missing %PDF- header)")
        title = (file.filename or "").rsplit("/", 1)[-1] or None
        doc = ingest_pdf(db, ipo_id=ipo_id, path=path, doc_type=doc_type, title=title, source_id="manual_entry"
                         if db.get(m.Source, "manual_entry") else None)
        db.commit()
    if str(doc.status).startswith("failed"):
        raise HTTPException(422, f"document ingestion failed: {doc.status}")
    # Deterministic extraction right away, so the DRHP/RHP tab is populated without a research run.
    n_facts = n_matched = n_lines = None
    err = None
    try:
        svc = __import__("ipo_intel.documents.service", fromlist=["extract_offer_terms"])
        facts = svc.extract_offer_terms(db, doc.id)
        lines = svc.extract_financial_tables(db, doc.id)
        db.commit()
        n_facts, n_lines = len(facts), len(lines)
        n_matched = sum(1 for f in facts if f.verification == "quote_matched")
    except Exception as e:  # the document stays stored; the failure is reported, never hidden
        db.rollback()
        log.warning("extraction failed for document %s: %s", doc.id, e)
        err = f"{type(e).__name__}: {e}"
    secs = db.execute(select(m.DocumentSection).where(m.DocumentSection.document_id == doc.id)
                      .order_by(m.DocumentSection.page_start, m.DocumentSection.id)).scalars().all()
    return UploadOut(document_id=doc.id, n_pages=doc.n_pages,
                     sections=[SectionOut(key=s.key, title=s.title, page_start=s.page_start, page_end=s.page_end)
                               for s in secs], facts_extracted=n_facts, facts_quote_matched=n_matched,
                     financial_lines_extracted=n_lines, extraction_error=err)


# ------------------------------------------------------------------ analytics-backed
def _predict(db: Session, ipo_id: int) -> dict[str, Any]:
    svc = lazy("ipo_intel.ml.service", "PredictionService")
    try:
        return svc().predict(db, ipo_id)
    except (ImportError, AttributeError, NotImplementedError) as e:
        raise HTTPException(503, f"ipo_intel.ml.service not available: {type(e).__name__}: {e}") from e


@router.get("/{ipo_id}/predictions")
def predictions(ipo_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    _get_ipo(db, ipo_id)
    out = _predict(db, ipo_id)
    return {k: to_jsonable(out.get(k)) for k in ("A", "B", "L")}


@router.get("/{ipo_id}/analogs")
def analogs(ipo_id: int, db: Session = Depends(get_db)) -> list[Any]:
    """Analogs as selected by the prediction service (most advanced stage that has any)."""
    _get_ipo(db, ipo_id)
    out = _predict(db, ipo_id)
    for k in ("L", "B", "A"):
        p = out.get(k)
        a = to_jsonable(p).get("analogs") if p is not None else None
        if a:
            return a
    return []


def _lines(db: Session, ipo_id: int) -> list[m.FinancialLine]:
    return list(db.execute(select(m.FinancialLine).where(m.FinancialLine.ipo_id == ipo_id)
                           .order_by(m.FinancialLine.period_index.asc().nulls_last(), m.FinancialLine.id)).scalars())


def _peer_rows(db: Session, ipo_id: int) -> list[Any]:
    """PeerMapping rows as analytics PeerRow when that class exists, else as plain PeerOut."""
    peers = db.execute(select(m.PeerMapping).where(m.PeerMapping.ipo_id == ipo_id).order_by(m.PeerMapping.id)).scalars().all()
    try:
        from ipo_intel.analytics.context import peers_from_mappings
        return peers_from_mappings(peers)
    except ImportError:
        pass
    try:
        cls = lazy_first([("ipo_intel.analytics.valuation", "PeerRow"), ("ipo_intel.analytics", "PeerRow")])
    except HTTPException:
        return [_peer_out(p) for p in peers]
    flat = lambda p: {**(p.metrics or {}), "name": p.peer_name, "peer_name": p.peer_name, "symbol": p.peer_symbol,
                      "peer_symbol": p.peer_symbol, "origin": p.origin, "metrics": p.metrics or {}, "page": p.page}
    return [build(cls, **flat(p)) for p in peers]


@router.get("/{ipo_id}/valuation", response_model=ValuationOut)
def valuation(ipo_id: int, db: Session = Depends(get_db)) -> ValuationOut:
    ipo = _get_ipo(db, ipo_id)
    at_band = lazy_first([("ipo_intel.analytics.valuation", "valuation_at_band"), ("ipo_intel.analytics", "valuation_at_band")])
    peer_cmp = lazy_first([("ipo_intel.analytics.valuation", "peer_comparison"), ("ipo_intel.analytics", "peer_comparison")])
    lines = _lines(db, ipo_id)
    missing: list[str] = []
    if not lines:
        missing.append("no financial lines loaded for this IPO")
    if not ipo.post_issue_shares:
        missing.append("post-issue share count")
    if not (ipo.price_band_high or ipo.issue_price):
        missing.append("price band / issue price")
    result = at_band(ipo, lines, shares_post_issue=float(ipo.post_issue_shares) if ipo.post_issue_shares else None)
    peers = _peer_rows(db, ipo_id)
    comparison = None
    if peers:
        comparison = to_jsonable(peer_cmp(result, peers))
    else:
        missing.append("no peer mapping (peer comparison skipped)")
    a = db.execute(select(m.Assessment).where(m.Assessment.ipo_id == ipo_id, m.Assessment.axis == "valuation")
                   .order_by(m.Assessment.created_at.desc(), m.Assessment.id.desc()).limit(1)).scalar()
    return ValuationOut(metrics=to_jsonable(result), peers=to_jsonable(peers), comparison=comparison,
                        assessment=_assessment_out(a) if a else None, missing=missing)


def _issue_context(db: Session, ipo: m.IPO) -> Any:
    try:
        from ipo_intel.analytics.context import load_issue_context
        return load_issue_context(db, ipo.id)
    except ImportError:
        pass
    ic = lazy_first([("ipo_intel.analytics.red_flags", "IssueContext"), ("ipo_intel.analytics", "IssueContext"),
                     ("ipo_intel.analytics.context", "IssueContext")])
    if hasattr(ic, "from_db"):
        return ic.from_db(db, ipo.id)
    lines = _lines(db, ipo.id)
    docs = db.execute(select(m.Document).where(m.Document.ipo_id == ipo.id)).scalars().all()
    facts = db.execute(select(m.ExtractedFact).where(m.ExtractedFact.ipo_id == ipo.id,
                                                    m.ExtractedFact.superseded_by.is_(None))).scalars().all()
    return build(ic, ipo=ipo, ipo_id=ipo.id, lines=lines, financial_lines=lines, documents=docs, facts=facts,
                 peers=_peer_rows(db, ipo.id), session=db)


def _flag_report(db: Session, ipo: m.IPO) -> tuple[list[Any], list[Any]]:
    """(triggered flags, rules not evaluable for missing inputs)."""
    try:
        from ipo_intel.analytics.red_flags import evaluate_report
        rep = evaluate_report(_issue_context(db, ipo))
        return to_jsonable(rep.flags), to_jsonable(rep.not_evaluated)
    except ImportError:
        evaluate = lazy_first([("ipo_intel.analytics.red_flags", "evaluate"), ("ipo_intel.analytics", "evaluate")])
        return to_jsonable(evaluate(_issue_context(db, ipo))), []


def _flags(db: Session, ipo: m.IPO) -> list[Any]:
    return _flag_report(db, ipo)[0]


@router.get("/{ipo_id}/risk", response_model=RiskOut)
def risk(ipo_id: int, db: Session = Depends(get_db)) -> RiskOut:
    ipo = _get_ipo(db, ipo_id)
    flags, not_evaluated = _flag_report(db, ipo)
    row = db.execute(select(m.AgentTask, m.ResearchRun.id).join(m.ResearchRun, m.ResearchRun.id == m.AgentTask.run_id)
                     .where(m.ResearchRun.ipo_id == ipo_id, m.AgentTask.role == "risk_analyst",
                            m.AgentTask.envelope.isnot(None))
                     .order_by(m.AgentTask.id.desc()).limit(1)).first()
    findings: list[Any] = []
    run_id = None
    if row:
        run_id = row[1]
        findings = (row[0].envelope or {}).get("findings", [])
    return RiskOut(flags=flags, findings=findings, run_id=run_id, not_evaluated=not_evaluated)


@router.get("/{ipo_id}/financials", response_model=FinancialsOut)
def financials(ipo_id: int, db: Session = Depends(get_db)) -> FinancialsOut:
    ipo = _get_ipo(db, ipo_id)
    compute = lazy_first([("ipo_intel.analytics.ratios", "compute_ratios"), ("ipo_intel.analytics", "compute_ratios")])
    lines = _lines(db, ipo_id)
    ratios_raw = compute(lines) if lines else {}
    ratios = {}
    for k, v in ratios_raw.items():
        d = to_jsonable(v)
        ratios[k] = {"value": d.get("value"), "formula_ref": d.get("formula"), "period": d.get("period"),
                     "inputs": d.get("inputs"), "missing": d.get("missing", [])}
    anomalies: list[Any] = []
    reason = None
    try:
        anomalies = _flags(db, ipo) if lines else []
    except HTTPException as e:
        reason = str(e.detail)
    except Exception as e:  # engine present but context could not be built
        log.warning("red-flag evaluation failed: %s", e)
        reason = f"red-flag evaluation failed: {type(e).__name__}: {e}"
    return FinancialsOut(lines=[FinancialLineOut(
        id=r.id, period_label=r.period_label, period_end=r.period_end, period_months=r.period_months,
        period_index=r.period_index, consolidated=r.consolidated, statement=r.statement, line_item=r.line_item,
        value=num(r.value), unit=r.unit, page=r.page, quote=r.quote, data_class=r.data_class,
        extraction_method=r.extraction_method, verification=r.verification, document_id=r.document_id,
        source_id=r.source_id) for r in lines], ratios=ratios, anomalies=anomalies, anomalies_unavailable_reason=reason)
