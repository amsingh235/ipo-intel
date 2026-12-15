"""Valuation at the price band and peer comparison. Code only. Version 'val:v1'.

Market cap = post-issue shares x price. Multiples use the latest annual period of the *issuer's own restated
financials* (pre-issue). P/B uses pre-issue net worth (fresh-issue proceeds are not added). Absolute rupee
amounts need a known unit; if the unit is unknown, market-cap-based multiples are None with a reason.
"""
from __future__ import annotations

import statistics
from typing import Any, Sequence

from ipo_intel.analytics.ratios import Table, combine, compute_ratios
from ipo_intel.analytics.types import (FinancialLineLike, PeerComparison, PeerMetricComparison, PeerRow, RatioValue,
                                       ValuationResult)

_CR = 1e7  # rupees per crore
METRICS = ("pe", "pb", "ev_ebitda", "ev_sales")


def _rv(v: float | None, formula: str, inputs: dict[str, Any], period: str | None, missing: list[str],
        unit: str, note: str | None = None) -> RatioValue:
    return RatioValue(value=v, formula=formula, inputs=inputs, period=period, missing=missing, unit=unit, note=note)


def _abs_cr(t: Table, item: str) -> tuple[float | None, str | None]:
    a = t.get(item, 0)
    if a is None:
        return None, f"{item} not available"
    if a.cr is None:
        return None, f"{item} unit unknown ({a.unit_key!r}); cannot convert to INR crore"
    return a.cr, None


def valuation_at_band(ipo: Any, lines: Sequence[FinancialLineLike], *, shares_post_issue: float | None) -> ValuationResult:
    """Market cap at band low/high and P/E, P/B, EV/EBITDA, EV/Sales, PEG. `ipo` is any object with
    price_band_low/high (and optionally issue_price, post_issue_shares, id), e.g. db.models.IPO."""
    t = Table(lines)
    res = ValuationResult(ipo_id=getattr(ipo, "id", None), financial_period=t.periods[0].label if t.periods else None)
    low, high = getattr(ipo, "price_band_low", None), getattr(ipo, "price_band_high", None)
    price_note = None
    if low is None and high is None and getattr(ipo, "issue_price", None) is not None:
        low = high = ipo.issue_price
        price_note = "price band missing; issue_price used for both low and high"
    res.price_low, res.price_high = low, high
    shares, share_note = shares_post_issue, None
    if shares is None and getattr(ipo, "post_issue_shares", None) is not None:
        shares, share_note = float(ipo.post_issue_shares), "shares from ipo.post_issue_shares"
    res.shares_post_issue = shares
    if shares is None:
        res.reasons.append("post-issue share count unknown: market cap and all price-based multiples are None")
    if low is None or high is None:
        res.reasons.append("price band unknown")

    pat, r1 = _abs_cr(t, "pat")
    nw, r2 = _abs_cr(t, "net_worth")
    rev_a, _ = t.revenue(0)
    rev = rev_a.cr if rev_a is not None else None
    ebitda, r4 = _abs_cr(t, "ebitda")
    debt_a, cash_a = t.get("total_borrowings", 0), t.get("cash_and_equivalents", 0)
    ccr = compute_ratios(lines)["pat_cagr"].value

    for side, price in (("low", low), ("high", high)):
        mc: float | None = None
        miss = [] if shares is not None else ["post_issue_shares"]
        if price is None:
            miss.append(f"price_band_{side}")
        if shares is not None and price is not None:
            mc = shares * price / _CR
        note = "; ".join(x for x in (price_note, share_note) if x) or None
        res.metrics[f"market_cap_{side}_cr"] = _rv(mc, "post_issue_shares x price / 1e7", {"shares": shares, "price": price},
                                                 None, miss, "inr_cr", note)

        def ratio(name: str, num: float | None, den: float | None, what: str, reason: str | None, extra_miss: list[str]) -> None:
            m = list(miss) + extra_miss
            val, note2 = None, None
            if mc is not None and not extra_miss and num is not None and den is not None:
                if den > 0:
                    val = num / den
                else:
                    note2 = f"{what} not positive ({den:.4g}); multiple not meaningful"
            elif reason:
                note2 = reason
            res.metrics[f"{name}_{side}"] = _rv(val, f"{what_formula[name]}", {"market_cap_cr": mc, what: den, "num": num},
                                               t.periods[0].label if t.periods else None, m, "x", note2)
            if val is None and note2 and note2 not in res.reasons:
                res.reasons.append(f"{name}_{side}: {note2}")

        what_formula = {"pe": "market_cap / pat", "pb": "market_cap / net_worth(pre-issue)",
                        "ev_ebitda": "(market_cap + total_borrowings - cash) / ebitda", "ev_sales": "(market_cap + total_borrowings - cash) / revenue"}
        ratio("pe", mc, pat, "pat", r1, [] if pat is not None else ["pat(unit-known)"])
        ratio("pb", mc, nw, "net_worth", r2, [] if nw is not None else ["net_worth(unit-known)"])
        ev: float | None = None
        ev_miss: list[str] = []
        if mc is not None:
            if debt_a is None or cash_a is None or debt_a.cr is None or cash_a.cr is None:
                ev_miss = [n for n, a in (("total_borrowings", debt_a), ("cash_and_equivalents", cash_a)) if a is None or a.cr is None]
            else:
                ev = mc + debt_a.cr - cash_a.cr
        ev_reason = "EV needs borrowings and cash with known units" if ev_miss else None
        ratio("ev_ebitda", ev, ebitda, "ebitda", ev_reason or r4, ev_miss + ([] if ebitda is not None else ["ebitda(unit-known)"]))
        ratio("ev_sales", ev, rev, "revenue", ev_reason, ev_miss + ([] if rev is not None else ["revenue(unit-known)"]))
        pe = res.value(f"pe_{side}")
        if pe is not None and ccr is not None and ccr > 0:
            res.metrics[f"peg_{side}"] = _rv(pe / (ccr * 100), "pe / (pat_cagr x 100)", {"pe": pe, "pat_cagr": ccr},
                                             res.financial_period, [], "x", "historical CAGR, not a forecast")
        else:
            why = "pe unavailable" if pe is None else "pat_cagr unavailable" if ccr is None else "pat_cagr not positive"
            res.metrics[f"peg_{side}"] = _rv(None, "pe / (pat_cagr x 100)", {}, res.financial_period, [why], "x", why)
    return res


