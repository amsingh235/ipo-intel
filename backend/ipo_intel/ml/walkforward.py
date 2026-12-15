"""Expanding-window walk-forward backtest.

For each test year Y:
  test  = IPOs whose subscription closed in Y
  train = IPOs whose *listing date* is before the earliest test cut-off (no outcome leakage)
  inner = the most recent training years (>= MIN_INNER IPOs) held out *inside* the training window,
          used only to (a) rank models for the ensemble and (b) collect time-respecting residuals
          for predictive intervals / probabilities. Then every model is refit on the full window.
No test-fold information is used for any choice. Models are frozen for the whole test year
(production would refresh monthly, so these results are slightly pessimistic).
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.base import clone

from ..features import FeatureSet
from .models import baselines, direct_classifier, ml_models

warnings.filterwarnings("ignore")

THRESHOLDS = {"gain_gt_0": 0.0, "gain_gt_10": 0.10, "gain_gt_20": 0.20, "gain_gt_30": 0.30}
MIN_INNER = 40
CHAMPION = "ens_top3_inner"


@dataclass
class BacktestResult:
    stage: str
    target: str
    points: pd.DataFrame            # ipo_id, year, model, pred_log, y_log, ref_log
    probs: pd.DataFrame             # ipo_id, year, method, event, prob, outcome
    intervals: pd.DataFrame         # ipo_id, year, method, lo_log, hi_log, y_log
    folds: pd.DataFrame             # per-year bookkeeping
    inner_scores: pd.DataFrame      # per-year inner-validation MAE by model
    notes: list[str] = field(default_factory=list)


def _inner_split(meta: pd.DataFrame, train: pd.Series) -> tuple[pd.Series, pd.Series]:
    years = sorted(meta.loc[train, "year"].unique())
    chosen, n = [], 0
    for yr in reversed(years):
        chosen.append(yr)
        n += int((train & (meta["year"] == yr)).sum())
        if n >= MIN_INNER:
            break
    val = train & meta["year"].isin(chosen)
    cut = meta.loc[val, "cutoff"].min()
    tr = train & (meta["listing_date"] < cut)
    return tr, val


def split_masks(meta: pd.DataFrame, valid: pd.Series, year: int) -> tuple[pd.Series, pd.Series]:
    """Outer split. Invariant (tested): every training IPO listed before every test cut-off."""
    test = valid & (meta["year"] == year)
    if not test.any():
        return test, test
    train = valid & (meta["listing_date"] < meta.loc[test, "cutoff"].min())
    return train, test


def _fit_predict(models: dict, Xtr, ytr, Xte) -> dict[str, np.ndarray]:
    out = {}
    for name, m in models.items():
        mm = clone(m) if hasattr(m, "get_params") else m
        mm.fit(Xtr, ytr)
        out[name] = np.asarray(mm.predict(Xte), dtype=float)
    return out


def run(fs: FeatureSet, test_years=range(2015, 2024), target: str = "open",
        exclude_ids: set[str] | None = None) -> BacktestResult:
    X, meta = fs.X, fs.meta
    y = fs.y if target == "open" else meta["y_close_log"]
    valid = y.notna() & np.isfinite(y)
    if exclude_ids:
        valid &= ~X.index.isin(list(exclude_ids))

    P, PR, IV, F, IS = [], [], [], [], []
    for yr in test_years:
        train, test = split_masks(meta, valid, yr)
        if test.sum() == 0:
            continue
        Xtr, ytr, Xte, yte = X[train], y[train], X[test], y[test]
        ids = X.index[test]

        # ---- inner validation: rank ML models + residuals for the champion ensemble
        itr, ival = _inner_split(meta, train)
        inner_pred = _fit_predict(ml_models(), X[itr], y[itr], X[ival])
        inner_mae = {k: float(np.mean(np.abs(np.expm1(v) - np.expm1(y[ival])))) for k, v in inner_pred.items()}
        top3 = sorted(inner_mae, key=inner_mae.get)[:3]
        resid = (y[ival].to_numpy() - np.mean([inner_pred[k] for k in top3], axis=0))
        IS.append({"year": yr, **inner_mae})

        # ---- full-window fits
        preds = _fit_predict(ml_models(), Xtr, ytr, Xte)
        preds["ens_mean_all"] = np.mean([preds[k] for k in ml_models()], axis=0)
        preds[CHAMPION] = np.mean([preds[k] for k in top3], axis=0)
        preds.update(_fit_predict(baselines(fs.stage), Xtr, ytr, Xte))
        ref = preds["base_mean"]
        for name, p in preds.items():
            P.append(pd.DataFrame({"ipo_id": ids, "year": yr, "model": name, "pred_log": p,
                                   "y_log": yte.to_numpy(), "ref_log": ref}))

        # ---- probabilities and intervals
        champ = preds[CHAMPION]
        dist_champ = champ[:, None] + resid[None, :]                  # predictive sample per IPO
        dist_clim = np.broadcast_to(ytr.to_numpy()[None, :], (len(ids), len(ytr)))
        clf = direct_classifier().fit(Xtr, (ytr > 0).astype(int))
        p_logit = clf.predict_proba(Xte)[:, 1]
        for ev, thr in THRESHOLDS.items():
            lt = np.log1p(thr)
            outcome = (yte.to_numpy() > lt).astype(float)
            for method, prob in (("champion_conformal", (dist_champ > lt).mean(1)),
                                 ("climatology", (dist_clim > lt).mean(1))):
                PR.append(pd.DataFrame({"ipo_id": ids, "year": yr, "method": method, "event": ev,
                                        "prob": prob, "outcome": outcome}))
            if ev == "gain_gt_0":
                PR.append(pd.DataFrame({"ipo_id": ids, "year": yr, "method": "logit_direct", "event": ev,
                                        "prob": p_logit, "outcome": outcome}))
        for method, lo, hi in (("champion_conformal", champ + np.quantile(resid, 0.1), champ + np.quantile(resid, 0.9)),
                               ("climatology", np.full(len(ids), np.quantile(ytr, 0.1)), np.full(len(ids), np.quantile(ytr, 0.9)))):
            IV.append(pd.DataFrame({"ipo_id": ids, "year": yr, "method": method, "lo_log": lo, "hi_log": hi,
                                    "y_log": yte.to_numpy()}))
        F.append({"year": yr, "n_train": int(train.sum()), "n_test": int(test.sum()),
                  "n_inner_train": int(itr.sum()), "n_inner_val": int(ival.sum()),
                  "inner_val_years": sorted(meta.loc[ival, "year"].unique().tolist()), "top3": top3})

    return BacktestResult(stage=fs.stage, target=target, points=pd.concat(P, ignore_index=True),
                          probs=pd.concat(PR, ignore_index=True), intervals=pd.concat(IV, ignore_index=True),
                          folds=pd.DataFrame(F), inner_scores=pd.DataFrame(IS))
