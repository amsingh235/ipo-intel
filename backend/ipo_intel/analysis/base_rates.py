"""Hypothesis test: "most Indian IPOs are profitable". Tested on listing-day outcomes only,
because no post-listing price history is loaded yet (decision D1). Bootstrap CIs, by year."""
from __future__ import annotations

import numpy as np
import pandas as pd

RNG = np.random.default_rng(11)


def _boot_ci(x: np.ndarray, stat=np.mean, n: int = 4000) -> tuple[float, float]:
    if len(x) < 3:
        return (np.nan, np.nan)
    s = [stat(RNG.choice(x, size=len(x), replace=True)) for _ in range(n)]
    return (float(np.quantile(s, 0.025)), float(np.quantile(s, 0.975)))


def listing_day_base_rates(listing: pd.DataFrame, issue: pd.DataFrame, exclude: set[str] | None = None) -> dict:
    d = listing.merge(issue[["ipo_id", "close_date", "issue_size_cr"]], on="ipo_id")
    if exclude:
        d = d[~d.ipo_id.isin(exclude)]
    g_open, g_close = d.listing_gain_open.to_numpy(), d.listing_day_return_close.to_numpy()
    w = d.issue_size_cr.to_numpy()
    out = {
        "n": int(len(d)),
        "share_open_above_issue": float((g_open > 0).mean()),
        "share_open_above_issue_ci95": _boot_ci((g_open > 0).astype(float)),
        "share_open_at_issue": float((g_open == 0).mean()),
        "share_open_below_issue": float((g_open < 0).mean()),
        "share_close_above_issue": float((g_close > 0).mean()),
        "share_close_below_issue": float((g_close < 0).mean()),
        "share_open_gain_gt_10pct": float((g_open > 0.10).mean()),
        "mean_listing_gain_open": float(g_open.mean()),
        "mean_listing_gain_open_ci95": _boot_ci(g_open),
        "median_listing_gain_open": float(np.median(g_open)),
        "median_listing_gain_open_ci95": _boot_ci(g_open, np.median),
        "issue_size_weighted_mean_gain_open": float(np.average(g_open, weights=w)),
        "mean_listing_day_return_close": float(g_close.mean()),
        "median_listing_day_return_close": float(np.median(g_close)),
    }
    yr = d.assign(year=d.close_date.dt.year).groupby("year").agg(
        n=("ipo_id", "size"),
        share_open_above_issue=("listing_gain_open", lambda s: (s > 0).mean()),
        median_gain_open=("listing_gain_open", "median"),
        mean_gain_open=("listing_gain_open", "mean"),
        share_close_below_issue=("listing_day_return_close", lambda s: (s < 0).mean()),
    ).round(3)
    out["by_year"] = yr.reset_index().to_dict(orient="records")
    return out
