"""Online, normalised conformal predictive distributions (CPD).

Why this design (M1 showed 80% intervals covering only 75%):
  * Calibration residuals are *forward* (walk-forward) residuals: for a test cut-off c we use only
    residuals of IPOs that listed before c, each predicted by a model trained on IPOs that listed
    before *its own* cut-off. They therefore include the drift a deployed model actually suffers,
    unlike in-sample or random K-fold residuals (exchangeability does not hold across years).
  * Errors are heteroscedastic (hot issues miss by more), so scores are normalised by a scale
    model  s(z) = exp(a + b*z)  fitted on the same calibration residuals (z = log1p subscription
    or |GMP-implied log return|).  Positive by construction.
  * Finite-sample quantile correction: order statistic ceil((n+1)p) (upper) / floor((n+1)p) (lower).

Everything is in log-return space (y = log(open / issue)); convert with expm1 for display.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

EPS = 1e-3


@dataclass
class ScaleModel:
    a: float = 0.0
    b: float = 0.0
    use_z: bool = False

    def scale(self, z: np.ndarray | float | None) -> np.ndarray:
        if not self.use_z or z is None:
            return np.exp(np.full(np.shape(z) if z is not None else (), self.a, dtype=float))
        z = np.asarray(z, dtype=float)
        z = np.where(np.isfinite(z), z, 0.0)
        return np.exp(self.a + self.b * z)

    def to_dict(self) -> dict:
        return {"a": self.a, "b": self.b, "use_z": self.use_z}


def fit_scale(resid: np.ndarray, z: np.ndarray | None) -> ScaleModel:
    """OLS of log(|r| + eps) on z. Falls back to a constant scale when z is absent, has no
    variation, or the slope is not positive (a negative slope would be implausible here and would
    shrink intervals for hot issues)."""
    lr = np.log(np.abs(np.asarray(resid, float)) + EPS)
    if z is None:
        return ScaleModel(a=float(np.mean(lr)))
    z = np.asarray(z, float)
    ok = np.isfinite(z) & np.isfinite(lr)
    if ok.sum() < 20 or np.std(z[ok]) < 1e-9:
        return ScaleModel(a=float(np.mean(lr)))
    b, a = np.polyfit(z[ok], lr[ok], 1)
    if b <= 0:
        return ScaleModel(a=float(np.mean(lr)))
    return ScaleModel(a=float(a), b=float(b), use_z=True)


def conformal_quantile(sorted_scores: np.ndarray, p: float) -> float:
    """Finite-sample conformal quantile of the score distribution at level p in (0,1)."""
    n = len(sorted_scores)
    if n == 0:
        return float("nan")
    if p >= 0.5:
        k = min(n, math.ceil((n + 1) * p))
    else:
        k = max(1, math.floor((n + 1) * p))
    return float(sorted_scores[k - 1])


@dataclass
class CPD:
    """A calibrated predictive distribution builder: y ~ point + s(z) * score."""
    scores: np.ndarray                         # normalised calibration scores, sorted
    scale_model: ScaleModel
    weights: np.ndarray | None = None          # optional recency weights (same order as scores)
    meta: dict = field(default_factory=dict)

    @classmethod
    def fit(cls, resid: np.ndarray, z: np.ndarray | None, *, normalise: bool = True,
            weights: np.ndarray | None = None, meta: dict | None = None) -> "CPD":
        resid = np.asarray(resid, float)
        sm = fit_scale(resid, z) if normalise else ScaleModel(a=0.0)
        s = sm.scale(z if sm.use_z else None)
        scores = resid / s
        order = np.argsort(scores)
        w = None if weights is None else np.asarray(weights, float)[order]
        return cls(scores=scores[order], scale_model=sm, weights=w, meta=meta or {})

    @property
    def n(self) -> int:
        return len(self.scores)

    def _s(self, z) -> float:
        return float(self.scale_model.scale(z if self.scale_model.use_z else None))

    def quantile(self, point: float, z, p: float) -> float:
        if self.weights is None:
            return point + self._s(z) * conformal_quantile(self.scores, p)
        cw = np.cumsum(self.weights) / (self.weights.sum() + self.weights.mean())
        idx = int(np.searchsorted(cw, p, side="left"))
        idx = min(max(idx, 0), self.n - 1)
        return point + self._s(z) * float(self.scores[idx])

    def interval(self, point: float, z, level: float = 0.8) -> tuple[float, float]:
        a = (1 - level) / 2
        return self.quantile(point, z, a), self.quantile(point, z, 1 - a)

    def samples(self, point: float, z) -> np.ndarray:
        return point + self._s(z) * self.scores

    def prob_gt(self, point: float, z, thr_log: float) -> float:
        """P(y > thr) with the CPD mid-point convention: (#{y_i <= t} + 0.5)/(n + 1) for the CDF."""
        smp = self.samples(point, z)
        if self.weights is None:
            cdf = ((smp <= thr_log).sum() + 0.5) / (self.n + 1)
        else:
            w = self.weights
            cdf = (w[smp <= thr_log].sum() + 0.5 * w.mean()) / (w.sum() + w.mean())
        return float(1 - cdf)

    def prob_lt(self, point: float, z, thr_log: float) -> float:
        """P(y < thr) (strict), mid-point convention."""
        smp = self.samples(point, z)
        w = self.weights if self.weights is not None else np.ones(self.n)
        return float((w[smp < thr_log].sum() + 0.5 * w.mean()) / (w.sum() + w.mean()))

    def histogram(self, point: float, z, edges_gain: np.ndarray) -> list[tuple[float, float]]:
        """Probability mass per simple-return bin (bin centre, prob)."""
        g = np.expm1(self.samples(point, z))
        w = self.weights if self.weights is not None else np.ones(self.n)
        h, _ = np.histogram(np.clip(g, edges_gain[0], edges_gain[-1] - 1e-9), bins=edges_gain, weights=w)
        h = h / h.sum()
        centres = (edges_gain[:-1] + edges_gain[1:]) / 2
        return [(float(c), float(p)) for c, p in zip(centres, h)]

    def to_dict(self) -> dict:
        return {"n": self.n, "scale_model": self.scale_model.to_dict(), "weighted": self.weights is not None,
                "scores": self.scores.tolist(), "weights": None if self.weights is None else self.weights.tolist(),
                "meta": self.meta}

    @classmethod
    def from_dict(cls, d: dict) -> "CPD":
        sm = ScaleModel(**d["scale_model"])
        w = None if d.get("weights") is None else np.asarray(d["weights"], float)
        return cls(scores=np.asarray(d["scores"], float), scale_model=sm, weights=w, meta=d.get("meta", {}))


def recency_weights(ages_years: np.ndarray, half_life_years: float = 3.0) -> np.ndarray:
    return np.power(0.5, np.asarray(ages_years, float) / half_life_years)


GAIN_EDGES = np.array([-0.5, -0.3, -0.2, -0.1, -0.05, 0.0, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 1.5, 3.0])
QUANTILE_LEVELS = {"q05": 0.05, "q10": 0.10, "q25": 0.25, "q50": 0.50, "q75": 0.75, "q90": 0.90, "q95": 0.95}
