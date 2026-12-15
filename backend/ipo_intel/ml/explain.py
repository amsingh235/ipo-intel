"""Global explanations. SHAP on a model fit to all labelled data describes what the model uses;
it is not evidence that a feature *causes* listing gains."""
from __future__ import annotations

import numpy as np
import pandas as pd
import shap
from lightgbm import LGBMRegressor

from ..features import FeatureSet
from .models import SEED


def shap_importance(fs: FeatureSet, top: int = 15) -> pd.DataFrame:
    m = fs.y.notna() & np.isfinite(fs.y)
    X, y = fs.X[m], fs.y[m]
    model = LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=8, min_child_samples=15, subsample=0.8,
                          subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, random_state=SEED, verbose=-1).fit(X, y)
    sv = shap.TreeExplainer(model).shap_values(X)
    imp = pd.DataFrame({"feature": X.columns, "mean_abs_shap": np.abs(sv).mean(0),
                        # sign of association: correlation between feature value and its SHAP contribution
                        "direction": [np.sign(np.corrcoef(X[c].fillna(X[c].median()), sv[:, i])[0, 1])
                                      if X[c].nunique() > 1 else 0 for i, c in enumerate(X.columns)]})
    imp["direction"] = imp["direction"].map({1.0: "+", -1.0: "-"}).fillna("0")
    return imp.sort_values("mean_abs_shap", ascending=False).head(top).round(4).reset_index(drop=True)
