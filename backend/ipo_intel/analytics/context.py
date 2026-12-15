"""Optional DB helper: build an IssueContext from ORM rows. The only analytics module that touches the ORM
(duck-typed; no session needed for build_issue_context)."""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from ipo_intel.analytics.types import FinLine, IssueContext, PeerRow


def _line(ln: Any) -> FinLine:
    keys = ("line_item", "value", "unit", "period_label", "period_end", "period_months", "period_index",
            "consolidated", "statement", "page", "quote", "document_id", "source_id")
    return FinLine(**{k: getattr(ln, k, None) for k in keys if getattr(ln, k, None) is not None or k == "value"})


def _pick_subscription(subs: Iterable[Any]) -> dict[str, Any]:
    """Latest snapshot per category; final snapshots win over non-final."""
    best: dict[str, Any] = {}
    for s in subs:
        if s.times_subscribed is None and getattr(s, "applications", None) is None:
            continue
        key = (bool(s.is_final), getattr(s, "as_of", None) is not None and s.as_of.timestamp() or 0, s.issue_day or 0)
        cur = best.get(s.category)
        if cur is None or key > cur[0]:
            best[s.category] = (key, s)
    return {c: v[1] for c, v in best.items()}


def peers_from_mappings(rows: Sequence[Any]) -> list[PeerRow]:
    out = []
    for r in rows:
        m = r.metrics or {}
        out.append(PeerRow(name=r.peer_name, symbol=r.peer_symbol, origin=r.origin, pe=m.get("pe"), pb=m.get("pb"),
                           ev_ebitda=m.get("ev_ebitda"), ev_sales=m.get("ev_sales")))
    return out


def build_issue_context(ipo: Any, lines: Sequence[Any], subscriptions: Sequence[Any] = (), *,
                        peer_mappings: Sequence[Any] = (), **extras: Any) -> IssueContext:
    """`extras` may carry document-derived facts: use_of_proceeds_cr, pre_ipo_placements, auditor_changed,
    auditor_qualification, litigation_count, litigation_amount_cr, top_customer_share, top5_customer_share."""
    subs = _pick_subscription(subscriptions)
    g = lambda c: subs[c].times_subscribed if c in subs else None  # noqa: E731
    fields = ("price_band_low", "price_band_high", "issue_price", "lot_size", "issue_size_cr", "fresh_issue_cr", "ofs_cr",
              "ofs_fraction", "pre_issue_shares", "post_issue_shares", "promoter_holding_pre", "promoter_holding_post",
              "open_date", "board", "source_id")
    kw = {f: getattr(ipo, f, None) for f in fields}
    company = getattr(ipo, "company", None)
    return IssueContext(
        ipo_id=getattr(ipo, "id", None), company_name=getattr(company, "legal_name", None),
        sector=getattr(ipo, "sector", None) or getattr(company, "sector", None),
        lines=[_line(l) for l in lines],
        retail_times=g("retail"), qib_times=g("qib"), nii_times=g("nii"), total_times=g("total"),
        retail_applications=getattr(subs.get("retail"), "applications", None),
        subscription_final=(all(s.is_final for s in subs.values()) if subs else None),
        peers=peers_from_mappings(peer_mappings), **kw, **extras)


def load_issue_context(session: Any, ipo_id: int, **extras: Any) -> IssueContext:
    """Load an IPO with its financial lines, subscription snapshots and peer mappings from the DB."""
    from sqlalchemy import select
    from ipo_intel.db.models import IPO, FinancialLine, PeerMapping, SubscriptionSnapshot
    ipo = session.get(IPO, ipo_id)
    if ipo is None:
        raise LookupError(f"ipo {ipo_id} not found")
    q = lambda m: session.execute(select(m).where(m.ipo_id == ipo_id)).scalars().all()  # noqa: E731
    return build_issue_context(ipo, q(FinancialLine), q(SubscriptionSnapshot), peer_mappings=q(PeerMapping), **extras)
