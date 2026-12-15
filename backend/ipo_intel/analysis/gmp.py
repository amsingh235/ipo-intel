"""How good is the grey market premium (GMP) as a listing-gain forecast, and how does our
Stage-B model compare on the same IPOs? GMP is unofficial and its observation time is unknown,
so this is a benchmark study, not a feature. (Blueprint decision D5.)"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import spearmanr


def _m(actual: np.ndarray, pred: np.ndarray) -> dict:
    return {"mae": float(np.mean(np.abs(pred - actual))),
            "spearman": float(spearmanr(actual, pred).correlation),
            "direction_acc": float(np.mean((pred > 0) == (actual > 0)))}


def gmp_benchmark(gmp: pd.DataFrame, issue: pd.DataFrame, champion_points: pd.DataFrame) -> dict:
    g = gmp.dropna(subset=["gmp_implied_gain", "listing_gain_actual"])
    out = {"n_gmp_rows": int(len(g)), "gmp_alone": _m(g.listing_gain_actual.to_numpy(), g.gmp_implied_gain.to_numpy())}
    # Head-to-head on IPOs present in both (matched by NSE symbol + issue price).
    pts = champion_points.merge(issue[["ipo_id", "nse_symbol", "issue_price"]], on="ipo_id")
    j = pts.merge(g, on=["nse_symbol"], suffixes=("", "_gmp"))
    j = j[np.isclose(j.issue_price, j.issue_price_gmp, rtol=0.02)]
    if len(j) >= 10:
        actual = np.expm1(j.y_log.to_numpy())
        out["head_to_head"] = {"n": int(len(j)),
                               "model_stage_b": _m(actual, np.expm1(j.pred_log.to_numpy())),
                               "gmp": _m(actual, j.gmp_implied_gain.to_numpy())}
    return out
