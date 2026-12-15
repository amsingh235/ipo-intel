"""Walk-forward engine v2: forward point predictions + online conformal distributions + scoring.

1. `forward_points`: for every year Y, fit on IPOs whose listing date is before the earliest cut-off
   of year Y, predict year Y. (Same leakage invariant as M1 `split_masks`.)
2. `online_cpd`: for every evaluation year Y, the calibration set is the forward residuals of IPOs
   that *listed* before Y's earliest cut-off — exactly what a deployed system would have seen.
3. `score`: coverage (50/80/90), Brier / Brier skill vs climatology with bootstrap CIs, ECE,
   reliability, CRPS, PIT — pooled and by year.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd
from sklearn.base import clone

from .conformal import CPD, QUANTILE_LEVELS, ScaleModel, recency_weights
from .metrics import expected_calibration_error, reliability_table

THRESHOLDS = {"gain_gt_0": 0.0, "gain_gt_10": 0.10, "gain_gt_20": 0.20, "gain_gt_30": 0.30}
LEVELS = (0.5, 0.8, 0.9)
RNG_SEED = 11


# ----------------------------------------------------------------------------- point predictions
def _test_and_train(meta: pd.DataFrame, valid: pd.Series, year: int) -> tuple[pd.Series, pd.Series]:
    test = valid & (meta["year"] == year)
    if not test.any():
        return test, test
    train = valid & (meta["listing_date"] < meta.loc[test, "cutoff"].min())
    return train, test


def forward_points(X: pd.DataFrame, y: pd.Series, meta: pd.DataFrame, models: dict[str, object],
                   years: range, *, min_train: int = 60,
                   ensembles: dict[str, list[str]] | None = None) -> pd.DataFrame:
    """Long frame: ipo_id, year, model, pred, y, cutoff, listing_date, n_train."""
    valid = y.notna() & np.isfinite(y)
    rows = []
    for yr in years:
        train, test = _test_and_train(meta, valid, yr)
        if test.sum() == 0 or train.sum() < min_train:
            continue
        preds = {}
        for name, m in models.items():
            mm = clone(m) if hasattr(m, "get_params") else m
            mm.fit(X[train], y[train])
            preds[name] = np.asarray(mm.predict(X[test]), float)
        for ens, members in (ensembles or {}).items():
            preds[ens] = np.mean([preds[k] for k in members], axis=0)
        for name, p in preds.items():
            rows.append(pd.DataFrame({
                "ipo_id": X.index[test], "year": yr, "model": name, "pred": p, "y": y[test].to_numpy(),
                "cutoff": meta.loc[test, "cutoff"].to_numpy(), "listing_date": meta.loc[test, "listing_date"].to_numpy(),
                "n_train": int(train.sum())}))
    return pd.concat(rows, ignore_index=True)


# ----------------------------------------------------------------------------- online CPD
@dataclass
class CPDConfig:
    name: str
    normalise: bool = True
    weighted: bool = False
    half_life_years: float = 3.0
    min_cal: int = 40


def online_cpd(pts: pd.DataFrame, z: pd.Series | None, eval_years: list[int], cfg: CPDConfig,
               history: pd.DataFrame | None = None, group: pd.Series | None = None,
               min_group: int = 30) -> pd.DataFrame:
    """pts: rows for ONE model (ipo_id, year, pred, y, cutoff, listing_date).
    history: optional extra calibration rows (same columns) that precede pts (e.g. raw GMP errors).
    group: optional Mondrian grouping (e.g. regime) keyed by ipo_id; calibration is restricted to the
    test row's group when that group has >= min_group calibration rows, else pooled.
    Returns per-IPO predictive summaries for eval years."""
    pool = pts if history is None else pd.concat([history, pts], ignore_index=True)
    pool = pool.assign(resid=pool["y"] - pool["pred"])
    zmap = z if z is not None else None
    out = []
    for yr in eval_years:
        te = pts[pts["year"] == yr]
        if te.empty:
            continue
        cut0 = te["cutoff"].min()
        cal = pool[pool["listing_date"] < cut0]
        if len(cal) < cfg.min_cal:
            continue
        zc = None if zmap is None else zmap.reindex(cal["ipo_id"]).to_numpy()
        w = None
        if cfg.weighted:
            age = (pd.Timestamp(cut0) - pd.to_datetime(cal["listing_date"])).dt.days.to_numpy() / 365.25
            w = recency_weights(age, cfg.half_life_years)
        pooled = CPD.fit(cal["resid"].to_numpy(), zc, normalise=cfg.normalise, weights=w)
        by_group: dict = {}
        if group is not None:
            gcal = group.reindex(cal["ipo_id"]).to_numpy()
            for gname in pd.unique(gcal):
                msk = gcal == gname
                if msk.sum() >= min_group:
                    by_group[gname] = CPD.fit(cal["resid"].to_numpy()[msk], None if zc is None else zc[msk],
                                              normalise=cfg.normalise, weights=None if w is None else w[msk])
        for r in te.itertuples(index=False):
            cpd = by_group.get(group.get(r.ipo_id), pooled) if group is not None else pooled
            zi = None if zmap is None else zmap.get(r.ipo_id, np.nan)
            row = {"ipo_id": r.ipo_id, "year": yr, "method": cfg.name, "pred": r.pred, "y": r.y, "n_cal": cpd.n}
            for k, p in QUANTILE_LEVELS.items():
                row[k] = cpd.quantile(r.pred, zi, p)
            for lv in LEVELS:
                lo, hi = cpd.interval(r.pred, zi, lv)
                row[f"lo{int(lv*100)}"], row[f"hi{int(lv*100)}"] = lo, hi
            for ev, thr in THRESHOLDS.items():
                row[f"p_{ev}"] = cpd.prob_gt(r.pred, zi, np.log1p(thr))
            smp = cpd.samples(r.pred, zi)
            row["crps"] = _crps_samples(smp, r.y)
            row["pit"] = float(((smp <= r.y).sum() + 0.5) / (len(smp) + 1))
            out.append(row)
    return pd.DataFrame(out)


def climatology_cpd(meta: pd.DataFrame, y: pd.Series, eval_ids: pd.DataFrame, *, window_years: float | None = None,
                    name: str = "climatology") -> pd.DataFrame:
    """Unconditional distribution of past outcomes (IPOs listed before the cut-off)."""
    df = pd.DataFrame({"y": y, "listing_date": meta["listing_date"], "cutoff": meta["cutoff"]}).dropna()
    out = []
    for r in eval_ids.itertuples(index=False):
        c = meta.at[r.ipo_id, "cutoff"]
        hist = df[df["listing_date"] < c]
        if window_years is not None:
            hist = hist[hist["listing_date"] >= c - pd.Timedelta(days=int(365.25 * window_years))]
        v = np.sort(hist["y"].to_numpy())
        if len(v) < 20:
            continue
        cpd = CPD(scores=v, scale_model=ScaleModel(a=0.0))
        row = {"ipo_id": r.ipo_id, "year": r.year, "method": name, "pred": float(np.median(v)), "y": r.y, "n_cal": len(v)}
        for k, p in QUANTILE_LEVELS.items():
            row[k] = cpd.quantile(0.0, None, p)
        for lv in LEVELS:
            lo, hi = cpd.interval(0.0, None, lv)
            row[f"lo{int(lv*100)}"], row[f"hi{int(lv*100)}"] = lo, hi
        for ev, thr in THRESHOLDS.items():
            row[f"p_{ev}"] = cpd.prob_gt(0.0, None, np.log1p(thr))
        row["crps"] = _crps_samples(v, r.y)
        row["pit"] = float(((v <= r.y).sum() + 0.5) / (len(v) + 1))
        out.append(row)
    return pd.DataFrame(out)


def _crps_samples(samples: np.ndarray, y: float) -> float:
    """CRPS = E|X - y| - 0.5 E|X - X'| (sorted-sample O(n log n) form), log-return units."""
    x = np.sort(np.asarray(samples, float))
    n = len(x)
    t1 = np.mean(np.abs(x - y))
    i = np.arange(1, n + 1)
    t2 = np.sum((2 * i - n - 1) * x) / (n * n)
    return float(t1 - t2)


