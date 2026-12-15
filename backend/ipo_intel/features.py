"""Point-in-time feature construction.

Every IPO is scored at a defined information cut-off (a "stage"). A feature may only use
information whose availability time is strictly before that cut-off:

    A  pre-subscription   cut-off = open date       (RHP + price band are public; no demand data)
    B  post-subscription  cut-off = close date EOD  (final subscription known; listing not yet)

Features built from other IPOs (market momentum) use only IPOs whose *listing date* is before the
cut-off, so an IPO that closed earlier but has not yet listed cannot leak its outcome.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

STAGES = ("A", "B")


@dataclass
class FeatureSet:
    stage: str
    X: pd.DataFrame          # model inputs, index = ipo_id
    y: pd.Series             # log listing return (log(open / issue))
    meta: pd.DataFrame       # ipo_id, cutoff, close_date, listing_date, year, sector, flags
    feature_notes: dict[str, str]


def _wide_fin(fin: pd.DataFrame) -> pd.DataFrame:
    w = fin.pivot_table(index="ipo_id", columns=["metric", "period_index"], values="value", aggfunc="first")
    w.columns = [f"{m}_{p}" for m, p in w.columns]
    return w


def _safe_ratio(a: pd.Series, b: pd.Series) -> pd.Series:
    r = a / b.where(b.abs() > 1e-9)
    return r.replace([np.inf, -np.inf], np.nan)


def _recent_ipo_stats(cutoffs: pd.Series, listing: pd.DataFrame, window_days: int = 90) -> pd.DataFrame:
    """For each IPO, stats over *other* IPOs that listed in [cutoff - window, cutoff)."""
    ld = listing["listing_date"].values.astype("datetime64[ns]")
    gain = listing["listing_gain_open"].values
    out = []
    for c in cutoffs.values.astype("datetime64[ns]"):
        m = (ld < c) & (ld >= c - np.timedelta64(window_days, "D"))
        g = gain[m]
        g = g[~np.isnan(g)]
        out.append((len(g), g.mean() if len(g) else np.nan, (g > 0).mean() if len(g) else np.nan,
                    np.median(g) if len(g) else np.nan))
    return pd.DataFrame(out, index=cutoffs.index,
                        columns=["recent_ipo_count_90d", "recent_ipo_mean_gain_90d",
                                 "recent_ipo_pos_rate_90d", "recent_ipo_median_gain_90d"])


def build(t: dict[str, pd.DataFrame], stage: str, top_sectors: int = 10) -> FeatureSet:
    assert stage in STAGES, stage
    issue = t["ipo_issue"].set_index("ipo_id")
    listing = t["ipo_listing"].set_index("ipo_id")
    mkt = t["market_snapshot"].set_index("ipo_id")
    sub = t["ipo_subscription"]
    fin = _wide_fin(t["ipo_financials"]).reindex(issue.index)

    cutoff = issue["open_date"] if stage == "A" else issue["close_date"] + pd.Timedelta(hours=23, minutes=59)
    X = pd.DataFrame(index=issue.index)
    notes: dict[str, str] = {}

    # ---- issue structure (known from RHP / price-band announcement)
    X["log_issue_size_cr"] = np.log(issue["issue_size_cr"])
    X["log_issue_price"] = np.log(issue["issue_price"] if stage == "B" else issue["price_band_high"].fillna(issue["issue_price"]))
    X["price_band_width"] = _safe_ratio(issue["price_band_high"] - issue["price_band_low"], issue["price_band_low"])
    X["ofs_fraction"] = issue["ofs_fraction"]
    X["ofs_fraction_missing"] = issue["ofs_fraction"].isna().astype(float)
    X["log_retail_min_amount"] = np.log(issue["retail_min_amount"])
    notes["log_issue_price"] = "Stage A uses the upper end of the price band (final price is set after book-building)."

    # ---- financials from the offer document (unit-free transforms only)
    rev = lambda p: fin.get(f"revenue_{p}", pd.Series(np.nan, index=fin.index)).fillna(
        fin.get(f"total_income_{p}", pd.Series(np.nan, index=fin.index)))
    pat = lambda p: fin.get(f"pat_{p}", pd.Series(np.nan, index=fin.index))
    assets = lambda p: fin.get(f"total_assets_{p}", pd.Series(np.nan, index=fin.index))
    X["pat_margin_0"] = _safe_ratio(pat(0), rev(0)).clip(-2, 1)
    X["pat_margin_1"] = _safe_ratio(pat(1), rev(1)).clip(-2, 1)
    X["rev_growth_01"] = (_safe_ratio(rev(0), rev(1)) - 1).clip(-1, 5)
    X["rev_growth_12"] = (_safe_ratio(rev(1), rev(2)) - 1).clip(-1, 5)
    X["asset_growth_01"] = (_safe_ratio(assets(0), assets(1)) - 1).clip(-1, 5)
    X["roa_0"] = _safe_ratio(pat(0), assets(0)).clip(-1, 1)
    X["profitable_latest"] = (pat(0) > 0).astype(float).where(pat(0).notna())
    pats = fin[[c for c in fin.columns if c.startswith("pat_")]]
    X["loss_periods"] = (pats < 0).sum(axis=1).where(pats.notna().any(axis=1))
    X["fin_missing"] = rev(0).isna().astype(float)
    notes["rev_growth_01"] = ("Period 0 can be a stub (part-year) period in RHPs; rev_growth_12 compares two "
                              "earlier periods that are more likely to be full years.")

    # ---- sector (one-hot, top-N by frequency in the full sample: a label set, not a target statistic)
    sec = issue["sector"].fillna("Unknown")
    top = sec.value_counts().index[:top_sectors]
    for s in top:
        X[f"sector_{s.lower().replace(' ', '_').replace('-', '_')}"] = (sec == s).astype(float)

    # ---- market context
    straddle = issue["open_date"].dt.to_period("M") != issue["close_date"].dt.to_period("M")
    nifty_m = mkt["nifty50_chg_monthly"]
    vix_m = mkt["vix_close_monthly"]
    if stage == "A":
        # "previous month" is defined relative to the close month; if the issue window crosses a
        # month boundary that month is not complete at the open date -> drop rather than leak.
        nifty_m, vix_m = nifty_m.where(~straddle), vix_m.where(~straddle)
        notes["nifty50_chg_prev_month"] = "Set to NaN for Stage A when the issue window crosses a month boundary."
    X["nifty50_chg_prev_month"] = nifty_m
    X["vix_prev_month_close"] = vix_m
    rs = _recent_ipo_stats(cutoff, listing.assign(listing_date=issue["listing_date"]))
    X = X.join(rs)

    if stage == "B":
        X["nifty50_chg_prev_week"] = mkt["nifty50_chg_weekly"]
        X["nifty50_chg_prev_day"] = mkt["nifty50_chg_daily"]
        X["vix_prev_day_close"] = mkt["vix_close_daily"]
        final = sub[sub["kind"] == "final"].set_index("ipo_id")["times"]
        X["log1p_sub_total_final"] = np.log1p(final.reindex(X.index))
        dw = sub[sub["kind"] == "daywise"]
        for d in (1, 2):
            for cat in ("qib", "nii", "retail", "total"):
                s = dw[(dw["day"] == d) & (dw["category"] == cat)].set_index("ipo_id")["times"]
                X[f"log1p_sub_{cat}_day{d}"] = np.log1p(s.reindex(X.index))
        notes["log1p_sub_*_day{1,2}"] = ("Cumulative category subscription at end of day 1/2. Final-day category "
                                          "figures are missing upstream for most IPOs, so QIB final demand is "
                                          "NOT in the model; this understates achievable Stage-B accuracy.")

    y = np.log(listing["nse_open"] / listing["issue_price"]).reindex(X.index)
    meta = pd.DataFrame({
        "cutoff": cutoff,
        "close_date": issue["close_date"],
        "listing_date": issue["listing_date"],
        "year": issue["close_date"].dt.year,
        "sector": sec,
        "company_name": issue["company_name"],
        "issue_price": issue["issue_price"],
        "y_close_log": np.log(listing["nse_close"] / listing["issue_price"]),
    }, index=X.index)
    return FeatureSet(stage=stage, X=X, y=y, meta=meta, feature_notes=notes)
