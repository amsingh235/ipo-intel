"""Datasets for ML v2 (all from local, licensed/open files; nothing fetched here).

  ghosh tables   data/processed/*.parquet   (Ghosh et al. 2024, CC BY-NC-SA 4.0, third_party)
  gmp history    data/processed/gmp_observation.parquet  (Investorgain via Ghosh; UNOFFICIAL, grade D)
  gmp holdout    IPO Scouter CSV (CC BY 4.0; attribution required) — Oct–Nov 2026, never used for fitting
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
PROC = ROOT / "data" / "processed"
ISC_CSV = Path("/home/user/iposcouter/india-ipo-gmp-vs-listing/ipo_gmp_vs_listing_2026.csv")
ISC_ATTRIBUTION = "Source: IPO Scouter (iposcouter.com) — https://iposcouter.com/ipo-gmp-vs-listing-price/ (CC BY 4.0)"

# Stage-B features that can actually be observed for a live IPO from the offer document + the
# exchange's final subscription figure. Market/peer-IPO features are excluded because there is no
# licensed live market feed yet (D1); they are evaluated separately as 'full' for comparison.
LEAN_B = ["log1p_sub_total_final", "log_issue_size_cr", "log_issue_price", "price_band_width",
          "ofs_fraction", "ofs_fraction_missing"]


def load_tables() -> dict[str, pd.DataFrame]:
    names = ["ipo_issue", "ipo_listing", "ipo_subscription", "market_snapshot", "ipo_financials"]
    return {n: pd.read_parquet(PROC / f"{n}.parquet") for n in names}


def gmp_history(issue: pd.DataFrame | None = None) -> pd.DataFrame:
    """Ghosh/Investorgain GMP rows. p = log(1 + GMP-implied gain), y = log(1 + listing gain).
    Timing of the quote is not recorded upstream (assumed last quote before listing)."""
    g = pd.read_parquet(PROC / "gmp_observation.parquet").dropna(subset=["gmp_implied_gain", "listing_gain_actual"])
    g = g.reset_index(drop=True)
    g["gid"] = "gmp:" + g.index.astype(str)
    g["p"] = np.log1p(g["gmp_implied_gain"])
    g["y"] = np.log1p(g["listing_gain_actual"])
    g["z"] = g["p"].abs()
    g["listing_date"] = pd.to_datetime(g["listing_date"])
    g["cutoff"] = g["listing_date"] - pd.Timedelta(days=1)
    g["year"] = g["listing_date"].dt.year
    g["log1p_sub"] = np.log1p(g["subscription_total"])
    if issue is not None:      # link to Ghosh mainboard ids (symbol + issue price within 2%)
        iss = issue[["ipo_id", "nse_symbol", "issue_price"]].dropna(subset=["nse_symbol"])
        m = g.merge(iss, on="nse_symbol", how="left", suffixes=("", "_iss"))
        ok = np.isclose(m["issue_price"], m["issue_price_iss"], rtol=0.02)
        m.loc[~ok, "ipo_id"] = np.nan
        g = m.drop(columns=["issue_price_iss"]).drop_duplicates("gid")
    return g


def gmp_holdout_2026() -> pd.DataFrame:
    """IPO Scouter 2026 listings with a usable GMP (excluded rows dropped, reason kept)."""
    if not ISC_CSV.exists():
        return pd.DataFrame()
    d = pd.read_csv(ISC_CSV)
    d = d[(d["excluded_from_gmp_stats"].astype(str).str.lower() != "yes") & d["gmp_mid_inr"].notna()].copy()
    d["p"] = np.log1p(d["gmp_mid_inr"] / d["issue_price_inr"])
    d["y"] = np.log(d["listing_open_inr"] / d["issue_price_inr"])
    d["z"] = d["p"].abs()
    d["listing_date"] = pd.to_datetime(d["listing_date"])
    d["gmp_observed_date"] = pd.to_datetime(d["gmp_observed_date"])
    d["stale_days"] = (d["listing_date"] - d["gmp_observed_date"]).dt.days
    d["segment"] = d["segment"].str.lower()
    return d
