from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import spearmanr


def regression_metrics(y_log: np.ndarray, p_log: np.ndarray, ref_log: np.ndarray) -> dict:
    """Metrics on the simple-return scale (what an investor sees). ref = climatology prediction
    from the same training window, giving an honest out-of-sample R^2 (can be negative)."""
    y, p, r = np.expm1(y_log), np.expm1(p_log), np.expm1(ref_log)
    err = p - y
    sse, sse_ref = float(np.sum(err ** 2)), float(np.sum((r - y) ** 2))
    rho = spearmanr(y, p).correlation if np.std(p) > 0 else np.nan
    return {
        "n": int(len(y)),
        "mae": float(np.mean(np.abs(err))),
        "rmse": float(np.sqrt(np.mean(err ** 2))),
        "r2_oos_vs_mean": 1 - sse / sse_ref if sse_ref > 0 else np.nan,
        "spearman": float(rho) if rho == rho else np.nan,
        "direction_acc": float(np.mean((p > 0) == (y > 0))),
    }


def brier(prob: np.ndarray, outcome: np.ndarray) -> float:
    return float(np.mean((prob - outcome) ** 2))


def reliability_table(prob: np.ndarray, outcome: np.ndarray, bins: int = 5) -> pd.DataFrame:
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(prob, edges[1:-1]), 0, bins - 1)
    rows = []
    for b in range(bins):
        m = idx == b
        if m.sum():
            rows.append({"bin": f"{edges[b]:.1f}-{edges[b+1]:.1f}", "n": int(m.sum()),
                         "mean_predicted": float(prob[m].mean()), "observed_rate": float(outcome[m].mean())})
    return pd.DataFrame(rows)


def expected_calibration_error(prob: np.ndarray, outcome: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(prob, edges[1:-1]), 0, bins - 1)
    ece = 0.0
    for b in range(bins):
        m = idx == b
        if m.any():
            ece += m.mean() * abs(prob[m].mean() - outcome[m].mean())
    return float(ece)


def quintile_spread(y_log: np.ndarray, p_log: np.ndarray) -> dict:
    """Mean realised listing gain in the top vs bottom predicted quintile: does ranking work?"""
    y = np.expm1(y_log)
    q = pd.qcut(pd.Series(p_log).rank(method="first"), 5, labels=False)
    top, bot = y[q.to_numpy() == 4], y[q.to_numpy() == 0]
    return {"top_quintile_mean_gain": float(top.mean()), "bottom_quintile_mean_gain": float(bot.mean()),
            "spread": float(top.mean() - bot.mean())}
