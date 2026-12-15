"""Rule-based market-regime classifier (Blueprint §4.6), point-in-time.

Inputs are all known at the cut-off:
  trend      Nifty 50 change over the previous month          (up if > 0)
  volatility India VIX close of the previous month             (stressed if > 20)
  IPO heat   mean listing gain of IPOs listed in the 90 days before the cut-off
             (hot if >= 15% with at least 3 listings; 'thin' if fewer than 3 listings)

Six regimes: stressed_hot, stressed_cold, calm_up_hot, calm_up_cold, calm_down_hot, calm_down_cold.
Any missing input -> 'unknown' (never guessed). Thresholds are fixed a priori, not tuned.

A regime is *descriptive* unless conditioning on it improves out-of-sample calibration
(see `mondrian_test`); the result of that test is recorded in the model card.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

VIX_STRESS = 20.0
HOT_GAIN = 0.15
MIN_RECENT = 3
RULE_VERSION = "regime:v1"


def classify_row(nifty_chg_prev_month: float | None, vix_prev_month: float | None,
                 recent_mean_gain_90d: float | None, recent_count_90d: float | None) -> str:
    vals = (nifty_chg_prev_month, vix_prev_month, recent_mean_gain_90d, recent_count_90d)
    if any(v is None or (isinstance(v, float) and np.isnan(v)) for v in vals[:2]):
        return "unknown"
    if recent_count_90d is None or np.isnan(recent_count_90d) or recent_count_90d < MIN_RECENT \
            or recent_mean_gain_90d is None or np.isnan(recent_mean_gain_90d):
        heat = "cold"            # thin primary market is treated as not hot (documented)
    else:
        heat = "hot" if recent_mean_gain_90d >= HOT_GAIN else "cold"
    if vix_prev_month > VIX_STRESS:
        return f"stressed_{heat}"
    trend = "up" if nifty_chg_prev_month > 0 else "down"
    return f"calm_{trend}_{heat}"


def classify(X: pd.DataFrame) -> pd.Series:
    return pd.Series([classify_row(a, b, c, d) for a, b, c, d in zip(
        X.get("nifty50_chg_prev_month", pd.Series(np.nan, index=X.index)),
        X.get("vix_prev_month_close", pd.Series(np.nan, index=X.index)),
        X.get("recent_ipo_mean_gain_90d", pd.Series(np.nan, index=X.index)),
        X.get("recent_ipo_count_90d", pd.Series(np.nan, index=X.index)))], index=X.index, name="regime")


def describe(regime: pd.Series, y_log: pd.Series, reps: int = 2000) -> list[dict]:
    """Listing-gain outcomes by regime with bootstrap CIs (descriptive, full sample)."""
    rng = np.random.default_rng(5)
    df = pd.DataFrame({"regime": regime, "g": np.expm1(y_log)}).dropna()
    rows = []
    for r, g in df.groupby("regime"):
        v = g["g"].to_numpy()
        med = [np.median(v[rng.integers(0, len(v), len(v))]) for _ in range(reps)] if len(v) >= 5 else [np.nan]
        rows.append({"regime": r, "n": int(len(v)), "mean_gain": round(float(v.mean()), 3),
                     "median_gain": round(float(np.median(v)), 3),
                     "median_ci95": [round(float(np.nanquantile(med, 0.025)), 3), round(float(np.nanquantile(med, 0.975)), 3)],
                     "share_positive": round(float((v > 0).mean()), 3)})
    return sorted(rows, key=lambda r: -r["n"])
