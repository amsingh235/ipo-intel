"""Dashboard: everything computed from DB rows; gaps reported in data_warnings."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...contracts import DISCLAIMER
from ...db import models as m
from .. import queries
from ..deps import get_db, llm_configured, num
from ..schemas import DashboardOut

router = APIRouter(prefix="/api", tags=["dashboard"])


def _model_summary(db: Session) -> list[dict[str, Any]]:
    out = []
    for mv in db.execute(select(m.ModelVersion).order_by(m.ModelVersion.stage, m.ModelVersion.trained_at.desc())).scalars():
        met = mv.metrics or {}
        gate = met.get("gate") if isinstance(met.get("gate"), dict) else {}
        passed = gate.get("passed", met.get("gate_passed"))
        out.append(dict(model_id=mv.model_id, stage=mv.stage, role=mv.role,
                        headline_metric=met.get("headline_metric"), value=num(met.get("value")),
                        baseline_value=num(met.get("baseline_value")),
                        gate_passed=passed if isinstance(passed, bool) else None))
    return out


def _warnings(db: Session, counts: dict[str, int], upcoming: int) -> list[str]:
    w: list[str] = []
    if counts["with_listing_outcome"] == 0:
        w.append("No listing outcomes are loaded; base rates and history statistics are empty.")
    else:
        latest = db.execute(select(func.max(m.IPO.listing_date)).join(m.ListingOutcome, m.ListingOutcome.ipo_id == m.IPO.id)
                            ).scalar()
        if latest is None:
            w.append("Listing outcomes exist but none has a listing date.")
        elif latest < date.today() - timedelta(days=60):
            w.append(f"No listing outcomes after {latest.isoformat()} (latest loaded listing date); "
                     "history may not reflect the current market regime.")
    from collections import Counter
    from ..queries import flags_to_list
    info = ("source_row_id", "ofs_fraction_basis", "daywise_last_day")   # provenance notes, not defects
    cnt: Counter = Counter()
    for (q,) in db.execute(select(m.IPO.quality_flags)):
        for f in flags_to_list(q):
            key = f.split(":")[0]
            if key not in info:
                cnt[key] += 1
    if cnt:
        top = ", ".join(f"{k} ({v})" for k, v in cnt.most_common(6))
        w.append(f"Data-quality flags across loaded IPOs: {top}. See quality_flags on each IPO.")
    if upcoming == 0:
        w.append("No upcoming or open IPOs in the database; add one manually or run discovery (needs an LLM key).")
    if not db.execute(select(func.count()).select_from(m.ModelVersion)).scalar():
        w.append("No trained model versions registered; predictions are unavailable until models are trained.")
    if not llm_configured():
        w.append("LLM is not configured (no ANTHROPIC_API_KEY or profile); research runs execute code-only tasks and "
                 "LLM tasks are blocked.")
    return w


@router.get("/dashboard", response_model=DashboardOut)
def dashboard(db: Session = Depends(get_db)) -> DashboardOut:
    def cnt(stmt) -> int:
        return int(db.execute(stmt).scalar() or 0)

    upcoming = cnt(select(func.count()).select_from(m.IPO).where(m.IPO.status.in_(queries.PIPELINE_STATUSES)))
    counts = dict(
        historical_ipos=cnt(select(func.count()).select_from(m.IPO).where(m.IPO.status.in_(("listed", "withdrawn", "lapsed")))),
        with_listing_outcome=cnt(select(func.count(func.distinct(m.ListingOutcome.ipo_id))).where(m.ListingOutcome.open.isnot(None))),
        upcoming=upcoming,
        documents=cnt(select(func.count()).select_from(m.Document)),
        research_runs=cnt(select(func.count()).select_from(m.ResearchRun)),
        reports=cnt(select(func.count()).select_from(m.Report)))
    s = queries.summary_select().where(m.IPO.status.in_(queries.PIPELINE_STATUSES)) \
        .order_by(m.IPO.open_date.asc().nulls_last(), m.IPO.id).limit(50)
    pipeline = [queries.row_to_summary(r) for r in db.execute(s)]
    runs = list(db.execute(select(m.ResearchRun).order_by(m.ResearchRun.created_at.desc(), m.ResearchRun.id.desc()).limit(5)).scalars())
    reps = list(db.execute(select(m.Report).order_by(m.Report.created_at.desc(), m.Report.id.desc()).limit(5)).scalars())
    by_year = [dict(year=int(r["group"]), n=r["n"], share_open_above_issue=r["share_open_above_issue"],
                    median_gain=r["median_gain"]) for r in queries.history_stats(db, "year")]
    by_sector = [dict(sector=str(r["group"]), n=r["n"], median_gain=r["median_gain"],
                      share_open_above_issue=r["share_open_above_issue"]) for r in queries.history_stats(db, "sector")]
    return DashboardOut(counts=counts, base_rates=queries.base_rates(db), model_summary=_model_summary(db),
                        pipeline=pipeline, recent_runs=queries.run_summaries(db, runs),
                        recent_reports=queries.report_summaries(db, reps), by_year=by_year, by_sector=by_sector,
                        data_warnings=_warnings(db, counts, upcoming), disclaimer=DISCLAIMER)
