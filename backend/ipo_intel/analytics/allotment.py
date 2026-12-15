"""Retail allotment probability (an ESTIMATE) and expected listing value per application.

Assumptions (stated, not hidden):
* Retail oversubscribed: SEBI minimum-lot lottery. Each winning applicant gets one lot, so the chance is
  (lots available) / (valid applications) and does NOT rise with the number of lots applied for.
* If the application count and retail lots on offer are both known: p = min(1, lots_available / applications).
* Otherwise p = min(1, 1 / retail_times_subscribed). This treats subscription multiple as applications/lots,
  which overstates the chance when many applicants bid for several lots (times_subscribed counts shares).
* Retail undersubscribed (<= 1x): p = 1 (every valid bid is allotted in full).
Applications may be rejected or withdrawn, UPI mandates can fail; none of that is modelled.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ipo_intel.contracts import DataClassT, PredictionOut


class AllotmentEstimate(BaseModel):
    probability: float | None
    method: str
    assumptions: list[str] = Field(default_factory=list)
    data_class: DataClassT = "estimate"
    reason: str | None = None


def estimate_retail_allotment(retail_times_subscribed: float | None, *, lots_applied: int = 1,
                              applications: int | None = None, retail_lots_available: int | None = None) -> AllotmentEstimate:
    if lots_applied < 1:
        return AllotmentEstimate(probability=None, method="n/a", reason="lots_applied must be >= 1")
    if applications is not None and applications > 0 and retail_lots_available is not None and retail_lots_available > 0:
        p = min(1.0, retail_lots_available / applications)
        return AllotmentEstimate(probability=p, method="min(1, retail_lots_available / applications)",
                                 assumptions=["one lot per winning applicant (lottery)", "all applications valid",
                                              "probability independent of lots_applied"])
    t = retail_times_subscribed
    if t is None or t < 0:
        return AllotmentEstimate(probability=None, method="n/a", reason="retail subscription multiple unknown")
    p = 1.0 if t <= 1.0 else min(1.0, 1.0 / t)
    return AllotmentEstimate(probability=p, method="min(1, 1 / retail_times_subscribed)",
                             assumptions=["subscription multiple used as applications/lots (overstates odds if many bid several lots)",
                                          "undersubscribed retail book => full allotment", "probability independent of lots_applied"])


def retail_allotment_probability(retail_times_subscribed: float | None, *, lots_applied: int = 1,
                                 applications: int | None = None, retail_lots_available: int | None = None) -> float | None:
    """Approximate probability of receiving an allotment (data_class 'estimate'). None if unknown."""
    return estimate_retail_allotment(retail_times_subscribed, lots_applied=lots_applied, applications=applications,
                                     retail_lots_available=retail_lots_available).probability


# ------------------------------------------------------------------------------ expected value
def _p_loss_from_quantiles(q: dict[str, float]) -> float | None:
    pts = sorted((int(k[1:]) / 100, v) for k, v in q.items() if k.startswith("q") and k[1:].isdigit())
    for (p0, v0), (p1, v1) in zip(pts, pts[1:]):
        if v0 <= 0 <= v1 and v1 > v0:
            return p0 + (0 - v0) / (v1 - v0) * (p1 - p0)
    return None


def expected_listing_value(pred: PredictionOut, *, lot_size: int, issue_price: float, p_allot: float | None) -> dict[str, Any]:
    """Expected outcome per lot and per application from a PredictionOut. Gains are listing-OPEN simple returns
    versus issue price (the model target), before brokerage/taxes/opportunity cost, assuming sale at listing."""
    out: dict[str, Any] = {"expected_gain_fraction": None, "expected_gain_per_lot_inr": None, "p_loss": None,
                           "p_allot": p_allot, "expected_value_per_application_inr": None, "lot_value_inr": None,
                           "basis": None, "data_class": "derived", "warnings": [], "reason": None}
    if lot_size <= 0 or issue_price <= 0:
        out["reason"] = "lot_size and issue_price must be positive"
        return out
    out["lot_value_inr"] = lot_size * issue_price
    if pred.evidence_status != "sufficient":
        out["reason"] = "prediction evidence insufficient: " + ("; ".join(pred.insufficient_reasons) or "no reason given")
        return out
    e: float | None = None
    if pred.distribution:
        tot = sum(b.prob for b in pred.distribution)
        if tot <= 0:
            out["warnings"].append("distribution has no mass; ignored")
        else:
            if abs(tot - 1) > 0.05:
                out["warnings"].append(f"distribution mass {tot:.3f} != 1; renormalised")
            e = sum(b.gain * b.prob for b in pred.distribution) / tot
            out["p_loss_distribution"] = sum(b.prob for b in pred.distribution if b.gain < 0) / tot
            out["basis"] = "distribution"
    if e is None and pred.mean_gain is not None:
        e, out["basis"] = pred.mean_gain, "mean_gain"
    if e is None and pred.quantiles:
        vals = list(pred.quantiles.values())
        e, out["basis"] = sum(vals) / len(vals), "quantile_mean_approx"
        out["warnings"].append("expectation approximated by the mean of supplied quantiles")
    pl = pred.probabilities.get("loss")
    if pl is None:
        pl = out.pop("p_loss_distribution", None) if pred.distribution else None
    else:
        out.pop("p_loss_distribution", None)
    if pl is None and pred.quantiles:
        pl = _p_loss_from_quantiles(pred.quantiles)
    out.pop("p_loss_distribution", None)
    out["p_loss"] = pl
    if e is None:
        out["reason"] = "prediction carries no distribution, mean or quantiles"
        return out
    if not pred.point_forecast_shown:
        out["warnings"].append("stage has no demonstrated skill: figures reflect base rates, not a forecast for this issue")
    out["expected_gain_fraction"] = e
    out["expected_gain_per_lot_inr"] = e * lot_size * issue_price
    if p_allot is None:
        out["warnings"].append("allotment probability unknown: per-application value not computed")
    else:
        out["expected_value_per_application_inr"] = p_allot * out["expected_gain_per_lot_inr"]
    return out
