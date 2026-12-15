"""Model zoo. Hyper-parameters are deliberately conservative for ~400 samples and are fixed
(not tuned on test folds). Tuning, when added, must happen inside the training window only."""
from __future__ import annotations

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor
from lightgbm import LGBMRegressor
from sklearn.ensemble import ExtraTreesRegressor, HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression, LogisticRegression, RidgeCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBRegressor

SEED = 7


def _imputed(est):
    return make_pipeline(SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True), est)


def ml_models() -> dict[str, object]:
    return {
        "ridge": _imputed(make_pipeline(StandardScaler(), RidgeCV(alphas=np.logspace(-2, 3, 20)))),
        "random_forest": _imputed(RandomForestRegressor(n_estimators=400, min_samples_leaf=5, max_features=0.5,
                                                        random_state=SEED, n_jobs=-1)),
        "extra_trees": _imputed(ExtraTreesRegressor(n_estimators=400, min_samples_leaf=5, max_features=0.5,
                                                    random_state=SEED, n_jobs=-1)),
        "hist_gb": HistGradientBoostingRegressor(max_depth=3, learning_rate=0.04, max_iter=250, min_samples_leaf=15,
                                                 l2_regularization=1.0, random_state=SEED),
        "lightgbm": LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=8, min_child_samples=15,
                                  subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0,
                                  random_state=SEED, verbose=-1),
        "xgboost": XGBRegressor(n_estimators=300, max_depth=3, learning_rate=0.03, subsample=0.8,
                                colsample_bytree=0.8, min_child_weight=5, reg_lambda=1.0, random_state=SEED,
                                n_jobs=4),
        "catboost": CatBoostRegressor(iterations=500, depth=4, learning_rate=0.03, l2_leaf_reg=3.0,
                                      random_seed=SEED, verbose=0, thread_count=4, allow_writing_files=False),
    }


class Baseline:
    """Simple, hard-to-beat references. `kind`:
    zero      -> predict 0 (listing at issue price)
    mean      -> training-window mean log return (climatology)
    momentum  -> mean listing return of IPOs listed in the 90 days before the cut-off
    sub_ols   -> OLS on log(1 + final total subscription)   [Stage B only]
    """

    def __init__(self, kind: str):
        self.kind = kind

    def fit(self, X: pd.DataFrame, y: pd.Series):
        self.mean_ = float(y.mean())
        if self.kind == "sub_ols":
            m = X["log1p_sub_total_final"].notna()
            self.ols_ = LinearRegression().fit(X.loc[m, ["log1p_sub_total_final"]], y[m])
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        n = len(X)
        if self.kind == "zero":
            return np.zeros(n)
        if self.kind == "mean":
            return np.full(n, self.mean_)
        if self.kind == "momentum":
            g = X["recent_ipo_mean_gain_90d"]
            return np.log1p(g.clip(lower=-0.9)).fillna(self.mean_).to_numpy()
        if self.kind == "sub_ols":
            x = X[["log1p_sub_total_final"]]
            p = np.full(n, self.mean_)
            m = x["log1p_sub_total_final"].notna().to_numpy()
            if m.any():
                p[m] = self.ols_.predict(x[m])
            return p
        raise ValueError(self.kind)


def baselines(stage: str) -> dict[str, Baseline]:
    b = {f"base_{k}": Baseline(k) for k in ("zero", "mean", "momentum")}
    if stage == "B":
        b["base_sub_ols"] = Baseline("sub_ols")
    return b


def direct_classifier():
    """P(listing gain > 0) straight from features, for comparison with the distributional route."""
    return _imputed(make_pipeline(StandardScaler(), LogisticRegression(C=0.3, max_iter=2000)))