# ----------------------------------------------------------------------------- scoring
def _boot_ci(fn: Callable[[np.ndarray], float], n: int, reps: int = 2000) -> tuple[float, float]:
    rng = np.random.default_rng(RNG_SEED)
    s = [fn(rng.integers(0, n, n)) for _ in range(reps)]
    return float(np.nanquantile(s, 0.025)), float(np.nanquantile(s, 0.975))


def coverage_table(d: pd.DataFrame) -> list[dict]:
    rows = []
    for lv in LEVELS:
        k = int(lv * 100)
        cov = ((d["y"] >= d[f"lo{k}"]) & (d["y"] <= d[f"hi{k}"]))
        width = np.expm1(d[f"hi{k}"]) - np.expm1(d[f"lo{k}"])
        rows.append({"nominal": lv, "empirical": round(float(cov.mean()), 3), "n": int(len(d)),
                     "median_width": round(float(width.median()), 3),
                     "by_year": {int(y): round(float(g.mean()), 3) for y, g in cov.groupby(d["year"])}})
    return rows


def probability_table(d: pd.DataFrame, clim: pd.DataFrame) -> list[dict]:
    """Brier skill vs climatology on the SAME IPOs, with paired bootstrap CI."""
    m = d.merge(clim, on="ipo_id", suffixes=("", "_c"))
    rows = []
    for ev, thr in THRESHOLDS.items():
        o = (m["y"] > np.log1p(thr)).astype(float).to_numpy()
        p, pc = m[f"p_{ev}"].to_numpy(), m[f"p_{ev}_c"].to_numpy()
        bs, bc = np.mean((p - o) ** 2), np.mean((pc - o) ** 2)
        skill = lambda i: 1 - np.mean((p[i] - o[i]) ** 2) / max(np.mean((pc[i] - o[i]) ** 2), 1e-12)
        rows.append({"event": ev, "n": int(len(o)), "base_rate": round(float(o.mean()), 3),
                     "brier": round(float(bs), 4), "brier_climatology": round(float(bc), 4),
                     "brier_skill": round(float(1 - bs / bc), 3) if bc > 0 else None,
                     "brier_skill_ci95": [round(x, 3) for x in _boot_ci(skill, len(o))],
                     "ece": round(expected_calibration_error(p, o), 3),
                     "reliability": reliability_table(p, o).round(3).to_dict(orient="records")})
    return rows


