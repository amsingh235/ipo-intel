"""Rule-based axis assessments, rule set 'ax:v1'. Axes follow contracts.AxisAssessment:
business_quality (incl. financial quality), valuation, governance_forensics (incl. issue structure and red flags),
listing_outlook (demand/subscription, plus a prediction if supplied), post_listing_outlook, summary.

Each axis scores a few documented checks in [0,1]; the score is their mean. With fewer than the required
number of checks computable the label is 'insufficient_evidence' (score None, insufficient=True): never a guess.
Labels: strong >= 0.67, adequate >= 0.40, else weak. Scores are rule outputs, not probabilities.
"""
from __future__ import annotations

from typing import Callable

from ipo_intel.analytics.red_flags import RULE_AXIS, RULES, Env, _frac, _ofs_share
from ipo_intel.analytics.types import IssueContext, PeerComparison, RedFlag, ValuationResult
from ipo_intel.analytics.valuation import peer_comparison
from ipo_intel.contracts import AxisAssessment, Evidence, PredictionOut

RULE_VERSION = "ax:v1"
INSUFFICIENT = "insufficient_evidence"
_SEV_PENALTY = {"info": 0.0, "watch": 0.15, "concern": 0.30, "severe": 0.5}


def score_label(score: float) -> str:
    return "strong" if score >= 0.67 else "adequate" if score >= 0.40 else "weak"


def _ladder(v: float, cuts: tuple[float, float, float], reverse: bool = False) -> float:
    """Map v to {0, 0.33, 0.67, 1} using ascending cut points (reverse: lower is better)."""
    s = sum(v >= c for c in cuts) / len(cuts)
    return 1 - s if reverse else s


def _finish(axis: str, checks: list[tuple[str, float, str]], missing: list[str], need: int, ev: list[Evidence],
            penalties: list[str] | None = None, cap_adequate: str | None = None, extra_pen: float = 0.0) -> AxisAssessment:
    if len(checks) < need:
        return AxisAssessment(axis=axis, label=INSUFFICIENT, score=None, rule_version=RULE_VERSION, insufficient=True,  # type: ignore[arg-type]
                              rationale=f"Only {len(checks)} of the minimum {need} required checks could be computed. Missing: "
                                        + "; ".join(missing), evidence=ev)
    score = max(0.0, sum(c[1] for c in checks) / len(checks) - extra_pen)
    lab = score_label(score)
    notes = []
    if cap_adequate and lab == "strong":
        lab, notes = "adequate", [cap_adequate]
    rat = "; ".join(f"{n}: {d} -> {s:.2f}" for n, s, d in checks)
    if penalties:
        rat += ". Red-flag penalties: " + ", ".join(penalties)
    if notes:
        rat += ". Capped at adequate: " + notes[0]
    if missing:
        rat += ". Not evaluated: " + "; ".join(missing)
    return AxisAssessment(axis=axis, label=lab, score=round(score, 3), rule_version=RULE_VERSION, rationale=rat,  # type: ignore[arg-type]
                          evidence=ev, insufficient=False)


def _ev(ctx: IssueContext, title: str) -> list[Evidence]:
    return [Evidence(source_id=ctx.source_id, title=f"{RULE_VERSION} {title}", verification="recomputed")]


def business_quality(env: Env, ctx: IssueContext) -> AxisAssessment:
    r, checks, missing = env.ratios, [], []

    def add(name: str, key: str, cuts: tuple[float, float, float], fmt: str, reverse: bool = False) -> None:
        v = r[key].value
        if v is None:
            missing.append(f"{name} ({', '.join(r[key].missing) or r[key].note})")
        else:
            checks.append((name, _ladder(v, cuts, reverse), fmt.format(v)))

    add("revenue growth (CAGR)", "revenue_cagr", (0.0, 0.10, 0.20), "{:.1%}")
    add("PAT margin", "pat_margin", (0.0, 0.05, 0.12), "{:.1%}")
    add("ROCE", "roce", (0.05, 0.12, 0.20), "{:.1%}")
    add("cash conversion (3y CFO/EBITDA)", "cfo_to_ebitda_3y", (0.3, 0.6, 0.9), "{:.2f}x")
    add("leverage (D/E)", "debt_to_equity", (0.5, 1.0, 2.0), "{:.2f}x", reverse=True)
    add("interest cover", "interest_cover", (1.5, 3.0, 6.0), "{:.1f}x")
    return _finish("business_quality", checks, missing, 3, _ev(ctx, "business & financial quality"))


def valuation_axis(ctx: IssueContext, val: ValuationResult | None, env: Env) -> AxisAssessment:
    ev = _ev(ctx, "valuation vs peers")
    if val is None:
        return _finish("valuation", [], ["valuation result not supplied"], 1, ev)
    comp: PeerComparison = peer_comparison(val, ctx.peers)
    checks, missing = [], []
    for m in ("pe", "ev_ebitda", "pb", "ev_sales"):
        c = comp.comparisons[m]
        if c.premium_pct is None or c.n_peers < 3:
            missing.append(f"{m} vs peers ({c.reason or f'only {c.n_peers} peers'})")
            continue
        pr = c.premium_pct
        sc = 1.0 if pr <= -10 else 0.67 if pr <= 10 else 0.33 if pr <= 30 else 0.0
        checks.append((f"{m} premium to peer median", sc, f"{pr:+.0f}% (n={c.n_peers})"))
    cap = "peer set is issuer-selected (RHP basis for issue price)" if comp.issuer_selected else None
    return _finish("valuation", checks, missing, 1, ev, cap_adequate=cap)


