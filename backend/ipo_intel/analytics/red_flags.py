"""Rule-based red-flag engine, rule set 'rf:v1'. Pure code over IssueContext.

A rule that cannot be evaluated because inputs are missing emits no flag; it is listed in
`RedFlagReport.not_evaluated` with the missing inputs. A flag is a prompt to look, not a verdict.
Thresholds are documented per rule (threshold + rationale) and are judgement calls, not regulatory limits,
except where a rationale says otherwise. They are not fitted to outcomes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable

from ipo_intel.analytics.ratios import Table, compute_ratios
from ipo_intel.analytics.taxonomy import canonical_sector, is_financial_sector
from ipo_intel.analytics.types import IssueContext, NotEvaluated, RedFlag, RedFlagReport
from ipo_intel.contracts import Evidence

RULE_VERSION = "rf:v1"


@dataclass
class Hit:
    detail: str
    value: float | None = None
    severity: str | None = None


@dataclass
class Miss:
    missing: list[str]


@dataclass
class Ok:
    pass


Outcome = Hit | Miss | Ok


@dataclass
class Rule:
    rule_id: str
    title: str
    axis: str                  # governance | financial | structure | valuation  (used by assessments)
    severity: str              # default severity
    threshold: str             # human-readable threshold
    rationale: str
    fn: Callable[["Env"], Outcome]
    lines: tuple[str, ...] = field(default_factory=tuple)   # line items whose document evidence is attached


class Env:
    """Lazy per-issue computations shared by the rules."""

    def __init__(self, ctx: IssueContext):
        self.ctx = ctx
        self.table = Table(ctx.lines)
        self.ratios = compute_ratios(ctx.lines)

    def ratio(self, name: str) -> float | None:
        return self.ratios[name].value

    def miss(self, name: str) -> list[str]:
        return self.ratios[name].missing or [f"{name} (not computable: {self.ratios[name].note})"]


def _frac(x: float) -> float:
    return x / 100.0 if x > 1.0 else x


def _ofs_share(c: IssueContext) -> float | None:
    if c.ofs_fraction is not None:
        return _frac(c.ofs_fraction)
    if c.ofs_cr is not None and c.fresh_issue_cr is not None and (c.ofs_cr + c.fresh_issue_cr) > 0:
        return c.ofs_cr / (c.ofs_cr + c.fresh_issue_cr)
    if c.ofs_cr is not None and c.issue_size_cr:
        return c.ofs_cr / c.issue_size_cr
    return None


# ------------------------------------------------------------------------------ rules
def r_ofs(e: Env) -> Outcome:
    s = _ofs_share(e.ctx)
    if s is None:
        return Miss(["ofs_fraction or (ofs_cr and fresh_issue_cr)"])
    if s > 0.75:
        return Hit(f"Offer for sale is {s:.0%} of the issue: most proceeds go to selling shareholders, not the company.", s,
                   "concern" if s > 0.9 else None)
    return Ok()


def r_promoter(e: Env) -> Outcome:
    p = e.ctx.promoter_holding_post
    if p is None:
        return Miss(["promoter_holding_post"])
    p = _frac(p)
    return Hit(f"Promoters hold {p:.1%} after the issue (below 35%).", p) if p < 0.35 else Ok()


def r_recv_days(e: Env) -> Outcome:
    v = e.ratio("receivable_days_change")
    if v is None:
        return Miss(e.miss("receivable_days_change"))
    return Hit(f"Receivable days rose {v:.0%} over the period (series: {e.ratios['receivable_days_change'].inputs.get('series')}).", v) if v > 0.30 else Ok()


def r_cfo_ebitda(e: Env) -> Outcome:
    r = e.ratios["cfo_to_ebitda_3y"]
    if r.value is None:
        return Miss(r.missing or [f"cfo_to_ebitda_3y ({r.note})"])
    return Hit(f"Three-year cumulative CFO/EBITDA is {r.value:.2f}: profits convert poorly into cash.", r.value) if r.value < 0.5 else Ok()


def r_rpt(e: Env) -> Outcome:
    rp, (rev, _) = e.table.get("related_party_revenue", 0), e.table.revenue(0)
    miss = (["related_party_revenue"] if rp is None else []) + (["revenue"] if rev is None else [])
    if miss:
        return Miss(miss)
    from ipo_intel.analytics.ratios import pair
    p = pair(rp, rev)
    if p is None or p[1] <= 0:
        return Miss(["comparable units for related_party_revenue and revenue"])
    s = p[0] / p[1]
    return Hit(f"Revenue from related parties is {s:.1%} of revenue.", s, "concern" if s > 0.25 else None) if s > 0.10 else Ok()


def r_contingent(e: Env) -> Outcome:
    from ipo_intel.analytics.ratios import pair
    cl, nw = e.table.get("contingent_liabilities", 0), e.table.get("net_worth", 0)
    miss = (["contingent_liabilities"] if cl is None else []) + (["net_worth"] if nw is None else [])
    if miss:
        return Miss(miss)
    p = pair(cl, nw)
    if p is None:
        return Miss(["comparable units for contingent_liabilities and net_worth"])
    if p[1] <= 0:
        return Hit("Net worth is not positive while contingent liabilities exist.", None, "severe")
    s = p[0] / p[1]
    return Hit(f"Contingent liabilities are {s:.0%} of net worth.", s, "severe" if s > 1.0 else None) if s > 0.5 else Ok()


def r_preipo(e: Env) -> Outcome:
    c = e.ctx
    miss = [m for m, v in (("pre_ipo_placements", c.pre_ipo_placements), ("open_date", c.open_date),
                           ("price_band_low", c.price_band_low)) if v is None]
    if miss:
        return Miss(miss)
    assert c.pre_ipo_placements is not None and c.open_date and c.price_band_low
    worst = None
    for pl in c.pre_ipo_placements:
        if c.open_date - timedelta(days=365) <= pl.on <= c.open_date and pl.price < 0.70 * c.price_band_low:
            d = 1 - pl.price / c.price_band_low
            worst = d if worst is None else max(worst, d)
    return Hit(f"A pre-IPO allotment within 12 months was priced {worst:.0%} below the band low.", worst) if worst is not None else Ok()


def r_cfo_neg(e: Env) -> Outcome:
    cfo, pat = e.table.get("cfo", 0), e.table.get("pat", 0)
    miss = (["cfo"] if cfo is None else []) + (["pat"] if pat is None else [])
    if miss:
        return Miss(miss)
    assert cfo and pat
    return Hit("Operating cash flow is negative in the latest year while restated PAT is positive.", cfo.raw) if cfo.raw < 0 < pat.raw else Ok()


def r_concentration(e: Env) -> Outcome:
    c = e.ctx
    if c.top_customer_share is None and c.top5_customer_share is None:
        return Miss(["top_customer_share or top5_customer_share"])
    t1 = _frac(c.top_customer_share) if c.top_customer_share is not None else None
    t5 = _frac(c.top5_customer_share) if c.top5_customer_share is not None else None
    if (t1 is not None and t1 > 0.25) or (t5 is not None and t5 > 0.60):
        return Hit(f"Revenue concentration: top customer {t1 if t1 is None else format(t1, '.0%')}, top five {t5 if t5 is None else format(t5, '.0%')}.", t1 if t1 is not None else t5)
    return Ok()


def r_debt_use(e: Env) -> Outcome:
    c = e.ctx
    if c.use_of_proceeds_cr is None or c.fresh_issue_cr is None:
        return Miss([m for m, v in (("use_of_proceeds_cr", c.use_of_proceeds_cr), ("fresh_issue_cr", c.fresh_issue_cr)) if v is None])
    if c.fresh_issue_cr <= 0:
        return Ok()
    debt = c.use_of_proceeds_cr.get("debt_repayment")
    if debt is None:
        return Miss(["use_of_proceeds_cr.debt_repayment"])
    s = debt / c.fresh_issue_cr
    return Hit(f"{s:.0%} of the fresh issue is earmarked for debt repayment.", s) if s > 0.5 else Ok()


def r_small_fresh(e: Env) -> Outcome:
    c = e.ctx
    if c.fresh_issue_cr is None or c.ofs_cr is None:
        return Miss([m for m, v in (("fresh_issue_cr", c.fresh_issue_cr), ("ofs_cr", c.ofs_cr)) if v is None])
    if c.fresh_issue_cr <= 100 and c.ofs_cr >= 200 and c.ofs_cr >= 3 * c.fresh_issue_cr:
        return Hit(f"Fresh issue is only Rs {c.fresh_issue_cr:.0f} cr against an OFS of Rs {c.ofs_cr:.0f} cr.", c.ofs_cr / max(c.fresh_issue_cr, 1e-9) if c.fresh_issue_cr else None)
    return Ok()


def r_margin_jump(e: Env) -> Outcome:
    best = None
    any_series = False
    for name in ("ebitda_margin", "pat_margin"):
        s = e.ratios[name].inputs.get("series") or {}
        vals = [v for v in s.values() if v is not None]
        if len(vals) >= 2 and e.ratios[name].value is not None:
            any_series = True
            labels = [p.label for p in e.table.periods]
            cur, prev = s.get(labels[0]), s.get(labels[1]) if len(labels) > 1 else None
            if cur is not None and prev is not None and cur - prev > 0.08:
                best = (name, cur - prev) if best is None or cur - prev > best[1] else best
    if best:
        return Hit(f"{best[0]} jumped {best[1] * 100:.1f} percentage points in the latest year (possible window dressing before the IPO).", best[1])
    if not any_series:
        return Miss(["ebitda or pat, with revenue, for >=2 annual periods"])
    return Ok()


def r_auditor(e: Env) -> Outcome:
    c = e.ctx
    if c.auditor_changed is None and c.auditor_qualification is None:
        return Miss(["auditor_changed", "auditor_qualification"])
    if c.auditor_qualification:
        return Hit("The auditor's report contains a qualification.", 1.0, "severe")
    if c.auditor_changed:
        return Hit("The statutory auditor changed in the period covered.", 1.0)
    return Ok()


def r_lit_count(e: Env) -> Outcome:
    n = e.ctx.litigation_count
    if n is None:
        return Miss(["litigation_count"])
    return Hit(f"{n} outstanding litigation proceedings disclosed.", float(n)) if n > 50 else Ok()


def r_lit_amount(e: Env) -> Outcome:
    c = e.ctx
    nw = e.table.get("net_worth", 0)
    if c.litigation_amount_cr is None or nw is None or nw.cr is None:
        return Miss([m for m, ok in (("litigation_amount_cr", c.litigation_amount_cr is not None), ("net_worth (known unit)", nw is not None and nw.cr is not None)) if not ok])
    if nw.cr <= 0:
        return Hit("Net worth is not positive while litigation exposure exists.", None, "severe")
    s = c.litigation_amount_cr / nw.cr
    return Hit(f"Disclosed litigation amount is {s:.0%} of net worth.", s) if s > 0.25 else Ok()


def r_loss(e: Env) -> Outcome:
    pat = e.table.get("pat", 0)
    if pat is None:
        return Miss(["pat"])
    return Hit("The issuer reported a restated loss in the latest period.", pat.raw) if pat.raw < 0 else Ok()


def r_leverage(e: Env) -> Outcome:
    fin = is_financial_sector(e.ctx.sector)
    if fin is None:
        return Miss(["sector (leverage norms differ for financials)"])
    if fin:
        return Ok()   # deposits/borrowings are the product; D/E is not a red flag for lenders
    v = e.ratio("debt_to_equity")
    if v is None:
        return Miss(e.miss("debt_to_equity"))
    return Hit(f"Debt/equity is {v:.2f}x.", v) if v > 2.0 else Ok()


def r_cover(e: Env) -> Outcome:
    v = e.ratio("interest_cover")
    if v is None:
        return Miss(e.miss("interest_cover"))
    return Hit(f"Interest cover is {v:.2f}x.", v) if v < 1.5 else Ok()


def r_rev_decline(e: Env) -> Outcome:
    v = e.ratio("revenue_growth_yoy")
    if v is None:
        return Miss(e.miss("revenue_growth_yoy"))
    return Hit(f"Revenue fell {abs(v):.0%} in the latest year.", v) if v < 0 else Ok()


RULES: list[Rule] = [
    Rule("OFS_SHARE_HIGH", "Offer for sale dominates the issue", "structure", "watch", "OFS / (fresh + OFS) > 75%",
         "Proceeds go to existing holders rather than the business; weaker growth-funding case. Severity concern above 90%.", r_ofs),
    Rule("PROMOTER_POST_LOW", "Low promoter holding after the issue", "governance", "watch", "promoter post-issue holding < 35%",
         "Thin promoter skin in the game after listing; also near levels where control and takeover issues arise.", r_promoter),
    Rule("RECEIVABLE_DAYS_UP", "Receivable days rising sharply", "financial", "watch", "receivable days up > 30% from oldest to latest annual period",
         "Revenue recognised faster than cash is collected can signal aggressive recognition or weaker customers.", r_recv_days, ("trade_receivables",)),
    Rule("CFO_EBITDA_LOW_3Y", "Weak cash conversion over three years", "financial", "concern", "sum(CFO)/sum(EBITDA) over 3 latest years < 0.5",
         "Persistently low cash conversion questions earnings quality. Needs three annual periods.", r_cfo_ebitda, ("cfo", "ebitda")),
    Rule("RPT_REVENUE_HIGH", "High related-party revenue", "governance", "concern", "related-party revenue / revenue > 10% (concern > 25%)",
         "Revenue dependent on group entities is harder to verify and may not be arm's length.", r_rpt, ("related_party_revenue",)),
    Rule("CONTINGENT_LIAB_HIGH", "Contingent liabilities large vs net worth", "governance", "concern", "contingent liabilities / net worth > 50% (severe > 100%)",
         "Potential claims could consume a large share of book equity.", r_contingent, ("contingent_liabilities", "net_worth")),
    Rule("PREIPO_DISCOUNT", "Pre-IPO allotment at deep discount", "governance", "concern", "allotment within 12 months before opening at > 30% below band low",
         "Insiders/favoured investors buying far below the IPO price shortly before listing; raises fairness questions. Compared with band low (conservative).", r_preipo),
    Rule("CFO_NEG_PROFITABLE", "Negative operating cash flow despite profit", "financial", "concern", "latest CFO < 0 and latest PAT > 0",
         "Reported profits not backed by cash in the latest year.", r_cfo_neg, ("cfo", "pat")),
    Rule("REVENUE_CONCENTRATION", "Customer concentration", "financial", "watch", "top customer > 25% or top five > 60% of revenue",
         "Loss of a few customers could materially hit revenue. Needs document-extracted shares.", r_concentration),
    Rule("DEBT_REPAYMENT_USE", "Large share of fresh issue repays debt", "structure", "watch", "debt repayment / fresh issue > 50%",
         "Proceeds de-lever the balance sheet rather than fund growth; benefit accrues partly to lenders.", r_debt_use),
    Rule("SMALL_FRESH_LARGE_OFS", "Small fresh issue, large exit", "structure", "watch", "fresh <= Rs 100 cr, OFS >= Rs 200 cr and OFS >= 3x fresh",
         "Mainly an exit for existing holders with little new capital for the business.", r_small_fresh),
    Rule("MARGIN_JUMP", "Sharp margin jump in the latest year", "financial", "watch", "EBITDA or PAT margin up > 8 percentage points year on year",
         "Abrupt improvement just before an IPO can reflect window dressing or one-offs; check notes.", r_margin_jump, ("pat", "ebitda")),
    Rule("AUDITOR_ISSUE", "Auditor change or qualification", "governance", "watch", "auditor changed (watch) or report qualified (severe)",
         "Auditor exits and qualifications are classic warning signs about reporting quality. Needs document extraction.", r_auditor),
    Rule("LITIGATION_COUNT_HIGH", "High number of litigations", "governance", "watch", "outstanding proceedings > 50",
         "Large litigation load can imply regulatory/operational friction; count alone is crude. Needs document extraction.", r_lit_count),
    Rule("LITIGATION_AMOUNT_HIGH", "Litigation exposure large vs net worth", "governance", "concern", "disclosed litigation amount / net worth > 25%",
         "Exposure could erode book equity if adverse.", r_lit_amount, ("net_worth",)),
    Rule("LOSS_MAKING", "Loss-making in latest period", "financial", "info", "latest restated PAT < 0",
         "Valuation on earnings multiples is not meaningful; relies on a growth story.", r_loss, ("pat",)),
    Rule("HIGH_LEVERAGE", "High debt/equity (non-financials)", "financial", "watch", "total borrowings / net worth > 2.0 (skipped for financial sector)",
         "Heavily leveraged balance sheets are fragile to rate and demand shocks.", r_leverage, ("total_borrowings", "net_worth")),
    Rule("LOW_INTEREST_COVER", "Thin interest cover", "financial", "concern", "(PBT + finance costs) / finance costs < 1.5",
         "Little earnings buffer to service debt.", r_cover, ("pbt", "finance_costs")),
    Rule("REVENUE_DECLINE", "Revenue declined in latest year", "financial", "watch", "latest revenue growth < 0",
         "Shrinking top line at IPO time contradicts a growth narrative.", r_rev_decline, ("revenue_from_operations", "total_income")),
]
RULE_AXIS = {r.rule_id: r.axis for r in RULES}


def _evidence(ctx: IssueContext, env: Env, rule: Rule, value: float | None) -> list[Evidence]:
    ev = [Evidence(source_id=ctx.source_id, title=f"{rule.rule_id}: {rule.threshold}",
                   quote=None if value is None else f"computed value {value:.4g}", verification="recomputed")]
    for item in rule.lines:
        ln = env.table.lines.get((item, env.table.periods[0].key)) if env.table.periods else None
        if ln is not None and (getattr(ln, "page", None) or getattr(ln, "quote", None) or getattr(ln, "document_id", None)):
            ev.append(Evidence(document_id=getattr(ln, "document_id", None), page=getattr(ln, "page", None),
                               quote=getattr(ln, "quote", None), source_id=getattr(ln, "source_id", None) or ctx.source_id,
                               title=f"{item} (latest period)", verification="unverified"))
    return ev


def evaluate_report(ctx: IssueContext) -> RedFlagReport:
    env = Env(ctx)
    rep = RedFlagReport()
    for rule in RULES:
        try:
            out = rule.fn(env)
        except Exception as exc:  # a rule must never break the report
            out = Miss([f"rule error: {type(exc).__name__}"])
        if isinstance(out, Miss):
            rep.not_evaluated.append(NotEvaluated(rule_id=rule.rule_id, title=rule.title, missing=out.missing))
        elif isinstance(out, Hit):
            rep.flags.append(RedFlag(rule_id=rule.rule_id, severity=out.severity or rule.severity,  # type: ignore[arg-type]
                                     title=rule.title, detail=out.detail, evidence=_evidence(ctx, env, rule, out.value),
                                     value=out.value, threshold=rule.threshold))
        else:
            rep.passed.append(rule.rule_id)
    return rep


def evaluate(ctx: IssueContext) -> list[RedFlag]:
    """BUILD_PLAN §4.2 entry point: triggered flags only (see evaluate_report for not_evaluated)."""
    return evaluate_report(ctx).flags