def crps_skill(d: pd.DataFrame, clim: pd.DataFrame) -> dict:
    m = d.merge(clim[["ipo_id", "crps"]], on="ipo_id", suffixes=("", "_c"))
    a, c = m["crps"].to_numpy(), m["crps_c"].to_numpy()
    sk = lambda i: 1 - a[i].mean() / c[i].mean()
    return {"n": int(len(m)), "crps": round(float(a.mean()), 4), "crps_climatology": round(float(c.mean()), 4),
            "crps_skill": round(float(1 - a.mean() / c.mean()), 3), "crps_skill_ci95": [round(x, 3) for x in _boot_ci(sk, len(a))]}


def point_table(d: pd.DataFrame, ref: pd.DataFrame | None = None) -> dict:
    """MAE etc. on simple-return scale for the CPD median (q50) and the raw point."""
    yv, med = np.expm1(d["y"]), np.expm1(d["q50"])
    out = {"n": int(len(d)), "mae_median": round(float(np.mean(np.abs(med - yv))), 4),
           "mae_point": round(float(np.mean(np.abs(np.expm1(d["pred"]) - yv))), 4),
           "by_year_mae_median": {int(y): round(float(g), 4) for y, g in (np.abs(med - yv)).groupby(d["year"]).mean().items()}}
    if ref is not None:
        m = d.merge(ref[["ipo_id", "q50"]], on="ipo_id", suffixes=("", "_r"))
        e1 = np.abs(np.expm1(m["q50"]) - np.expm1(m["y"])).to_numpy()
        e0 = np.abs(np.expm1(m["q50_r"]) - np.expm1(m["y"])).to_numpy()
        diff = e0 - e1
        out["mae_gain_vs_ref"] = round(float(diff.mean()), 4)
        out["mae_gain_vs_ref_ci95"] = [round(x, 4) for x in _boot_ci(lambda i: diff[i].mean(), len(diff))]
    return out


def pit_histogram(d: pd.DataFrame, bins: int = 10) -> list[int]:
    h, _ = np.histogram(d["pit"], bins=np.linspace(0, 1, bins + 1))
    return h.tolist()


def full_report(d: pd.DataFrame, clim: pd.DataFrame, ref: pd.DataFrame | None = None) -> dict:
    return {"coverage": coverage_table(d), "probabilities": probability_table(d, clim),
            "crps": crps_skill(d, clim), "point": point_table(d, ref), "pit_histogram": pit_histogram(d),
            "eval_years": sorted(int(y) for y in d["year"].unique())}