def governance_forensics(env: Env, ctx: IssueContext, flags: list[RedFlag]) -> AxisAssessment:
    checks, missing = [], []
    if ctx.promoter_holding_post is not None:
        p = _frac(ctx.promoter_holding_post)
        checks.append(("promoter holding post-issue", _ladder(p, (0.25, 0.35, 0.51)), f"{p:.0%}"))
    else:
        missing.append("promoter_holding_post")
    s = _ofs_share(ctx)
    if s is not None:
        checks.append(("OFS share of issue", _ladder(s, (0.25, 0.5, 0.75), reverse=True), f"{s:.0%}"))
    else:
        missing.append("ofs share")
    if ctx.auditor_changed is not None or ctx.auditor_qualification is not None:
        bad = bool(ctx.auditor_qualification) * 2 + bool(ctx.auditor_changed)
        checks.append(("auditor", {0: 1.0, 1: 0.4}.get(bad, 0.0), "qualification" if ctx.auditor_qualification else "changed" if ctx.auditor_changed else "no change/qualification"))
    else:
        missing.append("auditor facts")
    if ctx.litigation_count is not None:
        checks.append(("litigation count", _ladder(ctx.litigation_count, (10, 30, 50), reverse=True), str(ctx.litigation_count)))
    else:
        missing.append("litigation_count")
    if ctx.use_of_proceeds_cr is not None and ctx.fresh_issue_cr and "debt_repayment" in ctx.use_of_proceeds_cr:
        d = ctx.use_of_proceeds_cr["debt_repayment"] / ctx.fresh_issue_cr
        checks.append(("debt repayment share of fresh issue", _ladder(d, (0.25, 0.5, 0.75), reverse=True), f"{d:.0%}"))
    else:
        missing.append("use of proceeds")
    pen_ids = [f for f in flags if RULE_AXIS.get(f.rule_id) in ("governance", "structure")]
    pen = min(0.6, sum(_SEV_PENALTY[f.severity] for f in pen_ids))
    return _finish("governance_forensics", checks, missing, 2, _ev(ctx, "governance, issue structure, red flags"),
                   penalties=[f"{f.rule_id}({f.severity})" for f in pen_ids], extra_pen=pen)


def listing_outlook(ctx: IssueContext, pred: PredictionOut | None) -> AxisAssessment:
    checks, missing = [], []
    for name, v, cuts in (("QIB subscription", ctx.qib_times, (1.0, 10.0, 50.0)), ("NII subscription", ctx.nii_times, (1.0, 5.0, 25.0)),
                          ("retail subscription", ctx.retail_times, (1.0, 2.0, 8.0)), ("total subscription", ctx.total_times, (1.0, 10.0, 40.0))):
        if v is None:
            missing.append(name)
        else:
            checks.append((name, _ladder(v, cuts), f"{v:.1f}x"))
    note = "" if ctx.subscription_final else " (subscription may not be final)"
    a = _finish("listing_outlook", checks, missing, 2, _ev(ctx, "demand/subscription"))
    if pred is not None and pred.evidence_status == "sufficient" and pred.point_forecast_shown and pred.probabilities.get("gain_gt_0") is not None:
        pg = pred.probabilities["gain_gt_0"]
        pc = ("model P(listing gain > 0)", pg if pg >= 0 else 0.0, f"{pg:.0%} from {pred.model_id}")
        checks.append(pc)
        a = _finish("listing_outlook", checks, missing, 2, _ev(ctx, "demand/subscription + prediction"))
    elif pred is not None and not a.insufficient:
        a.rationale += f". Prediction not used: evidence {pred.evidence_status}, point forecast shown={pred.point_forecast_shown}"
    if not a.insufficient and note:
        a.rationale += note
    return a


def post_listing_outlook(ctx: IssueContext) -> AxisAssessment:
    return AxisAssessment(axis="post_listing_outlook", label=INSUFFICIENT, score=None, rule_version=RULE_VERSION, insufficient=True,
                          rationale="No post-listing data (price history, results, lock-in expiries) is evaluated by this rule set.",
                          evidence=_ev(ctx, "post-listing"))


def summary(axes: list[AxisAssessment], flags: list[RedFlag], ctx: IssueContext) -> AxisAssessment:
    scored = [a for a in axes if a.score is not None]
    n_sev = sum(f.severity in ("concern", "severe") for f in flags)
    if len(scored) < 2:
        return AxisAssessment(axis="summary", label=INSUFFICIENT, score=None, rule_version=RULE_VERSION, insufficient=True,
                              rationale=f"Only {len(scored)} axis/axes could be scored; at least 2 needed.", evidence=_ev(ctx, "summary"))
    sc = sum(a.score for a in scored if a.score is not None) / len(scored)
    lab = score_label(sc)
    if n_sev >= 2 and lab == "strong":
        lab = "adequate"
    rat = "; ".join(f"{a.axis}={a.label}" for a in axes) + f". Concern/severe red flags: {n_sev}."
    return AxisAssessment(axis="summary", label=lab, score=round(sc, 3), rule_version=RULE_VERSION,
                          rationale="Unweighted mean of scored axes (" + rat + ") A research label, not advice.", evidence=_ev(ctx, "summary"))


def assess_axes(ctx: IssueContext, valuation: ValuationResult | None, flags: list[RedFlag],
                prediction: PredictionOut | None = None) -> list[AxisAssessment]:
    env = Env(ctx)
    axes = [business_quality(env, ctx), valuation_axis(ctx, valuation, env), governance_forensics(env, ctx, flags),
            listing_outlook(ctx, prediction), post_listing_outlook(ctx)]
    axes.append(summary(axes, flags, ctx))
    return axes
