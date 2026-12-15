"""PredictionService: stage-appropriate, calibrated listing-gain distributions for one IPO.

Honesty rules implemented here:
  * Stage A never shows a point forecast (no model beat climatology out of sample); it returns
    base rates of IPOs listed before the cut-off plus descriptive analogues.
  * For an IPO that has already listed, the service returns the *out-of-sample* walk-forward
    forecast made by a model trained only on earlier IPOs. If none exists (IPO was in every
    training window), the stage is returned as 'insufficient' instead of an in-sample number.
  * GMP is shown separately (GMPView, grade D, 'unverified'), never blended silently. Stage L is
    the GMP-anchored distribution, calibrated on GMP's historical errors.
  * Every gap is a reason string; nothing is imputed for display.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date, datetime, time, timezone
from functools import cached_property
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from ..config import settings
from ..contracts import Analog, DistributionBin, Factor, GMPView, Interval, PredictionOut
from .conformal import CPD, GAIN_EDGES, QUANTILE_LEVELS
from .online import THRESHOLDS

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
REPORTS = ROOT / "data" / "reports"
MODEL_IDS = {"A": "listing_gain_A_baserates_v2", "B": "listing_gain_B_lean_v2", "L": "listing_gain_L_gmp_v2"}
FEATURE_LABELS = {
    "log1p_sub_total_final": "Final total subscription (times)",
    "log_issue_size_cr": "Issue size (₹ cr)",
    "log_issue_price": "Issue price (₹)",
    "price_band_width": "Price band width",
    "ofs_fraction": "Offer-for-sale share of issue",
    "ofs_fraction_missing": "OFS split not disclosed in data",
}


class ArtifactsMissing(RuntimeError):
    pass


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


class PredictionService:
    def __init__(self, artifacts_dir: Path | None = None):
        self.dir = Path(artifacts_dir or settings().artifacts_dir)

    # ------------------------------------------------------------------ artefacts
    def _load(self, stage: str) -> dict:
        p = self.dir / MODEL_IDS[stage] / "model.joblib"
        if not p.exists():
            raise ArtifactsMissing(f"model artefact {p} not found — run `python -m ipo_intel.ml.train`")
        return joblib.load(p)

    @cached_property
    def art_a(self) -> dict:
        return self._load("A")

    @cached_property
    def art_b(self) -> dict:
        return self._load("B")

    @cached_property
    def art_l(self) -> dict:
        return self._load("L")

    @cached_property
    def results(self) -> dict:
        p = REPORTS / "ml_v2.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def _gate(self, stage: str) -> dict:
        key = {"A": "stage_A", "B": "stage_B", "L": "stage_L"}[stage]
        return self.results.get(key, {}).get("gate", {})

    # ------------------------------------------------------------------ public API
    def predict(self, session, ipo_id: int) -> dict[str, PredictionOut | None]:
        from ..db.models import IPO
        ipo = session.get(IPO, ipo_id)
        if ipo is None:
            raise LookupError(f"IPO {ipo_id} not found")
        ctx = self._context(session, ipo)
        out: dict[str, PredictionOut | None] = {"A": self._stage_a(session, ipo, ctx), "B": None, "L": None}
        if ctx["sub_total_final"] is not None or ctx["listed"]:
            out["B"] = self._stage_b(session, ipo, ctx)
        if ctx["gmp"]:
            out["L"] = self._stage_l(ipo, ctx)
        return out

    def base_rates(self, session=None) -> dict:
        h = self.art_a["history"]
        g = np.expm1(h["y"].to_numpy())
        return {"n": int(len(g)), "share_open_above_issue": round(float((g > 0).mean()), 4),
                "share_open_at_issue": round(float((g == 0).mean()), 4),
                "median_listing_gain": round(float(np.median(g)), 4), "mean_listing_gain": round(float(g.mean()), 4),
                "period": f"{pd.Timestamp(h['listing_date'].min()).date()}..{pd.Timestamp(h['listing_date'].max()).date()}",
                "source": "Ghosh et al. 2024 (third_party)"}

    def performance(self) -> dict:
        """/api/models/performance payload: per stage the flat tables the UI renders
        (pooled, by_year, by_regime, probabilities, coverage, reliability, findings)."""
        r = self.results
        if not r:
            raise ArtifactsMissing("data/reports/ml_v2.json not found — run `python -m ipo_intel.ml.train`")
        models = []
        for m in r.get("models", []):
            card_p = Path(m["artifact_path"]) / "card.md"
            stage_key = {"A": "stage_A", "B": "stage_B", "L": "stage_L"}[m["stage"]]
            models.append({k: v for k, v in m.items() if k != "artifact_path"} |
                          {"gate": r[stage_key]["gate"], "card_markdown": card_p.read_text() if card_p.exists() else None})
        extra = {}
        for name, fn in (("gmp_benchmark_m1", "gmp_beat.json"), ("data_quality", "data_quality.json")):
            p = REPORTS / fn
            if p.exists():
                extra[name] = json.loads(p.read_text())
        return {"generated_at": r.get("generated_at"), "gates": r.get("gates"), "models": models,
                "backtests": {"stage_A_pre_subscription": _flat_a(r["stage_A"]),
                              "stage_B_post_subscription": _flat_b(r["stage_B"]),
                              "stage_L_listing_eve_gmp": _flat_l(r["stage_L"])},
                "gmp_study": _gmp_study(r["stage_L"], extra.get("gmp_benchmark_m1")),
                "data_quality": extra.get("data_quality")}

    # ------------------------------------------------------------------ context
    def _context(self, session, ipo) -> dict:
        from sqlalchemy import select
        from ..db.models import GMPObservation, ListingOutcome, SubscriptionSnapshot
        subs = session.execute(select(SubscriptionSnapshot).where(SubscriptionSnapshot.ipo_id == ipo.id)).scalars().all()
        finals = [s for s in subs if s.is_final and s.category == "total" and s.times_subscribed is not None]
        finals.sort(key=lambda s: (s.as_of or datetime.min.replace(tzinfo=timezone.utc)))
        lst = session.execute(select(ListingOutcome).where(ListingOutcome.ipo_id == ipo.id)).scalars().all()
        lrow = next((l for l in lst if l.exchange.upper() == "NSE" and l.open), None) or next((l for l in lst if l.open), None)
        gmp = session.execute(select(GMPObservation).where(GMPObservation.ipo_id == ipo.id)).scalars().all()
        ext = ipo.external_key or ""
        return {"sub_total_final": _f(finals[-1].times_subscribed) if finals else None,
                "sub_source": (finals[-1].data_class if finals else None),
                "listed": lrow is not None, "listing_open": _f(lrow.open) if lrow else None,
                "gmp": gmp, "ghosh_id": ext if ext.startswith("g24:") else None,
                "is_sme": (ipo.board or "").lower() == "sme",
                "ref_price": _f(ipo.issue_price) or _f(ipo.price_band_high),
                "price_is_final": ipo.issue_price is not None}

    @staticmethod
    def _cutoff(d: date | None, end_of_day: bool) -> datetime | None:
        if d is None:
            return None
        return datetime.combine(d, time(23, 59) if end_of_day else time(9, 0), tzinfo=timezone.utc)

    def _common_warnings(self, ipo, ctx) -> list[str]:
        w = []
        if ctx["is_sme"]:
            w.append("SME issue: all models are calibrated on mainboard IPOs only; treat as out of domain.")
        if not ctx["price_is_final"]:
            w.append("Final issue price not yet set; the upper end of the price band is used as the reference.")
        return w

    # ------------------------------------------------------------------ distribution helpers
    @staticmethod
    def _dist(cpd: CPD, point: float, z) -> dict:
        q = {k: float(np.expm1(cpd.quantile(point, z, p))) for k, p in QUANTILE_LEVELS.items()}
        lo, hi = cpd.interval(point, z, 0.8)
        probs = {ev: round(cpd.prob_gt(point, z, math.log1p(t)), 4) for ev, t in THRESHOLDS.items()}
        probs["loss"] = round(cpd.prob_lt(point, z, 0.0), 4)
        smp = np.expm1(cpd.samples(point, z))
        w = cpd.weights if cpd.weights is not None else np.ones(cpd.n)
        return {"quantiles": {k: round(v, 4) for k, v in q.items()}, "median": q["q50"],
                "mean": float(np.average(smp, weights=w)),
                "interval80": Interval(level=0.8, lo=float(np.expm1(lo)), hi=float(np.expm1(hi))),
                "probabilities": probs,
                "distribution": [DistributionBin(gain=c, prob=p) for c, p in cpd.histogram(point, z, GAIN_EDGES)]}

    def _analogs(self, session, x: dict[str, float | None], before: datetime | None, k: int = 8) -> list[Analog]:
        a = self.art_a
        M, mu, sd = a["analog_matrix"], a["analog_mean"], a["analog_std"]
        h = a["history"].set_index("ipo_id")
        cols = [c for c in a["analog_features"] if x.get(c) is not None]
        if len(cols) < 2:
            return []
        Z = (M[cols] - mu[cols]) / sd[cols]
        q = (pd.Series({c: x[c] for c in cols}) - mu[cols]) / sd[cols]
        d = np.sqrt(((Z - q) ** 2).sum(axis=1, min_count=len(cols)))
        d = d.dropna()
        if before is not None:
            ld = pd.to_datetime(h.loc[d.index, "listing_date"])
            d = d[(ld < pd.Timestamp(before.replace(tzinfo=None))).to_numpy()]
        top = d.nsmallest(k)
        ids = self._db_ids(session, list(top.index))
        return [Analog(ipo_id=ids.get(i), company_name=str(h.at[i, "company_name"]), year=int(h.at[i, "year"]),
                       listing_gain=round(float(np.expm1(h.at[i, "y"])), 4), similarity=round(float(1 / (1 + dv)), 3))
                for i, dv in top.items()]

    @staticmethod
    def _db_ids(session, keys: list[str]) -> dict[str, int]:
        if not keys:
            return {}
        from sqlalchemy import select
        from ..db.models import IPO
        rows = session.execute(select(IPO.external_key, IPO.id).where(IPO.external_key.in_(keys))).all()
        return {k: i for k, i in rows}

    def _features(self, ipo, ctx) -> dict[str, float | None]:
        ref = ctx["ref_price"]
        lo, hi = _f(ipo.price_band_low), _f(ipo.price_band_high)
        return {"log1p_sub_total_final": math.log1p(ctx["sub_total_final"]) if ctx["sub_total_final"] is not None else None,
                "log_issue_size_cr": math.log(ipo.issue_size_cr) if _f(ipo.issue_size_cr) and ipo.issue_size_cr > 0 else None,
                "log_issue_price": math.log(ref) if ref and ref > 0 else None,
                "price_band_width": (hi - lo) / lo if lo and hi and lo > 0 else None,
                "ofs_fraction": _f(ipo.ofs_fraction),
                "ofs_fraction_missing": 0.0 if _f(ipo.ofs_fraction) is not None else 1.0}

    # ------------------------------------------------------------------ Stage A
    def _stage_a(self, session, ipo, ctx) -> PredictionOut:
        a = self.art_a
        cutoff = self._cutoff(ipo.open_date, False)
        h = a["history"]
        ref_t = pd.Timestamp(cutoff.replace(tzinfo=None)) if cutoff is not None else pd.Timestamp.now()
        h = h[pd.to_datetime(h["listing_date"]) < ref_t]
        win = a.get("window_years")
        if win:
            hw = h[pd.to_datetime(h["listing_date"]) >= ref_t - pd.Timedelta(days=int(365.25 * win))]
            if len(hw) >= 30:
                h = hw
            else:
                win = None
        reasons = ["No model has beaten historical base rates before subscription data exists "
                   "(walk-forward 2015-2023, CRPS and Brier CIs); base rates and analogues are shown instead."]
        warnings = self._common_warnings(ipo, ctx)
        if len(h) < 30:
            return PredictionOut(ipo_id=ipo.id, stage="A", cutoff=cutoff, model_id=MODEL_IDS["A"],
                                 method="Base rates of earlier mainboard IPOs", evidence_status="insufficient",
                                 insufficient_reasons=[f"Only {len(h)} IPOs listed before the cut-off in the dataset."],
                                 point_forecast_shown=False, warnings=warnings)
        cpd = CPD(scores=np.sort(h["y"].to_numpy()), scale_model=CPD.fit(np.ones(3), None, normalise=False).scale_model)
        d = self._dist(cpd, 0.0, None)
        period = f"{pd.Timestamp(h['listing_date'].min()).date()}..{pd.Timestamp(h['listing_date'].max()).date()}"
        if cutoff is None or (ipo.open_date and ipo.open_date > pd.Timestamp(h["listing_date"].max()).date() + pd.Timedelta(days=365)):
            warnings.append(f"Base-rate history ends {pd.Timestamp(h['listing_date'].max()).date()}; "
                            "listings after that are not in the licensed historical dataset yet.")
        x = self._features(ipo, ctx)
        gate = self._gate("A")
        return PredictionOut(
            ipo_id=ipo.id, stage="A", cutoff=cutoff, model_id=MODEL_IDS["A"],
            method=f"Base rates: empirical listing-gain distribution of {len(h)} mainboard IPOs listed {period} "
                   f"({'trailing ' + str(win) + '-year window, chosen because it beat all-history base rates out of sample' if win else 'all history before the open date'}). "
                   "Not a forecast for this IPO.",
            evidence_status="insufficient", insufficient_reasons=reasons, point_forecast_shown=False,
            quantiles=d["quantiles"], probabilities=d["probabilities"], distribution=d["distribution"],
            interval80=d["interval80"],
            baselines={"historical_median": round(float(np.expm1(np.median(h["y"]))), 4),
                       "historical_mean": round(float(np.expm1(h["y"]).mean()), 4)},
            analogs=self._analogs(session, x, cutoff),
            gmp=self._gmp_view(ipo, ctx, stage="A") if ctx["gmp"] else None,
            track_record={"model_gate": gate, "n_history": int(len(h)), "period": period},
            warnings=warnings)

    # ------------------------------------------------------------------ Stage B
    def _stage_b(self, session, ipo, ctx) -> PredictionOut:
        b = self.art_b
        cutoff = self._cutoff(ipo.close_date, True)
        warnings = self._common_warnings(ipo, ctx)
        gate = self._gate("B")
        tr = self._track("B")
        base = dict(ipo_id=ipo.id, stage="B", cutoff=cutoff, model_id=MODEL_IDS["B"], track_record=tr)

        if ctx["listed"]:
            # historical IPO: only an out-of-sample forecast is acceptable
            oos = b["oos"]
            row = oos[oos["ipo_id"] == ctx["ghosh_id"]] if ctx["ghosh_id"] else oos.iloc[0:0]
            actual = (ctx["listing_open"] / ipo.issue_price - 1) if ctx["listing_open"] and ipo.issue_price else None
            tr = {**tr, "realised_listing_gain": round(actual, 4) if actual is not None else None}
            if row.empty:
                return PredictionOut(**{**base, "track_record": tr}, method="Out-of-sample backtest lookup",
                                     evidence_status="insufficient", point_forecast_shown=False,
                                     insufficient_reasons=["This IPO has listed and no out-of-sample forecast exists for it "
                                                           "(it was part of every training window, or it is not in the backtest "
                                                           "set); an in-sample number would be misleading."],
                                     warnings=warnings)
            r = row.iloc[0]
            q = {k: round(float(np.expm1(r[k])), 4) for k in QUANTILE_LEVELS}
            probs = {ev: round(float(r[f"p_{ev}"]), 4) for ev in THRESHOLDS}
            return PredictionOut(
                **{**base, "track_record": tr},
                method=f"Out-of-sample walk-forward forecast for {int(r['year'])}: ensemble trained only on IPOs listed "
                       f"before this IPO's cut-off; calibrated with forward residuals ({int(r['n_cal'])}).",
                evidence_status="sufficient" if gate.get("passed") else "insufficient",
                insufficient_reasons=[] if gate.get("passed") else ["Stage-B model failed its pre-declared gate."],
                point_forecast_shown=bool(gate.get("passed")), median_gain=q["q50"], quantiles=q, probabilities=probs,
                interval80=Interval(level=0.8, lo=float(np.expm1(r["lo80"])), hi=float(np.expm1(r["hi80"]))),
                expected_listing_price=round(ipo.issue_price * (1 + q["q50"]), 2) if ipo.issue_price else None,
                gmp=self._gmp_view(ipo, ctx, stage="B") if ctx["gmp"] else None,
                warnings=warnings + ["Historical IPO: shown is the backtest forecast, not a new prediction."])

        x = self._features(ipo, ctx)
        missing = [FEATURE_LABELS[k] for k in ("log1p_sub_total_final", "log_issue_size_cr", "log_issue_price")
                   if x.get(k) is None]
        if missing:
            return PredictionOut(**base, method="Post-subscription ensemble", evidence_status="insufficient",
                                 point_forecast_shown=False, insufficient_reasons=[f"Missing input: {m}" for m in missing],
                                 warnings=warnings)
        X = pd.DataFrame([{k: (np.nan if x[k] is None else x[k]) for k in b["features"]}])
        point = float(np.mean([m.predict(X)[0] for m in b["members"].values()]))
        z = x["log1p_sub_total_final"]
        d = self._dist(b["cpd"], point, z)
        ols = b["sub_ols"]
        if ctx["sub_source"] in ("unverified", "ai_interpretation"):
            warnings.append(f"Final subscription figure is '{ctx['sub_source']}' data; verify against the exchange.")
        ok = bool(gate.get("passed")) and not ctx["is_sme"]
        reasons = ([] if gate.get("passed") else ["Stage-B model failed its pre-declared gate."]) + \
                  (["SME issue (out of domain)."] if ctx["is_sme"] else [])
        return PredictionOut(
            **base,
            method="Equal-weight ensemble (ridge, LightGBM, CatBoost, extra-trees) on issue terms + final subscription; "
                   "distribution from online normalised conformal calibration on forward (walk-forward) residuals.",
            evidence_status="sufficient" if ok else "insufficient", insufficient_reasons=reasons,
            point_forecast_shown=ok, median_gain=round(d["median"], 4), mean_gain=round(d["mean"], 4),
            interval80=d["interval80"], quantiles=d["quantiles"], probabilities=d["probabilities"],
            distribution=d["distribution"],
            expected_listing_price=round(ctx["ref_price"] * (1 + d["median"]), 2) if ctx["ref_price"] else None,
            baselines={"subscription_only_ols": round(float(np.expm1(ols["intercept"] + ols["slope"] * z)), 4),
                       "historical_median": round(float(np.expm1(np.median(self.art_a["history"]["y"]))), 4),
                       "zero": 0.0},
            top_factors=self._factors(b, X), analogs=self._analogs(session, x, cutoff),
            gmp=self._gmp_view(ipo, ctx, stage="B") if ctx["gmp"] else None, warnings=warnings)

    def _factors(self, b: dict, X: pd.DataFrame) -> list[Factor]:
        lgbm = b["members"].get("lightgbm")
        if lgbm is None:
            return []
        try:
            contrib = lgbm.predict(X, pred_contrib=True)[0][:-1]
        except Exception as e:      # pragma: no cover - defensive
            log.warning("pred_contrib failed: %s", e)
            return []
        out = []
        for f, c in sorted(zip(b["features"], contrib), key=lambda t: -abs(t[1])):
            v = X.iloc[0][f]
            out.append(Factor(feature=f, label=FEATURE_LABELS.get(f, f) + " (LightGBM member, SHAP)",
                              value=None if pd.isna(v) else round(float(v), 4), contribution=round(float(c), 4)))
        return out

    def _track(self, stage: str) -> dict:
        r = self.results
        if stage == "B" and r:
            rep = r["stage_B"]["methods"]["lean_ens|normalised"]
            p0 = next(x for x in rep["probabilities"] if x["event"] == "gain_gt_0")
            return {"period": "online walk-forward 2015-2023", "n": rep["crps"]["n"],
                    "coverage50": next(c["empirical"] for c in rep["coverage"] if c["nominal"] == 0.5),
                    "coverage80": next(c["empirical"] for c in rep["coverage"] if c["nominal"] == 0.8),
                    "coverage90": next(c["empirical"] for c in rep["coverage"] if c["nominal"] == 0.9),
                    "brier_skill_gain_gt_0": p0["brier_skill"], "brier_skill_ci95": p0["brier_skill_ci95"],
                    "mae_median": rep["point"]["mae_median"], "gate_passed": r["stage_B"]["gate"]["passed"]}
        if stage == "L":
            t = dict(self.art_l.get("track_record", {}))
            h = t.pop("holdout_2026_mainboard", {}) or {}
            if h:
                t.update({"holdout_2026_n": h.get("n"), "holdout_2026_coverage80": h.get("coverage80"),
                          "holdout_2026_mae": h.get("mae_calibrated_median")})
            return t
        return {}

    # ------------------------------------------------------------------ Stage L / GMP
    def _latest_gmp(self, ctx) -> dict | None:
        obs = [o for o in ctx["gmp"] if o.gmp_mid is not None or o.gmp_low is not None]
        if not obs:
            return None
        dated = [o for o in obs if o.observed_on is not None]
        if dated:
            last = max(o.observed_on for o in dated)
            sel = [o for o in dated if o.observed_on == last]
        else:
            last, sel = None, obs
        mids = [o.gmp_mid if o.gmp_mid is not None else (o.gmp_low + (o.gmp_high if o.gmp_high is not None else o.gmp_low)) / 2
                for o in sel]
        ref = next((o.issue_price_ref for o in sel if o.issue_price_ref), None) or ctx["ref_price"]
        return {"observed_on": last, "mid": float(np.median(mids)), "n": len(sel), "ref": ref,
                "dispersion": (max(mids) - min(mids)) / ref if ref and len(mids) > 1 else None,
                "timing": sel[0].timing, "trackers": sorted({o.tracker or "unknown" for o in sel})}

    def _gmp_view(self, ipo, ctx, stage: str) -> GMPView:
        q = self._latest_gmp(ctx)
        if q is None or not q["ref"]:
            return GMPView(available=False, warnings=["No usable GMP quote recorded."])
        implied = q["mid"] / q["ref"]
        warnings = ["Unofficial, unregulated grey-market quote (grade D); not an exchange price."]
        anchor = ipo.listing_date or date.today()
        stale = (anchor - q["observed_on"]).days if q["observed_on"] else None
        if q["observed_on"] is None:
            warnings.append("Quote date unknown (legacy data): timing cannot be checked.")
        elif stale is not None and stale > 1:
            warnings.append(f"Quote is {stale} days before listing; staleness is not calibrated (history assumes listing-eve quotes).")
        if q["n"] == 1:
            warnings.append("Single tracker: cross-tracker dispersion unknown.")
        if stage != "L":
            warnings.append("Shown for context only; the Stage-L view is the calibrated GMP forecast.")
        p = math.log1p(implied)
        cpd = self.art_l["cpd"]
        d = self._dist(cpd, p, abs(p))
        return GMPView(available=True, observed_on=q["observed_on"], timing=q["timing"], n_quotes=q["n"],
                       gmp_mid=round(q["mid"], 2), implied_gain=round(implied, 4),
                       dispersion=round(q["dispersion"], 4) if q["dispersion"] is not None else None,
                       calibrated_median=round(d["median"], 4), interval80=d["interval80"],
                       probabilities=d["probabilities"], track_record=self._track("L"), stale_days=stale,
                       tracker=", ".join(q["trackers"]), warnings=warnings)

    def _stage_l(self, ipo, ctx) -> PredictionOut | None:
        q = self._latest_gmp(ctx)
        warnings = self._common_warnings(ipo, ctx)
        cutoff = self._cutoff((ipo.listing_date - pd.Timedelta(days=1)) if ipo.listing_date else None, True)
        base = dict(ipo_id=ipo.id, stage="L", cutoff=cutoff, model_id=MODEL_IDS["L"], track_record=self._track("L"))
        if q is None or not q["ref"]:
            return PredictionOut(**base, method="GMP-anchored distribution", evidence_status="insufficient",
                                 point_forecast_shown=False, insufficient_reasons=["No usable GMP quote with a reference price."],
                                 warnings=warnings)
        gv = self._gmp_view(ipo, ctx, stage="L")
        p = math.log1p(q["mid"] / q["ref"])
        point, method_extra = p, ""
        ec = self.art_l.get("ec_model")
        if ec is not None and ctx["sub_total_final"] is not None:
            point = p + float(ec.predict(np.array([[p, p * p, math.log1p(ctx["sub_total_final"])]]))[0])
            method_extra = " Error-correction model applied (passed its gate)."
        d = self._dist(self.art_l["cpd"], point, abs(p))
        gate = self._gate("L")
        reasons = []
        if not gate.get("passed", False):
            reasons.append("Stage-L calibration failed its coverage gate.")
        if ctx["is_sme"]:
            reasons.append("SME issue (calibration is mainboard-only).")
        # The calibration covers quotes taken on the eve of listing (2026 holdout: median 5 days early). A quote
        # taken before or during bidding, or more than 7 days before listing, is outside it: shown, not forecast.
        if q["timing"] in ("pre_open", "bidding"):
            reasons.append(f"GMP quote timing is '{q['timing']}': calibration covers listing-eve quotes only; "
                           "re-run after the issue closes with a fresh quote.")
        elif gv.stale_days is not None and gv.stale_days > 7:
            reasons.append(f"GMP quote is {gv.stale_days} days before listing (calibration covers listing-eve quotes).")
        tr = dict(base["track_record"])
        if ctx["listed"]:
            end = self.art_l.get("train_end")
            if ipo.listing_date and end and ipo.listing_date <= end:
                warnings.append("Historical IPO inside the calibration period: its own outcome may be in the calibration set.")
            else:
                warnings.append("Listed after the calibration period: this is an out-of-time check, not fitted on this IPO.")
            if ctx["listing_open"] and q["ref"]:
                tr["realised_listing_gain"] = round(ctx["listing_open"] / q["ref"] - 1, 4)
        base["track_record"] = tr
        ok = not reasons
        return PredictionOut(
            **base,
            method="Listing-eve distribution anchored on the UNOFFICIAL grey-market premium: GMP-implied log return plus "
                   "its historical error distribution, scaled by |GMP| (hot issues miss by more)." + method_extra,
            evidence_status="sufficient" if ok else "insufficient", insufficient_reasons=reasons, point_forecast_shown=ok,
            median_gain=round(d["median"], 4), mean_gain=round(d["mean"], 4), interval80=d["interval80"],
            quantiles=d["quantiles"], probabilities=d["probabilities"], distribution=d["distribution"],
            expected_listing_price=round(q["ref"] * (1 + d["median"]), 2),
            baselines={"raw_gmp_implied": round(q["mid"] / q["ref"], 4)}, gmp=gv,
            warnings=warnings + gv.warnings)


# ============================================================================ performance tables
def _cov(rep: dict, nominal: float) -> float | None:
    return next((c["empirical"] for c in rep["coverage"] if c["nominal"] == nominal), None)


def _prob(rep: dict, ev: str = "gain_gt_0") -> dict:
    return next((p for p in rep["probabilities"] if p["event"] == ev), {})


def _method_row(name: str, rep: dict, **extra) -> dict:
    p0 = _prob(rep)
    return {"method": name, "n": rep["crps"]["n"], "coverage50": _cov(rep, 0.5), "coverage80": _cov(rep, 0.8),
            "coverage90": _cov(rep, 0.9), "crps_skill_vs_climatology": rep["crps"]["crps_skill"],
            "crps_skill_ci95": rep["crps"]["crps_skill_ci95"], "brier_skill_gain_gt_0": p0.get("brier_skill"),
            "brier_skill_ci95": p0.get("brier_skill_ci95"), "ece_gain_gt_0": p0.get("ece"),
            "mae_median": rep["point"]["mae_median"], **extra}


def _prob_rows(rep: dict) -> list[dict]:
    return [{k: v for k, v in p.items() if k != "reliability"} for p in rep["probabilities"]]


def _cov_rows(rep: dict, method: str) -> list[dict]:
    return [{"method": method, "nominal": c["nominal"], "empirical": c["empirical"], "n": c["n"],
             "median_width": c["median_width"]} for c in rep["coverage"]]


def _year_rows(rep: dict) -> list[dict]:
    cov80 = next(c["by_year"] for c in rep["coverage"] if c["nominal"] == 0.8)
    cov50 = next(c["by_year"] for c in rep["coverage"] if c["nominal"] == 0.5)
    mae = rep["point"]["by_year_mae_median"]
    return [{"year": int(y), "coverage50": cov50.get(y), "coverage80": cov80.get(y), "mae_median": mae.get(y)}
            for y in sorted(cov80, key=int)]


def _flat_b(b: dict) -> dict:
    labels = {"lean_ens|normalised": "SERVED: lean ensemble, normalised online conformal",
              "lean_ens|unnormalised": "ablation: lean ensemble, unnormalised (M1-style)",
              "lean_ens|normalised_recency": "ablation: lean ensemble, recency-weighted calibration",
              "lean_ens|mondrian_regime": "ablation: lean ensemble, calibration by market regime",
              "full_ens|normalised": "comparison: full M1 features incl. market data (not servable live)",
              "sub_ols|normalised": "baseline: subscription-only OLS"}
    pooled = [_method_row(labels.get(k, k), v, mae_gain_vs_sub_ols=v["point"].get("mae_gain_vs_ref"),
                          mae_gain_ci95=v["point"].get("mae_gain_vs_ref_ci95")) for k, v in b["methods"].items()]
    prim = b["methods"]["lean_ens|normalised"]
    reg = b["regime"]
    cov_reg = reg["coverage80_by_regime_pooled_cpd"]
    by_regime = [{**d, "coverage80_served_model": cov_reg.get(d["regime"], {}).get("coverage80")} for d in reg["describe"]]
    rel = _prob(prim).get("reliability", [])
    return {"pooled": pooled, "by_year": _year_rows(prim), "by_regime": by_regime,
            "probabilities": _prob_rows(prim), "coverage": _cov_rows(prim, "served"), "reliability": rel,
            "gate": b["gate"],
            "findings": [
                f"Served model probabilities beat climatology: Brier skill (gain>0) {_prob(prim).get('brier_skill')} "
                f"CI {_prob(prim).get('brier_skill_ci95')}.",
                f"80% intervals covered {_cov(prim, 0.8)} of outcomes out of sample (M1 under-covered at 0.75 with "
                "in-sample-style residuals); 50% intervals cover less than nominal — see by-year table.",
                f"Regime conditioning adopted: {reg['adopted']} (gate: {reg['gate']}).",
                "Point accuracy vs subscription-only OLS is not significantly better; most of the skill comes from "
                "final subscription."]}


def _flat_a(a: dict) -> dict:
    m = a["model_vs_climatology"]
    pooled = [_method_row("ML ensemble (pre-subscription features)", m),
              {"method": "trailing-5y base rates vs all-history base rates", **a["climatology_5y_vs_all"]}]
    cov = [{"method": "all-history base rates", **{k: c[k] for k in ("nominal", "empirical", "n", "median_width")}}
           for c in a["climatology_all"]["coverage"]]
    if "climatology_5y" in a:
        cov += [{"method": "trailing-5y base rates", **{k: c[k] for k in ("nominal", "empirical", "n", "median_width")}}
                for c in a["climatology_5y"]["coverage"]]
    return {"pooled": pooled, "probabilities": _prob_rows(m), "coverage": cov,
            "reliability": _prob(m).get("reliability", []), "gate": a["gate"],
            "base_rate_window": a.get("base_rate_window"),
            "findings": ["No pre-subscription model beat base rates out of sample, so Stage A shows base rates "
                         "and analogues only (no point forecast).",
                         "All-history base rates were badly calibrated (80% band covered "
                         f"{next(c['empirical'] for c in a['climatology_all']['coverage'] if c['nominal'] == 0.8)}): "
                         "IPO outcomes drift across years."]}


def _flat_l(l: dict) -> dict:
    raw = l["raw_gmp"]
    pooled = [_method_row("SERVED: raw GMP + normalised error distribution", raw, raw_gmp_point_mae=l["raw_gmp_point_mae"]),
              _method_row("ablation: raw GMP + unnormalised errors", l["raw_gmp_unnormalised"])]
    ec = l["error_correction"]
    pooled.append({"method": "challenger: GMP error-correction model", "n": ec["test"]["n"],
                   "mae_gain_vs_raw_gmp": ec["test"]["mean_improvement"], "mae_gain_ci95": ec["test"]["ci95"],
                   "gate_passed": ec["passed"]})
    hold = [{"segment": k, **{kk: vv for kk, vv in v.items() if kk != "rows"}}
            for k, v in l["holdout_2026_iposcouter"]["segments"].items()]
    return {"pooled": pooled, "by_year": _year_rows(raw), "probabilities": _prob_rows(raw),
            "coverage": _cov_rows(raw, "served"), "reliability": _prob(raw).get("reliability", []),
            "holdout_2026": hold, "holdout_attribution": l["holdout_2026_iposcouter"]["attribution"],
            "l_vs_b_same_ipos": l.get("l_vs_b_same_ipos"), "gate": l["gate"],
            "known_limitations": l["known_limitations"]}


def _gmp_study(l: dict, m1: dict | None) -> dict:
    lb = l.get("l_vs_b_same_ipos") or {}
    ec = l["error_correction"]
    return {"summary": [
        f"At listing eve, the GMP-anchored distribution beats our post-subscription model on the same IPOs "
        f"(mean Brier {lb.get('brier_mean_L')} vs {lb.get('brier_mean_B')}, n={lb.get('n')}).",
        f"A model that corrects GMP's error did not pass its gate (MAE gain {ec['test']['mean_improvement']}, "
        f"CI {ec['test']['ci95']}), so GMP stays the anchor and is never silently blended.",
        "What the platform adds: calibrated probabilities and intervals around GMP (hot issues get wider bands), "
        "staleness and tracker-count warnings, and an honest track record.",
        f"Out-of-time check on 2026 listings (IPO Scouter, CC BY 4.0): see stage L holdout table."],
        "m1_benchmark": m1}
