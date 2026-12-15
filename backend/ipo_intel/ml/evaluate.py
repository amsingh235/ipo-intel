"""Turn a BacktestResult into the tables a model-performance page and a milestone report need."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .metrics import brier, expected_calibration_error, quintile_spread, regression_metrics, reliability_table
from .walkforward import CHAMPION, BacktestResult


def pooled_regression(r: BacktestResult) -> pd.DataFrame:
    rows = []
    for m, g in r.points.groupby("model"):
        rows.append({"model": m, **regression_metrics(g.y_log.to_numpy(), g.pred_log.to_numpy(), g.ref_log.to_numpy()),
                     **quintile_spread(g.y_log.to_numpy(), g.pred_log.to_numpy())})
    return pd.DataFrame(rows).sort_values("mae").reset_index(drop=True)


def by_year(r: BacktestResult, models: list[str]) -> pd.DataFrame:
    rows = []
    for (yr, m), g in r.points[r.points.model.isin(models)].groupby(["year", "model"]):
        met = regression_metrics(g.y_log.to_numpy(), g.pred_log.to_numpy(), g.ref_log.to_numpy())
        rows.append({"year": yr, "model": m, "n": met["n"], "mae": met["mae"], "spearman": met["spearman"],
                     "r2_oos_vs_mean": met["r2_oos_vs_mean"]})
    return pd.DataFrame(rows).pivot_table(index="year", columns="model", values=["mae", "spearman"]).round(3)


def by_regime(r: BacktestResult, regime: pd.Series, models: list[str]) -> pd.DataFrame:
    pts = r.points[r.points.model.isin(models)].merge(regime.rename("regime"), left_on="ipo_id", right_index=True)
    rows = []
    for (reg, m), g in pts.groupby(["regime", "model"]):
        met = regression_metrics(g.y_log.to_numpy(), g.pred_log.to_numpy(), g.ref_log.to_numpy())
        rows.append({"regime": reg, "model": m, "n": met["n"], "mae": round(met["mae"], 3),
                     "spearman": round(met["spearman"], 3), "mean_actual_gain": round(float(np.expm1(g.y_log).mean()), 3)})
    return pd.DataFrame(rows)


def probability_scores(r: BacktestResult) -> pd.DataFrame:
    rows = []
    for (ev, method), g in r.probs.groupby(["event", "method"]):
        clim = r.probs[(r.probs.event == ev) & (r.probs.method == "climatology")]
        b, bc = brier(g.prob.to_numpy(), g.outcome.to_numpy()), brier(clim.prob.to_numpy(), clim.outcome.to_numpy())
        rows.append({"event": ev, "method": method, "n": len(g), "base_rate": round(float(g.outcome.mean()), 3),
                     "brier": round(b, 4), "brier_skill_vs_climatology": round(1 - b / bc, 3) if bc > 0 else np.nan,
                     "ece": round(expected_calibration_error(g.prob.to_numpy(), g.outcome.to_numpy()), 3)})
    return pd.DataFrame(rows)


def reliability(r: BacktestResult, event: str = "gain_gt_0", method: str = "champion_conformal") -> pd.DataFrame:
    g = r.probs[(r.probs.event == event) & (r.probs.method == method)]
    return reliability_table(g.prob.to_numpy(), g.outcome.to_numpy()).round(3)


def interval_coverage(r: BacktestResult) -> pd.DataFrame:
    rows = []
    for method, g in r.intervals.groupby("method"):
        cov = ((g.y_log >= g.lo_log) & (g.y_log <= g.hi_log)).mean()
        width = (np.expm1(g.hi_log) - np.expm1(g.lo_log)).median()
        rows.append({"method": method, "nominal": 0.80, "empirical_coverage": round(float(cov), 3),
                     "median_width_simple_return": round(float(width), 3), "n": len(g)})
    return pd.DataFrame(rows)


def summary(r: BacktestResult) -> dict:
    pooled = pooled_regression(r)
    best_base = pooled[pooled.model.str.startswith("base_")].iloc[0]
    champ = pooled[pooled.model == CHAMPION].iloc[0]
    return {"stage": r.stage, "target": r.target, "n_test": int(champ["n"]),
            "champion_mae": round(float(champ["mae"]), 4), "best_baseline": best_base["model"],
            "best_baseline_mae": round(float(best_base["mae"]), 4),
            "champion_minus_best_baseline_mae": round(float(champ["mae"] - best_base["mae"]), 4),
            "champion_spearman": round(float(champ["spearman"]), 3),
            "champion_r2_oos": round(float(champ["r2_oos_vs_mean"]), 3)}