def peer_comparison(target: ValuationResult, peers: list[PeerRow], *, basis: str = "high") -> PeerComparison:
    """Premium/discount of the issuer's multiples (at `basis` = high|low band) vs the peer median.
    Peers whose origin is the issuer's own RHP basis-for-price section are issuer-selected: flagged."""
    out = PeerComparison(n_peers=len(peers))
    out.issuer_selected = any(p.origin == "rhp_basis_for_issue_price" for p in peers)
    if not peers:
        out.warnings.append("no peers supplied")
    if out.issuer_selected:
        out.warnings.append("peer set selected by the issuer/lead managers in the RHP (basis for issue price); "
                            "may be curated to look favourable. Treat as indicative, not independent.")
    for m in METRICS:
        tv = target.value(f"{m}_{basis}")
        vals = [getattr(p, m) for p in peers if getattr(p, m) is not None and getattr(p, m) > 0]
        med = statistics.median(vals) if vals else None
        reason = None
        prem = None
        if tv is None:
            reason = "issuer multiple unavailable"
        elif med is None:
            reason = "no peer values"
        elif tv <= 0:
            reason = "issuer multiple not positive"
        else:
            prem = (tv / med - 1) * 100
        if 0 < len(vals) < 3:
            out.warnings.append(f"{m}: only {len(vals)} peer value(s); median is fragile")
        out.comparisons[m] = PeerMetricComparison(metric=m, target=tv, peer_median=med, n_peers=len(vals),
                                                  premium_pct=prem, reason=reason)
    return out
