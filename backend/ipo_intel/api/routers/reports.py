"""Reports."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...contracts import DISCLAIMER
from ...db.models import Report
from .. import queries
from ..deps import get_db
from ..schemas import ReportDetail, ReportSection, ReportSummary

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("", response_model=list[ReportSummary])
def list_reports(ipo_id: int | None = None, db: Session = Depends(get_db)) -> list[ReportSummary]:
    stmt = select(Report).order_by(Report.created_at.desc(), Report.id.desc()).limit(200)
    if ipo_id is not None:
        stmt = stmt.where(Report.ipo_id == ipo_id)
    return queries.report_summaries(db, list(db.execute(stmt).scalars()))


@router.get("/{report_id}", response_model=ReportDetail)
def get_report(report_id: int, db: Session = Depends(get_db)) -> ReportDetail:
    r = db.get(Report, report_id)
    if r is None:
        raise HTTPException(404, f"report {report_id} not found")
    base = queries.report_summaries(db, [r])[0]
    secs = [ReportSection(**{k: s.get(k) for k in ("key", "title", "markdown", "status")})
            for s in (r.sections or []) if isinstance(s, dict)]
    return ReportDetail(**base.model_dump(), sections=secs, markdown=r.markdown, html=r.html, disclaimer=DISCLAIMER)
