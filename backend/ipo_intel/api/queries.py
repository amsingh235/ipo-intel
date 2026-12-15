"""SQL helpers: IPO summary rows with computed listing gain / subscription / GMP, and grouped stats."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import Select, and_, case, cast, func, literal, or_, select, Float, Integer
from sqlalchemy.orm import Session, aliased

from ..db.models import (IPO, Company, GMPObservation, ListingOutcome, ResearchRun, AgentTask, Report,
                         SubscriptionSnapshot, Source)
from .deps import num
from .schemas import IPOSummary, ReportSummary, RunSummary

PIPELINE_STATUSES = ("drhp_filed", "rhp_filed", "upcoming", "open", "closed")
_NSE, _BSE = aliased(ListingOutcome), aliased(ListingOutcome)


def _exprs() -> dict[str, Any]:
    """Column expressions shared by list, detail and stats queries."""
    open_ = case((_NSE.open.isnot(None), _NSE.open), else_=_BSE.open)
    close_ = case((_NSE.open.isnot(None), _NSE.close), else_=_BSE.close)
    price = case((IPO.issue_price > 0, IPO.issue_price), else_=None)
    gain = case((and_(open_.isnot(None), price.isnot(None)), open_ / price - 1.0), else_=None)
    day1 = case((and_(close_.isnot(None), price.isnot(None)), close_ / price - 1.0), else_=None)
    s = SubscriptionSnapshot
    sub = (select(s.times_subscribed).where(s.ipo_id == IPO.id, s.category == "total")
           .order_by(s.is_final.desc(), s.as_of.desc().nulls_last(), s.id.desc()).limit(1).scalar_subquery())
    g = GMPObservation
    gmid = func.coalesce(g.gmp_mid, (g.gmp_low + g.gmp_high) / 2.0, g.gmp_low)
    ref = func.nullif(func.coalesce(g.issue_price_ref, IPO.issue_price, IPO.price_band_high), 0.0)
    gmp = (select(gmid / ref).where(g.ipo_id == IPO.id)
           .order_by(g.observed_on.desc().nulls_last(), g.id.desc()).limit(1).scalar_subquery())
    return dict(gain=gain, day1=day1, sub=sub, gmp=gmp,
                sector=func.coalesce(IPO.sector, Company.sector), industry=func.coalesce(IPO.industry, Company.industry))


def summary_select() -> Select:
    e = _exprs()
    return (select(IPO.id, Company.legal_name.label("company_name"), Company.nse_symbol, IPO.board, IPO.status,
                   e["sector"].label("sector"), e["industry"].label("industry"), IPO.open_date, IPO.close_date,
                   IPO.listing_date, IPO.issue_price, IPO.price_band_low, IPO.price_band_high, IPO.issue_size_cr,
                   IPO.ofs_fraction, e["sub"].label("subscription_total"), e["gain"].label("listing_gain"),
                   e["day1"].label("day1_return"), e["gmp"].label("gmp_implied_gain"), IPO.quality_flags,
                   IPO.data_class, IPO.source_id)
            .select_from(IPO).join(Company, Company.id == IPO.company_id)
            .outerjoin(_NSE, and_(_NSE.ipo_id == IPO.id, _NSE.exchange == "NSE"))
            .outerjoin(_BSE, and_(_BSE.ipo_id == IPO.id, _BSE.exchange != "NSE")))


def flags_to_list(qf: Any) -> list[str]:
    if not qf:
        return []
    if isinstance(qf, list):
        return [str(x) for x in qf]
    out = []
    for k, v in qf.items():
        if v is True:
            out.append(str(k))
        elif v not in (False, None, "", 0):
            out.append(f"{k}: {v}")
    return sorted(out)


def row_to_summary(r: Any) -> IPOSummary:
    d = dict(r._mapping)
    d["quality_flags"] = flags_to_list(d.get("quality_flags"))
    for k in ("issue_price", "price_band_low", "price_band_high", "issue_size_cr", "ofs_fraction",
              "subscription_total", "listing_gain", "day1_return", "gmp_implied_gain"):
        d[k] = num(d.get(k))
    return IPOSummary(**d)


def list_ipos(session: Session, *, q: str | None, status: str | None, year: int | None, sector: str | None,
              board: str | None, sort: str, order: str, page: int, page_size: int) -> tuple[list[IPOSummary], int]:
    stmt = summary_select()
    e = _exprs()
    conds = []
    if q:
        like = f"%{q.strip()}%"
        conds.append(or_(Company.legal_name.ilike(like), Company.short_name.ilike(like), Company.nse_symbol.ilike(like)))
    if status:
        conds.append(IPO.status == status)
    if board:
        conds.append(IPO.board == board)
    if sector:
        conds.append(func.lower(e["sector"]) == sector.lower())
    if year:
        conds.append(func.extract("year", func.coalesce(IPO.listing_date, IPO.close_date, IPO.open_date)) == year)
    for c in conds:
        stmt = stmt.where(c)
    total = session.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar_one()
    key = {"listing_date": IPO.listing_date, "listing_gain": e["gain"], "issue_size": IPO.issue_size_cr}[sort]
    ordered = key.desc().nulls_last() if order == "desc" else key.asc().nulls_last()
    stmt = stmt.order_by(ordered, IPO.id.desc()).limit(page_size).offset((page - 1) * page_size)
    return [row_to_summary(r) for r in session.execute(stmt)], int(total)


def get_summary(session: Session, ipo_id: int) -> IPOSummary | None:
    r = session.execute(summary_select().where(IPO.id == ipo_id)).first()
    return row_to_summary(r) if r else None


# ------------------------------------------------------------------ stats
def _stat_base():
    """Subquery: one row per IPO that has a computable listing gain."""
    e = _exprs()
    year = func.extract("year", func.coalesce(IPO.listing_date, IPO.close_date, IPO.open_date))
    stmt = (select(IPO.id.label("id"), e["gain"].label("gain"), e["day1"].label("day1"), e["sub"].label("sub"),
                   IPO.listing_date.label("listing_date"), cast(year, Integer).label("year"),
                   e["sector"].label("sector"), IPO.issue_size_cr.label("size"), IPO.ofs_fraction.label("ofs"))
            .select_from(IPO).join(Company, Company.id == IPO.company_id)
            .outerjoin(_NSE, and_(_NSE.ipo_id == IPO.id, _NSE.exchange == "NSE"))
            .outerjoin(_BSE, and_(_BSE.ipo_id == IPO.id, _BSE.exchange != "NSE"))
            .where(func.lower(IPO.board) == "mainboard"))   # SME behaves differently; never pooled with mainboard
    return stmt.subquery("b")


def _agg(b):
    pos = func.avg(case((b.c.gain > 0, 1.0), else_=0.0))
    neg_close = func.avg(case((b.c.day1 < 0, 1.0), else_=0.0)).filter(b.c.day1.isnot(None))
    med = func.percentile_cont(0.5).within_group(b.c.gain)
    return func.count().label("n"), pos.label("share"), med.label("median"), func.avg(b.c.gain).label("mean"), \
        neg_close.label("close_below")


def base_rates(session: Session) -> dict[str, Any]:
    b = _stat_base()
    r = session.execute(select(*_agg(b), func.min(b.c.listing_date), func.max(b.c.listing_date))
                        .where(b.c.gain.isnot(None))).one()
    n = int(r[0])
    if n == 0:
        return dict(n=0, share_open_above_issue=None, median_listing_gain=None, mean_listing_gain=None,
                    share_close_below_issue=None, period=None)
    period = f"{r[5]} to {r[6]}" if r[5] and r[6] else None
    return dict(n=n, share_open_above_issue=num(r[1]), median_listing_gain=num(r[2]), mean_listing_gain=num(r[3]),
                share_close_below_issue=num(r[4]), period=period)


def _bucket(col, edges: list[tuple[float, str]], last: str, *, null_label: str = "unknown"):
    whens = [(col < hi, lab) for hi, lab in edges]
    return case((col.is_(None), null_label), *whens, else_=last)


BUCKETS: dict[str, tuple[Any, list[str]]] = {}


def _bucket_defs(b):
    return {
        "size_bucket": (_bucket(b.c.size, [(500, "<500cr"), (1000, "500-1000cr"), (5000, "1000-5000cr")], ">=5000cr"),
                        ["<500cr", "500-1000cr", "1000-5000cr", ">=5000cr", "unknown"]),
        "ofs_bucket": (case((b.c.ofs.is_(None), "unknown"), (b.c.ofs <= 0, "0% (pure fresh)"), (b.c.ofs < 0.5, "0-50%"),
                            (b.c.ofs < 1.0, "50-100%"), else_="100% (pure OFS)"),
                       ["0% (pure fresh)", "0-50%", "50-100%", "100% (pure OFS)", "unknown"]),
        "subscription_bucket": (_bucket(b.c.sub, [(2, "<2x"), (10, "2-10x"), (50, "10-50x"), (100, "50-100x")], ">=100x"),
                                ["<2x", "2-10x", "10-50x", "50-100x", ">=100x", "unknown"]),
    }


def history_stats(session: Session, group_by: str) -> list[dict[str, Any]]:
    b = _stat_base()
    if group_by == "year":
        g, order = b.c.year, None
    elif group_by == "sector":
        g, order = func.coalesce(b.c.sector, "unknown"), None
    else:
        g, order = _bucket_defs(b)[group_by][0], _bucket_defs(b)[group_by][1]
    n, share, med, mean, close_below = _agg(b)
    rows = session.execute(select(g.label("grp"), n, share, med, mean, close_below)
                           .where(b.c.gain.isnot(None)).group_by(g)).all()
    out = [dict(group=r[0], n=int(r[1]), share_open_above_issue=num(r[2]), median_gain=num(r[3]), mean_gain=num(r[4]),
                share_close_below_issue=num(r[5])) for r in rows if r[0] is not None]
    if order:
        out.sort(key=lambda d: order.index(d["group"]) if d["group"] in order else 99)
    elif group_by == "year":
        out.sort(key=lambda d: d["group"])
    else:
        out.sort(key=lambda d: (-d["n"], str(d["group"])))
    return out


# ------------------------------------------------------------------ runs / reports
TERMINAL_TASK = ("succeeded", "failed", "skipped", "blocked", "cancelled")


def run_summaries(session: Session, runs: list[ResearchRun]) -> list[RunSummary]:
    if not runs:
        return []
    ids = [r.id for r in runs]
    counts: dict[int, dict[str, float]] = {i: dict(total=0, done=0, failed=0) for i in ids}
    for rid, status, n in session.execute(select(AgentTask.run_id, AgentTask.status, func.count())
                                          .where(AgentTask.run_id.in_(ids)).group_by(AgentTask.run_id, AgentTask.status)):
        counts[rid]["total"] += n
        if status in ("succeeded", "skipped"):
            counts[rid]["done"] += n
        if status in ("failed", "blocked", "stalled"):
            counts[rid]["failed"] += n
    names = dict(session.execute(select(IPO.id, Company.legal_name).join(Company, Company.id == IPO.company_id)
                                 .where(IPO.id.in_([r.ipo_id for r in runs if r.ipo_id]))).all()) if any(r.ipo_id for r in runs) else {}
    reports = dict(session.execute(select(Report.run_id, func.max(Report.id)).where(Report.run_id.in_(ids))
                                   .group_by(Report.run_id)).all())
    out = []
    for r in runs:
        c = counts[r.id]
        out.append(RunSummary(id=r.id, query=r.query, ipo_id=r.ipo_id, company_name=names.get(r.ipo_id), mode=r.mode,
                              status=r.status, created_at=r.created_at, started_at=r.started_at,
                              finished_at=r.finished_at, cost_usd=num(r.cost_usd), input_tokens=r.input_tokens,
                              output_tokens=r.output_tokens, tasks_total=int(c["total"]), tasks_done=int(c["done"]),
                              tasks_failed=int(c["failed"]), report_id=reports.get(r.id)))
    return out


def report_summaries(session: Session, reports: list[Report]) -> list[ReportSummary]:
    ids = [r.ipo_id for r in reports if r.ipo_id]
    names = dict(session.execute(select(IPO.id, Company.legal_name).join(Company, Company.id == IPO.company_id)
                                 .where(IPO.id.in_(ids))).all()) if ids else {}
    return [ReportSummary(id=r.id, run_id=r.run_id, ipo_id=r.ipo_id, company_name=names.get(r.ipo_id), title=r.title,
                          created_at=r.created_at, version=r.version) for r in reports]


def month_to_date_cost(session: Session) -> float:
    from ..db.models import LLMCall
    now = datetime.now(timezone.utc)
    start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    v = session.execute(select(func.sum(LLMCall.cost_usd)).where(LLMCall.created_at >= start)).scalar()
    return float(v or 0.0)
