"""ML v2 study + production fit.  python -m ipo_intel.ml.train [--db-url URL] [--quick]

Stage A  pre-subscription : does any model beat climatology (CRPS + Brier, CI)?  If not -> base rates.
Stage B  post-subscription: live-feasible ('lean') ensemble with online normalised conformal CPD;
                            ablations: unnormalised (M1-like), recency-weighted, full M1 features,
                            sub-only OLS, Mondrian-by-regime.
Stage L  listing eve      : GMP-anchored CPD (scale grows with |GMP|); error-correction challenger with
                            a pre-declared gate; 2026 IPO Scouter holdout never used for fitting.

Writes data/models/<model_id>/{model.joblib, cpd.json, card.md, metrics.json} and
data/reports/ml_v2.json (the /api/models/performance payload). Gates are declared in GATES below
*before* results are seen and are applied mechanically.
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import date, datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import HuberRegressor

from .. import features
from ..config import settings
from . import regime as regime_mod
from .conformal import CPD
from .datasets import ISC_ATTRIBUTION, LEAN_B, gmp_history, gmp_holdout_2026, load_tables
from .models import Baseline, ml_models
from .online import (CPDConfig, climatology_cpd, coverage_table, crps_skill, forward_points, full_report,
                     online_cpd, point_table, probability_table)

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
REPORTS = ROOT / "data" / "reports"
ENS = ["ridge", "lightgbm", "catboost", "extra_trees"]
FWD_YEARS = range(2011, 2024)
EVAL_YEARS = list(range(2015, 2024))

GATES = {
    "A_model": "Stage-A model is shown only if CRPS skill vs climatology has CI95 lower bound > 0 AND "
               "Brier skill for gain>0 has CI95 lower bound > 0 (online walk-forward 2015-2023).",
    "B_serve": "Stage-B lean model is served only if Brier skill for gain>0 vs climatology has CI95 lower "
               "bound > 0 AND pooled 80% interval coverage is within [0.75, 0.85].",
    "B_regime": "Regime conditioning (Mondrian CPD) is adopted only if it improves mean Brier over the four "
                "events AND CRPS vs the pooled CPD with paired-bootstrap CI95 lower bound > 0.",
    "L_ec": "The GMP error-correction model replaces raw-GMP anchoring only if its paired MAE gain vs the "
            "raw-GMP CPD median has CI95 lower bound > 0 AND is positive in at least 2 test years.",
    "L_serve": "Stage-L GMP distribution is served only if pooled 80% coverage on 2022-2024 is within [0.70, 0.90].",
}


def _models(names=ENS) -> dict:
    zoo = ml_models()
    return {k: zoo[k] for k in names}


def _subset(pts: pd.DataFrame, model: str) -> pd.DataFrame:
    return pts[pts["model"] == model].reset_index(drop=True)


def _brier_mean(d: pd.DataFrame) -> np.ndarray:
    """Per-IPO mean Brier across the four threshold events (for paired comparisons)."""
    from .online import THRESHOLDS
    s = np.zeros(len(d))
    for ev, thr in THRESHOLDS.items():
        o = (d["y"] > np.log1p(thr)).astype(float).to_numpy()
        s += (d[f"p_{ev}"].to_numpy() - o) ** 2
    return s / len(THRESHOLDS)


def _paired(a: np.ndarray, b: np.ndarray) -> dict:
    """mean(b - a) with bootstrap CI; positive => 'a' is better (lower loss)."""
    from .online import _boot_ci
    d = b - a
    lo, hi = _boot_ci(lambda i: d[i].mean(), len(d))
    return {"n": int(len(d)), "mean_improvement": round(float(d.mean()), 5), "ci95": [round(lo, 5), round(hi, 5)]}


# ============================================================================ Stage B
def stage_b(t: dict, quick: bool) -> tuple[dict, dict]:
    fs = features.build(t, "B")
    X, y, meta = fs.X, fs.y, fs.meta
    z = X["log1p_sub_total_final"]
    models = _models(["ridge", "lightgbm"] if quick else ENS)
    names = list(models)
    t0 = time.time()
    lean = forward_points(X[LEAN_B], y, meta, models, FWD_YEARS, ensembles={"lean_ens": names})
    full = forward_points(X, y, meta, models, FWD_YEARS, ensembles={"full_ens": names})
    sub = forward_points(X, y, meta, {"sub_ols": Baseline("sub_ols")}, FWD_YEARS)
    log.info("stage B forward points in %.0fs", time.time() - t0)

    clim = climatology_cpd(meta, y, _subset(lean, "lean_ens")[lambda d: d.year.isin(EVAL_YEARS)][["ipo_id", "year", "y"]])
    clim5 = climatology_cpd(meta, y, _subset(lean, "lean_ens")[lambda d: d.year.isin(EVAL_YEARS)][["ipo_id", "year", "y"]],
                            window_years=5, name="climatology_5y")
    cfg_norm = CPDConfig("normalised")
    runs = {
        "lean_ens|normalised": online_cpd(_subset(lean, "lean_ens"), z, EVAL_YEARS, cfg_norm),
        "lean_ens|unnormalised": online_cpd(_subset(lean, "lean_ens"), None, EVAL_YEARS, CPDConfig("unnormalised", normalise=False)),
        "lean_ens|normalised_recency": online_cpd(_subset(lean, "lean_ens"), z, EVAL_YEARS, CPDConfig("recency", weighted=True)),
        "full_ens|normalised": online_cpd(_subset(full, "full_ens"), z, EVAL_YEARS, cfg_norm),
        "sub_ols|normalised": online_cpd(_subset(sub, "sub_ols"), z, EVAL_YEARS, cfg_norm),
    }
    reg = regime_mod.classify(X)
    runs["lean_ens|mondrian_regime"] = online_cpd(_subset(lean, "lean_ens"), z, EVAL_YEARS, cfg_norm, group=reg)

    ref = runs["sub_ols|normalised"]
    out = {"n_ipos": int(y.notna().sum()), "features_lean": LEAN_B, "eval_years": EVAL_YEARS,
           "methods": {k: full_report(v, clim, ref) for k, v in runs.items()},
           "climatology_5y_vs_all": crps_skill(clim5, clim)}
    # regime: descriptive + Mondrian test
    base = runs["lean_ens|normalised"].sort_values("ipo_id").reset_index(drop=True)
    mond = runs["lean_ens|mondrian_regime"].sort_values("ipo_id").reset_index(drop=True)
    assert (base["ipo_id"].to_numpy() == mond["ipo_id"].to_numpy()).all()
    brier_test = _paired(_brier_mean(mond), _brier_mean(base))
    crps_test = _paired(mond["crps"].to_numpy(), base["crps"].to_numpy())
    regime_adopted = brier_test["ci95"][0] > 0 and crps_test["ci95"][0] > 0
    cov_by_regime = {}
    bb = base.merge(reg.rename("regime"), left_on="ipo_id", right_index=True)
    for r_, g in bb.groupby("regime"):
        cov_by_regime[r_] = {"n": int(len(g)), "coverage80": round(float(((g.y >= g.lo80) & (g.y <= g.hi80)).mean()), 3)}
    out["regime"] = {"rule_version": regime_mod.RULE_VERSION, "describe": regime_mod.describe(reg, y),
                     "coverage80_by_regime_pooled_cpd": cov_by_regime,
                     "mondrian_vs_pooled": {"brier": brier_test, "crps": crps_test}, "adopted": regime_adopted,
                     "gate": GATES["B_regime"]}

    rep = out["methods"]["lean_ens|normalised"]
    p0 = next(r for r in rep["probabilities"] if r["event"] == "gain_gt_0")
    cov80 = next(c for c in rep["coverage"] if c["nominal"] == 0.8)["empirical"]
    passed = p0["brier_skill_ci95"][0] > 0 and 0.75 <= cov80 <= 0.85
    out["gate"] = {"rule": GATES["B_serve"], "passed": bool(passed),
                   "criteria": [{"name": "brier_skill_gain_gt_0_ci_low", "value": p0["brier_skill_ci95"][0], "threshold": "> 0",
                                 "passed": p0["brier_skill_ci95"][0] > 0},
                                {"name": "coverage80", "value": cov80, "threshold": "[0.75, 0.85]", "passed": 0.75 <= cov80 <= 0.85}]}
    out["per_ipo"] = runs["lean_ens|normalised"].assign(model="lean_ens").to_dict(orient="records")

    # ---- production fit: all IPOs with outcomes; CPD on ALL forward residuals (2011-2023)
    valid = y.notna() & np.isfinite(y)
    fitted = {k: m_.fit(X.loc[valid, LEAN_B], y[valid]) for k, m_ in _models(names).items()}
    lp = _subset(lean, "lean_ens")
    cpd = CPD.fit((lp["y"] - lp["pred"]).to_numpy(), z.reindex(lp["ipo_id"]).to_numpy(), normalise=True,
                  meta={"calibration": "forward residuals 2011-2023, lean_ens", "z": "log1p_sub_total_final"})
    shap_bg = X.loc[valid, LEAN_B]
    from sklearn.linear_model import LinearRegression
    ms = valid & X["log1p_sub_total_final"].notna()
    ols = LinearRegression().fit(X.loc[ms, ["log1p_sub_total_final"]], y[ms])
    oos = runs["lean_ens|normalised"].merge(meta[["listing_date", "cutoff"]], left_on="ipo_id", right_index=True)
    artifact = {"members": fitted, "features": LEAN_B, "cpd": cpd, "train_n": int(valid.sum()),
                "sub_ols": {"intercept": float(ols.intercept_), "slope": float(ols.coef_[0])},
                "oos": oos, "eval_years": EVAL_YEARS,
                "train_start": meta.loc[valid, "listing_date"].min().date(), "train_end": meta.loc[valid, "listing_date"].max().date(),
                "background": shap_bg.sample(min(100, len(shap_bg)), random_state=3)}
    return out, artifact


# ============================================================================ Stage A
def stage_a(t: dict, quick: bool) -> tuple[dict, dict]:
    fs = features.build(t, "A")
    X, y, meta = fs.X, fs.y, fs.meta
    models = _models(["ridge", "lightgbm"] if quick else ENS)
    pts = forward_points(X, y, meta, models, FWD_YEARS, ensembles={"a_ens": list(models)})
    a = online_cpd(_subset(pts, "a_ens"), None, EVAL_YEARS, CPDConfig("conformal"))
    ids = a[["ipo_id", "year", "y"]]
    clim = climatology_cpd(meta, y, ids)
    clim5 = climatology_cpd(meta, y, ids, window_years=5, name="climatology_5y")
    rep = full_report(a, clim)
    p0 = next(r for r in rep["probabilities"] if r["event"] == "gain_gt_0")
    passed = rep["crps"]["crps_skill_ci95"][0] > 0 and p0["brier_skill_ci95"][0] > 0
    c5 = crps_skill(clim5, clim)
    out = {"model_vs_climatology": rep, "climatology_all": {"coverage": coverage_table(clim)},
           "climatology_5y": {"coverage": coverage_table(clim5)},
           "climatology_5y_vs_all": c5,
           "base_rate_window": {
               "chosen": "5y" if c5["crps_skill_ci95"][0] > 0 else "all",
               "rule": "Use the trailing-5-year base-rate window only if it beats all-history climatology on CRPS "
                       "with CI95 lower bound > 0 (walk-forward 2015-2023). Two candidates only; reported as a "
                       "data-driven choice, re-checked on every retrain."},
           "climatology_5y_probabilities": probability_table(clim5, clim),
           "gate": {"rule": GATES["A_model"], "passed": bool(passed),
                    "criteria": [{"name": "crps_skill_ci_low", "value": rep["crps"]["crps_skill_ci95"][0], "threshold": "> 0",
                                  "passed": rep["crps"]["crps_skill_ci95"][0] > 0},
                                 {"name": "brier_skill_gain_gt_0_ci_low", "value": p0["brier_skill_ci95"][0], "threshold": "> 0",
                                  "passed": p0["brier_skill_ci95"][0] > 0}]}}
    # ---- production artefact: climatology history + analog index (descriptive)
    valid = y.notna() & np.isfinite(y)
    hist = pd.DataFrame({"ipo_id": X.index[valid], "y": y[valid].to_numpy(),
                         "listing_date": meta.loc[valid, "listing_date"].to_numpy(),
                         "company_name": meta.loc[valid, "company_name"].to_numpy(),
                         "year": meta.loc[valid, "year"].to_numpy(),
                         "sector": meta.loc[valid, "sector"].to_numpy()})
    an_cols = ["log_issue_size_cr", "ofs_fraction", "price_band_width", "log_issue_price"]
    idx = X.loc[valid, an_cols].copy()
    artifact = {"history": hist, "window_years": 5 if out["base_rate_window"]["chosen"] == "5y" else None,
                "analog_features": an_cols, "analog_matrix": idx,
                "analog_mean": idx.mean(), "analog_std": idx.std().replace(0, 1)}
    return out, artifact


# ============================================================================ Stage L (GMP)
def stage_l(issue: pd.DataFrame, b_per_ipo: pd.DataFrame) -> tuple[dict, dict]:
    g = gmp_history(issue)
    z = g.set_index("gid")["z"]
    pts_raw = pd.DataFrame({"ipo_id": g["gid"], "year": g["year"], "pred": g["p"], "y": g["y"],
                            "cutoff": g["cutoff"], "listing_date": g["listing_date"]})
    years_l = [2022, 2023, 2024]
    raw = online_cpd(pts_raw, z, years_l, CPDConfig("gmp_raw_normalised", min_cal=50))
    raw_un = online_cpd(pts_raw, None, years_l, CPDConfig("gmp_raw_unnormalised", normalise=False, min_cal=50))

    # climatology inside the GMP sample (same population)
    meta_g = g.set_index("gid")[["listing_date", "cutoff"]]
    clim = climatology_cpd(meta_g, g.set_index("gid")["y"], raw[["ipo_id", "year", "y"]])

    # ---- error-correction challenger, forward by year
    ec_rows = []
    for yr in years_l:
        te = g[g["year"] == yr]
        tr = g[g["listing_date"] < te["cutoff"].min()]
        Xtr = np.column_stack([tr.p, tr.p ** 2, tr.log1p_sub])
        hub = HuberRegressor(alpha=1e-3, max_iter=500).fit(Xtr, tr.y - tr.p)
        Xte = np.column_stack([te.p, te.p ** 2, te.log1p_sub])
        ec_rows.append(pd.DataFrame({"ipo_id": te.gid, "year": yr, "pred": te.p + hub.predict(Xte), "y": te.y}))
    ec = pd.concat(ec_rows)
    m = ec.merge(raw[["ipo_id", "q50", "year"]], on=["ipo_id", "year"])
    e_ec = np.abs(np.expm1(m.pred) - np.expm1(m.y)).to_numpy()
    e_raw = np.abs(np.expm1(m.q50) - np.expm1(m.y)).to_numpy()
    by_year = {int(yr): round(float((e_raw[m.year == yr] - e_ec[m.year == yr]).mean()), 4) for yr in years_l}
    ec_test = _paired(e_ec, e_raw)
    ec_passed = ec_test["ci95"][0] > 0 and sum(v > 0 for v in by_year.values()) >= 2

    rep = full_report(raw, clim)
    cov80 = next(c for c in rep["coverage"] if c["nominal"] == 0.8)["empirical"]
    serve_ok = 0.70 <= cov80 <= 0.90
    raw_point_mae = float(np.mean(np.abs(np.expm1(raw.pred) - np.expm1(raw.y))))

    # ---- Stage L vs Stage B on the same IPOs (does GMP add information beyond our model?)
    b = pd.DataFrame(b_per_ipo).set_index("ipo_id")
    link = g.dropna(subset=["ipo_id"]).set_index("gid")["ipo_id"]
    lr = raw[raw["ipo_id"].isin(link.index)].copy()
    lr["gh"] = link.reindex(lr["ipo_id"]).to_numpy()
    lr = lr[lr["gh"].isin(b.index)].reset_index(drop=True)
    l_vs_b = None
    if len(lr) >= 20:
        bb = b.loc[lr["gh"]].reset_index(drop=True).assign(y=lr["y"].to_numpy())   # same outcome for both
        l_vs_b = {"n": int(len(lr)), "years": sorted(int(v) for v in lr["year"].unique()),
                  "brier_mean_L": round(float(_brier_mean(lr).mean()), 4),
                  "brier_mean_B": round(float(_brier_mean(bb).mean()), 4),
                  "brier_L_better_than_B": _paired(_brier_mean(lr), _brier_mean(bb)),
                  "mae_median_L": round(float(np.mean(np.abs(np.expm1(lr.q50) - np.expm1(lr.y)))), 4),
                  "mae_median_B": round(float(np.mean(np.abs(np.expm1(bb.q50) - np.expm1(bb.y)))), 4)}

    # ---- production CPD on ALL Ghosh GMP rows; 2026 holdout scored with it (never fitted on)
    cpd = CPD.fit((g.y - g.p).to_numpy(), g.z.to_numpy(), normalise=True,
                  meta={"calibration": f"raw GMP errors, {len(g)} mainboard IPOs listed "
                                       f"{g.listing_date.min().date()}..{g.listing_date.max().date()}",
                        "z": "|log(1+GMP-implied gain)|", "tracker": "investorgain (via Ghosh 2024)"})
    hold = gmp_holdout_2026()
    holdout = {}
    for seg, h in hold.groupby("segment") if len(hold) else []:
        rows = []
        for r in h.itertuples(index=False):
            lo, hi = cpd.interval(r.p, r.z, 0.8)
            rows.append({"name": r.ipo_name, "p": r.p, "y": r.y, "q50": cpd.quantile(r.p, r.z, 0.5), "lo80": lo, "hi80": hi,
                         "p_gt0": cpd.prob_gt(r.p, r.z, 0.0), "stale_days": r.stale_days})
        d = pd.DataFrame(rows)
        o = (d.y > 0).astype(float)
        holdout[seg] = {
            "n": int(len(d)), "coverage80": round(float(((d.y >= d.lo80) & (d.y <= d.hi80)).mean()), 3),
            "mae_raw_gmp": round(float(np.mean(np.abs(np.expm1(d.p) - np.expm1(d.y)))), 4),
            "mae_calibrated_median": round(float(np.mean(np.abs(np.expm1(d.q50) - np.expm1(d.y)))), 4),
            "brier_gain_gt_0": round(float(np.mean((d.p_gt0 - o) ** 2)), 4),
            "median_stale_days": float(d.stale_days.median()),
            "in_domain": seg == "mainboard",
            "rows": d.round(4).to_dict(orient="records")}
    out = {"n_history": int(len(g)), "years": g.year.value_counts().sort_index().to_dict(),
           "online_eval_years": years_l, "raw_gmp": rep, "raw_gmp_unnormalised": full_report(raw_un, clim),
           "raw_gmp_point_mae": round(raw_point_mae, 4),
           "error_correction": {"test": ec_test, "mae_gain_by_year": by_year, "passed": bool(ec_passed), "rule": GATES["L_ec"]},
           "l_vs_b_same_ipos": l_vs_b,
           "holdout_2026_iposcouter": {"attribution": ISC_ATTRIBUTION, "segments": holdout,
                                       "note": "Scored with the production CPD fitted on 2020-2024 only. SME is out of domain "
                                               "(model calibrated on mainboard); shown for transparency, not used for gating."},
           "gate": {"rule": GATES["L_serve"], "passed": bool(serve_ok),
                    "criteria": [{"name": "coverage80_2022_2024", "value": cov80, "threshold": "[0.70, 0.90]", "passed": serve_ok}]},
           "known_limitations": [
               "Historical GMP timing is not recorded upstream (assumed last quote before listing); staleness is not calibrated.",
               "Single tracker in history: cross-tracker dispersion cannot be calibrated yet.",
               "GMP is an unofficial, unregulated quote (grade D)."]}
    oos_l = raw.merge(g[["gid", "ipo_id", "name", "nse_symbol", "listing_date"]].rename(columns={"ipo_id": "ghosh_id"}),
                      left_on="ipo_id", right_on="gid")
    artifact = {"cpd": cpd, "n": int(len(g)), "train_start": g.listing_date.min().date(), "train_end": g.listing_date.max().date(),
                "ec_passed": bool(ec_passed), "oos": oos_l,
                "track_record": {"n": int(len(raw)), "period": "online walk-forward 2022-2024",
                                 "coverage80": next(c for c in rep["coverage"] if c["nominal"] == 0.8)["empirical"],
                                 "mae_calibrated_median": rep["point"]["mae_median"], "mae_raw_gmp": round(raw_point_mae, 4),
                                 "holdout_2026_mainboard": {k: v for k, v in holdout.get("mainboard", {}).items() if k != "rows"}}}
    if ec_passed:
        Xall = np.column_stack([g.p, g.p ** 2, g.log1p_sub])
        artifact["ec_model"] = HuberRegressor(alpha=1e-3, max_iter=500).fit(Xall, g.y - g.p)
    return out, artifact


# ============================================================================ cards + registry
def _card(model_id: str, stage: str, purpose: str, gate: dict, metrics: dict, data: str, limits: list[str]) -> str:
    crit = "\n".join(f"| {c['name']} | {c['value']} | {c['threshold']} | {'pass' if c['passed'] else 'FAIL'} |"
                     for c in gate.get("criteria", []))
    lim = "\n".join(f"- {x}" for x in limits)
    return (f"# Model card: {model_id}\n\nStage **{stage}**. {purpose}\n\n## Gate\n{gate['rule']}\n\n"
            f"| criterion | value | threshold | result |\n|---|---|---|---|\n{crit}\n\n"
            f"**Role: {'champion' if gate['passed'] else 'failed_gate'}**\n\n## Data\n{data}\n\n"
            f"## Headline walk-forward metrics\n```json\n{json.dumps(metrics, indent=1, default=str)[:3000]}\n```\n\n"
            f"## Limitations\n{lim}\n\nResearch use only; not investment advice.\n")


def _headline(rep: dict) -> dict:
    p = {r["event"]: {"brier_skill": r["brier_skill"], "ci95": r["brier_skill_ci95"], "ece": r["ece"]} for r in rep["probabilities"]}
    c = {str(r["nominal"]): r["empirical"] for r in rep["coverage"]}
    return {"coverage": c, "probabilities": p, "crps": rep["crps"], "point": {k: v for k, v in rep["point"].items() if k != "by_year_mae_median"}}


def _dashboard_headline(stage: str, results: dict) -> dict:
    """Keys read by /api/dashboard model_summary: headline_metric, value, baseline_value."""
    if stage == "B":
        p0 = next(r for r in results["stage_B"]["methods"]["lean_ens|normalised"]["probabilities"] if r["event"] == "gain_gt_0")
        return {"headline_metric": "brier_skill_gain_gt_0_vs_climatology", "value": p0["brier_skill"], "baseline_value": 0.0}
    if stage == "A":
        c = results["stage_A"]["climatology_5y_vs_all"]
        return {"headline_metric": "crps_skill_5y_base_rates_vs_all_history", "value": c["crps_skill"], "baseline_value": 0.0}
    r = results["stage_L"]
    return {"headline_metric": "mae_calibrated_gmp_median", "value": r["raw_gmp"]["point"]["mae_median"],
            "baseline_value": r["raw_gmp_point_mae"]}


def save(results: dict, arts: dict, db_url: str | None) -> list[dict]:
    root = settings().artifacts_dir
    root.mkdir(parents=True, exist_ok=True)
    data_g = "Ghosh et al. 2024 Indian IPO dataset (Hugging Face sohomghosh/Indian_IPO_datasets, CC BY-NC-SA 4.0, third_party)."
    specs = [
        ("listing_gain_B_lean_v2", "B", "Post-subscription listing-gain distribution from issue terms + final subscription.",
         results["stage_B"]["gate"], _headline(results["stage_B"]["methods"]["lean_ens|normalised"]), data_g,
         ["Final category-wise (QIB/NII/retail) subscription is not in the training data.",
          "No live market feed (D1 pending): market features excluded from the served model.",
          "Trained on 2009-2023 listings; regime shifts after 2023 are not represented."], arts["B"]),
        ("listing_gain_A_baserates_v2", "A", "Pre-subscription: climatology base rates + analogues (no point forecast).",
         {"rule": "Base rates are always available (no gate); ML model gate: " + GATES["A_model"],
          "passed": True, "criteria": results["stage_A"]["gate"]["criteria"]},
         {"model_gate_passed": results["stage_A"]["gate"]["passed"]}, data_g,
         ["Base rates describe past IPOs; they are not a forecast for this IPO."], arts["A"]),
        ("listing_gain_L_gmp_v2", "L", "Listing-eve distribution anchored on the UNOFFICIAL grey-market premium, calibrated on its historical errors.",
         results["stage_L"]["gate"], _headline(results["stage_L"]["raw_gmp"]),
         "Investorgain GMP via Ghosh et al. 2024 (unverified, grade D); holdout: " + ISC_ATTRIBUTION,
         results["stage_L"]["known_limitations"], arts["L"]),
    ]
    rows = []
    for model_id, stage, purpose, gate, metrics, data, limits, art in specs:
        d = root / model_id
        d.mkdir(exist_ok=True)
        joblib.dump(art, d / "model.joblib")
        card = _card(model_id, stage, purpose, gate, metrics, data, limits)
        (d / "card.md").write_text(card)
        (d / "metrics.json").write_text(json.dumps({"gate": gate, "metrics": metrics}, indent=1, default=str))
        head = _dashboard_headline(stage, results)
        rows.append({"model_id": model_id, "task": "listing_gain", "stage": stage,
                     "role": "champion" if gate["passed"] else "failed_gate", "artifact_path": str(d),
                     "metrics": {"gate": gate, **head, **metrics}, "card_markdown": card,
                     "train_start": art.get("train_start"), "train_end": art.get("train_end"),
                     "feature_names": art.get("features", [])})
    if db_url:
        register(rows, db_url)
    return rows


def register(rows: list[dict], db_url: str) -> None:
    from ..db import session_scope
    from ..db.models import ModelVersion
    with session_scope(db_url) as s:
        for r in rows:
            mv = s.get(ModelVersion, r["model_id"]) or ModelVersion(model_id=r["model_id"])
            for k, v in r.items():
                setattr(mv, k, v)
            mv.trained_at = datetime.now(timezone.utc)
            s.merge(mv)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", default=None, help="register ModelVersion rows in this DB")
    ap.add_argument("--quick", action="store_true", help="2-model ensemble (for tests/dev)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    t0 = time.time()
    t = load_tables()
    res_b, art_b = stage_b(t, a.quick)
    res_a, art_a = stage_a(t, a.quick)
    res_l, art_l = stage_l(t["ipo_issue"], res_b.pop("per_ipo"))
    results = {"generated_at": datetime.now(timezone.utc).isoformat(), "gates": GATES,
               "stage_A": res_a, "stage_B": res_b, "stage_L": res_l, "runtime_s": round(time.time() - t0, 1)}
    rows = save(results, {"A": art_a, "B": art_b, "L": art_l}, a.db_url)
    results["models"] = [{k: v for k, v in r.items() if k not in ("card_markdown", "metrics")} for r in rows]
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "ml_v2.json").write_text(json.dumps(results, indent=1, default=str))
    log.info("done in %.0fs -> %s", time.time() - t0, REPORTS / "ml_v2.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
