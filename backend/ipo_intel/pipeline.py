"""Milestone-1 pipeline: ingest -> validate -> base rates -> features -> walk-forward -> report.

    python -m ipo_intel.pipeline            (from backend/, with the venv active)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import features, validate
from .analysis.base_rates import listing_day_base_rates
from .analysis.gmp import gmp_benchmark
from .ingest import ghosh2024
from .ml import evaluate, walkforward
from .ml.explain import shap_importance
from .provenance import SourceRegistry

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "ghosh2024"
PROCESSED = ROOT / "data" / "processed"
REPORTS = ROOT / "data" / "reports"
KEY_MODELS = ["ens_top3_inner", "ens_mean_all", "catboost", "ridge", "base_mean", "base_momentum", "base_sub_ols"]


def md(df: pd.DataFrame) -> str:
    return df.to_markdown(index=False, floatfmt=".3f") if hasattr(df, "to_markdown") else df.to_string(index=False)


def main() -> int:
    t0 = time.time()
    registry = SourceRegistry(PROCESSED / "source_registry.jsonl")
    tables = ghosh2024.run(RAW, PROCESSED, registry)
    flags, dq = validate.run_checks(tables)
    validate.write(flags, dq, REPORTS)
    suspect = set(flags.loc[flags.open_equals_issue_price, "ipo_id"])

    results: dict = {"data_quality": dq}
    results["base_rates_all"] = listing_day_base_rates(tables["ipo_listing"], tables["ipo_issue"])
    results["base_rates_excl_open_eq_issue"] = listing_day_base_rates(tables["ipo_listing"], tables["ipo_issue"], suspect)

    fsA, fsB = features.build(tables, "A"), features.build(tables, "B")
    runs = {
        "A_open": walkforward.run(fsA),
        "B_open": walkforward.run(fsB),
        "B_open_excl_suspect": walkforward.run(fsB, exclude_ids=suspect),
        "B_close": walkforward.run(fsB, target="close"),
    }
    regime_hot = (fsB.X["recent_ipo_mean_gain_90d"] >= 0.15).map({True: "hot_primary_mkt", False: "cool_primary_mkt"})
    regime_vix = (fsB.X["vix_prev_day_close"] >= 18).map({True: "vix>=18", False: "vix<18"})

    tables_md = []
    for name, r in runs.items():
        pooled = evaluate.pooled_regression(r)
        results[f"backtest_{name}"] = {
            "summary": evaluate.summary(r),
            "pooled": pooled.round(4).to_dict(orient="records"),
            "probabilities": evaluate.probability_scores(r).to_dict(orient="records"),
            "interval_coverage": evaluate.interval_coverage(r).to_dict(orient="records"),
            "folds": r.folds.to_dict(orient="records"),
        }
        tables_md += [f"\n## Backtest {name}\n", "### Pooled out-of-sample (2015-2023)\n",
                      md(pooled[["model", "n", "mae", "rmse", "r2_oos_vs_mean", "spearman", "direction_acc",
                                 "top_quintile_mean_gain", "bottom_quintile_mean_gain"]]),
                      "\n### Probabilities\n", md(evaluate.probability_scores(r)),
                      "\n### 80% interval coverage\n", md(evaluate.interval_coverage(r))]
        if name in ("A_open", "B_open"):
            keys = [m for m in KEY_MODELS if m in set(r.points.model)]
            by_year = evaluate.by_year(r, keys)
            reg = pd.concat([evaluate.by_regime(r, regime_hot, keys), evaluate.by_regime(r, regime_vix, keys)])
            rel = evaluate.reliability(r)
            results[f"backtest_{name}"]["by_regime"] = reg.to_dict(orient="records")
            results[f"backtest_{name}"]["reliability_gain_gt_0"] = rel.to_dict(orient="records")
            results[f"backtest_{name}"]["inner_selection"] = r.folds[["year", "top3", "inner_val_years"]].to_dict(orient="records")
            tables_md += ["\n### By year (MAE / Spearman)\n", by_year.to_string(),
                          "\n### By regime\n", md(reg), "\n### Reliability P(gain>0), champion\n", md(rel),
                          "\n### Ensemble members chosen per year (inner validation)\n",
                          md(r.folds[["year", "n_train", "n_test", "top3"]])]
        r.points.to_parquet(REPORTS / f"oos_points_{name}.parquet", index=False)
        r.probs.to_parquet(REPORTS / f"oos_probs_{name}.parquet", index=False)

    for fs in (fsA, fsB):
        imp = shap_importance(fs)
        results[f"shap_stage_{fs.stage}"] = imp.to_dict(orient="records")
        tables_md += [f"\n## SHAP importance, stage {fs.stage} (LightGBM, all data; descriptive only)\n", md(imp)]

    champ_B = runs["B_open"].points.query("model == 'ens_top3_inner'")
    results["gmp_benchmark"] = gmp_benchmark(tables["gmp_observation"], tables["ipo_issue"], champ_B)
    results["feature_notes"] = {"A": fsA.feature_notes, "B": fsB.feature_notes}
    results["runtime_seconds"] = round(time.time() - t0, 1)

    (REPORTS / "m1_results.json").write_text(json.dumps(results, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o)))
    (REPORTS / "m1_tables.md").write_text("# M1 backtest tables (generated)\n" + "\n".join(tables_md))
    for k in ("A_open", "B_open", "B_open_excl_suspect", "B_close"):
        print(k, results[f"backtest_{k}"]["summary"])
    print("runtime", results["runtime_seconds"], "s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
