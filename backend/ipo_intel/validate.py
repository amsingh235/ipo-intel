"""Data-quality validation for canonical IPO tables.

Each check emits per-IPO flags (so the UI can show them next to the record) and an aggregate
summary (so a milestone report can quote it). Flags never delete rows; models decide what to do.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd


def run_checks(t: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, dict]:
    issue, listing, sub = t["ipo_issue"], t["ipo_listing"], t["ipo_subscription"]
    fin = t["ipo_financials"]
    f = pd.DataFrame({"ipo_id": issue["ipo_id"]}).set_index("ipo_id")
    i = issue.set_index("ipo_id")
    l = listing.set_index("ipo_id")

    bb = i["issue_type"].eq("book_built")
    f["price_outside_band"] = bb & ~i["issue_price"].between(i["price_band_low"] - 1e-6, i["price_band_high"] + 1e-6)
    f["missing_price_band"] = bb & i["price_band_low"].isna()
    f["bad_date_order"] = ~((i["open_date"] <= i["close_date"]) & (i["close_date"] < i["listing_date"]))
    f["listing_gap_gt_30d"] = (i["listing_date"] - i["close_date"]).dt.days > 30
    f["missing_dates"] = i[["open_date", "close_date", "listing_date"]].isna().any(axis=1)
    f["implausible_listing_gain"] = ~l["listing_gain_open"].between(-0.8, 5.0)
    f["open_equals_issue_price"] = np.isclose(l["nse_open"], l["issue_price"])
    f["ohlc_inconsistent"] = (l["nse_high"] < l[["nse_open", "nse_close"]].max(axis=1) - 1e-6) | (
        l["nse_low"] > l[["nse_open", "nse_close"]].min(axis=1) + 1e-6)
    f["nse_bse_close_diverge_gt5pct"] = (l["nse_close"] / l["bse_close"] - 1).abs() > 0.05
    f["duplicate_symbol"] = i["nse_symbol"].duplicated(keep=False) & i["nse_symbol"].ne("NAN")

    final = sub[sub["kind"] == "final"].set_index("ipo_id")["times"]
    daywise = sub[sub["kind"] == "daywise"]
    last_day = daywise.groupby("ipo_id")["day"].max()
    last_total = daywise[daywise["category"] == "total"].sort_values("day").groupby("ipo_id")["times"].last()
    f["missing_final_subscription"] = ~f.index.isin(final.index)
    # Daywise series that stop well short of the final figure are incomplete (not the final day).
    f["daywise_series_incomplete"] = (last_total.reindex(f.index) < 0.9 * final.reindex(f.index)).fillna(True)
    f["daywise_last_day"] = last_day.reindex(f.index)

    has = fin.pivot_table(index="ipo_id", columns="metric", values="value", aggfunc="count")
    f["missing_revenue"] = ~f.index.isin(has.index[(has.get("revenue", 0) > 0) | (has.get("total_income", 0) > 0)])
    f["missing_pat"] = ~f.index.isin(has.index[has.get("pat", 0) > 0])
    f["missing_ofs_split"] = i["ofs_fraction"].isna()

    flag_cols = [c for c in f.columns if f[c].dtype == bool]
    year = i["close_date"].dt.year
    summary = {
        "n_ipos": int(len(f)),
        "close_year_range": [int(year.min()), int(year.max())],
        "ipos_per_close_year": {int(k): int(v) for k, v in year.value_counts().sort_index().items()},
        "flag_counts": {c: int(f[c].sum()) for c in flag_cols},
        "daywise_last_day_distribution": {int(k): int(v) for k, v in f["daywise_last_day"].value_counts().sort_index().items()},
        "listing_gain_open": {k: float(v) for k, v in l["listing_gain_open"].describe().items()},
        "known_gaps": [
            "Universe completeness unverified: 418 IPOs vs an exchange master list (needs NSE/BSE/SEBI or licensed list).",
            "No 2024-2026 IPOs: the dataset stops at 2023 close dates.",
            "Final-day category-wise (QIB/NII/retail) subscription absent for most IPOs; only final total exists.",
            "No shares-outstanding / post-issue market cap / EPS: valuation multiples cannot be computed from this source.",
            "No post-listing price history: 1M-12M returns need a price source (decision D1).",
            "Financial statement units not stated upstream; only unit-free ratios are used in models.",
        ],
    }
    return f.reset_index(), summary


def write(flags: pd.DataFrame, summary: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    flags.to_parquet(out_dir / "ipo_quality_flags.parquet", index=False)
    (out_dir / "data_quality.json").write_text(json.dumps(summary, indent=2, default=str))
