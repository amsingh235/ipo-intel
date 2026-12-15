"""Can we beat the grey market premium (GMP)? Four tests, all walk-forward / out-of-sample.

E1  Bias:        is GMP systematically too high or too low, and does it over-react (slope < 1)?
E2  Recalibrate: GMP-only correction  actual = a + b*GMP, fitted on earlier years only.
E3  Encompass:   does our Stage-B model carry information GMP lacks?  (actual-GMP) = λ (model-GMP)
E4  Combine:     actual = a + b1*GMP + b2*model, fitted on earlier years only.

    python -m ipo_intel.analysis.gmp_beat
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
PROC, REP = ROOT / "data" / "processed", ROOT / "data" / "reports"
RNG = np.random.default_rng(3)


def _ols(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    X1 = np.column_stack([np.ones(len(X)), X])
    return np.linalg.lstsq(X1, y, rcond=None)[0]


def _pred(beta: np.ndarray, X: np.ndarray) -> np.ndarray:
    return np.column_stack([np.ones(len(X)), X]) @ beta


def _boot(fn, n_rows: int, n: int = 4000) -> tuple[float, float]:
    s = [fn(RNG.integers(0, n_rows, n_rows)) for _ in range(n)]
    return float(np.quantile(s, 0.025)), float(np.quantile(s, 0.975))


def _paired_mae_gain(actual, base, challenger) -> dict:
    """MAE(base) - MAE(challenger) with a paired bootstrap CI. Positive = challenger better."""
    a, b, c = map(np.asarray, (actual, base, challenger))
    d = np.abs(b - a) - np.abs(c - a)
    lo, hi = _boot(lambda i: d[i].mean(), len(d))
    return {"n": int(len(a)), "mae_base": float(np.abs(b - a).mean()), "mae_challenger": float(np.abs(c - a).mean()),
            "improvement": float(d.mean()), "improvement_ci95": [lo, hi]}


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    g = pd.read_parquet(PROC / "gmp_observation.parquet").dropna(subset=["gmp_implied_gain", "listing_gain_actual"])
    g = g.assign(year=g.listing_date.dt.year)
    issue = pd.read_parquet(PROC / "ipo_issue.parquet")[["ipo_id", "nse_symbol", "issue_price"]]
    pts = pd.read_parquet(REP / "oos_points_B_open.parquet")
    pts = pts[pts.model == "ens_mean_all"].merge(issue, on="ipo_id")
    m = pts.merge(g, on="nse_symbol", suffixes=("", "_g"))
    m = m[np.isclose(m.issue_price, m.issue_price_g, rtol=0.02)].copy()
    m["model_gain"], m["actual"] = np.expm1(m.pred_log), np.expm1(m.y_log)
    return g, m


def run() -> dict:
    g, m = load()
    out: dict = {"n_gmp": int(len(g)), "n_matched_with_model": int(len(m)),
                 "years_gmp": g.year.value_counts().sort_index().to_dict(),
                 "years_matched": m.year.value_counts().sort_index().to_dict()}

    # ---- E1 bias & slope (descriptive, full sample)
    err = g.gmp_implied_gain - g.listing_gain_actual
    beta = _ols(g[["gmp_implied_gain"]].to_numpy(), g.listing_gain_actual.to_numpy())
    slope_ci = _boot(lambda i: _ols(g[["gmp_implied_gain"]].to_numpy()[i], g.listing_gain_actual.to_numpy()[i])[1], len(g))
    buckets = pd.cut(g.gmp_implied_gain, [-1, 0, 0.10, 0.30, 0.60, 10], labels=["<=0", "0-10%", "10-30%", "30-60%", ">60%"])
    out["E1_bias"] = {
        "mean_gmp_minus_actual": float(err.mean()), "median_gmp_minus_actual": float(err.median()),
        "ols_intercept": float(beta[0]), "ols_slope": float(beta[1]), "ols_slope_ci95": slope_ci,
        "by_gmp_bucket": g.groupby(buckets, observed=True).agg(
            n=("listing_gain_actual", "size"), mean_gmp=("gmp_implied_gain", "mean"),
            mean_actual=("listing_gain_actual", "mean"),
            share_listed_below_gmp=("listing_gain_actual", lambda s: float((s < g.loc[s.index, "gmp_implied_gain"]).mean())),
        ).round(3).reset_index().astype({"gmp_implied_gain": str}).to_dict(orient="records"),
    }

    # ---- E2 GMP-only recalibration, walk-forward by listing year
    rows = []
    for yr in sorted(g.year.unique()):
        tr, te = g[g.year < yr], g[g.year == yr]
        if len(tr) < 25 or te.empty:
            continue
        b = _ols(tr[["gmp_implied_gain"]].to_numpy(), tr.listing_gain_actual.to_numpy())
        rows.append(te.assign(recal=_pred(b, te[["gmp_implied_gain"]].to_numpy()), slope=b[1]))
    e2 = pd.concat(rows)
    out["E2_recalibrated_gmp"] = {**_paired_mae_gain(e2.listing_gain_actual, e2.gmp_implied_gain, e2.recal),
                                  "test_years": sorted(e2.year.unique().tolist()),
                                  "fitted_slopes": e2.groupby("year").slope.first().round(3).to_dict()}

    # ---- E3 encompassing on matched out-of-sample rows
    y_e, x_e = (m.actual - m.gmp_implied_gain).to_numpy(), (m.model_gain - m.gmp_implied_gain).to_numpy()
    lam = float((x_e @ y_e) / (x_e @ x_e))
    lam_ci = _boot(lambda i: float((x_e[i] @ y_e[i]) / (x_e[i] @ x_e[i])), len(m))
    out["E3_encompassing"] = {"lambda": lam, "lambda_ci95": lam_ci,
                              "reading": "lambda > 0 with CI above 0 => model adds information GMP lacks"}

    # ---- E4 walk-forward combination on matched rows
    rows = []
    for yr in sorted(m.year.unique()):
        tr, te = m[m.year < yr], m[m.year == yr]
        if len(tr) < 25 or te.empty:
            continue
        b = _ols(tr[["gmp_implied_gain", "model_gain"]].to_numpy(), tr.actual.to_numpy())
        bg = _ols(tr[["gmp_implied_gain"]].to_numpy(), tr.actual.to_numpy())
        rows.append(te.assign(combo=_pred(b, te[["gmp_implied_gain", "model_gain"]].to_numpy()),
                              recal=_pred(bg, te[["gmp_implied_gain"]].to_numpy()),
                              w_gmp=b[1], w_model=b[2]))
    e4 = pd.concat(rows)
    out["E4_combination"] = {
        "vs_raw_gmp": _paired_mae_gain(e4.actual, e4.gmp_implied_gain, e4.combo),
        "vs_recalibrated_gmp": _paired_mae_gain(e4.actual, e4.recal, e4.combo),
        "model_alone_vs_raw_gmp": _paired_mae_gain(e4.actual, e4.gmp_implied_gain, e4.model_gain),
        "weights_by_year": e4.groupby("year")[["w_gmp", "w_model"]].first().round(3).to_dict(orient="index"),
        "test_years": sorted(e4.year.unique().tolist()),
    }
    return out


if __name__ == "__main__":
    res = run()
    (REP / "gmp_beat.json").write_text(json.dumps(res, indent=2, default=str))
    print(json.dumps(res, indent=2, default=str))
