"""Tests for ipo_intel.analytics. All fixtures are synthetic (TEST_ prefix)."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace as NS

import pytest

from ipo_intel.analytics import (assess_axes, canonical_sector, compute_ratios, evaluate, evaluate_report,
                                 expected_listing_value, peer_comparison, retail_allotment_probability, valuation_at_band)
from ipo_intel.analytics.allotment import estimate_retail_allotment
from ipo_intel.analytics.context import build_issue_context
from ipo_intel.analytics.red_flags import RULES
from ipo_intel.analytics.taxonomy import canonical_line_item, to_crore, unit_factor_to_crore
from ipo_intel.analytics.types import FinLine, IssueContext, PeerRow, PreIPOPlacement
from ipo_intel.contracts import DistributionBin, PredictionOut


def L(item, vals, unit="INR crore", **kw):
    """Lines for `item`, vals[0] = latest."""
    return [FinLine(line_item=item, value=v, unit=unit, period_index=i, **kw) for i, v in enumerate(vals) if v is not None]


def ids(flags):
    return {f.rule_id for f in flags}


# ------------------------------------------------------------------ taxonomy & units
def test_alias_map_and_patterns():
    assert canonical_line_item("Restated profit for the year") == "pat"
    assert canonical_line_item("Revenue from operations") == "revenue_from_operations"
    assert canonical_line_item("Net worth") == "net_worth"
    assert canonical_line_item("Total Equity") == "net_worth"
    assert canonical_line_item("Revenue from operations (₹ in million)") == "revenue_from_operations"
    assert canonical_line_item("Net cash generated from operating activities") == "cfo"
    assert canonical_line_item("pat") == "pat"
    assert canonical_line_item("something unrelated") is None
    assert canonical_line_item(None) is None


def test_unit_conversion():
    assert to_crore(100, "INR crore") == 100
    assert to_crore(500, "INR lakh") == pytest.approx(5.0)
    assert to_crore(1000, "₹ million") == pytest.approx(100.0)
    assert to_crore(1e7, "INR") == pytest.approx(1.0)
    assert to_crore(10, "unknown") is None
    assert to_crore(10, "unknown (upstream: INR crore or lakh)") is None
    assert to_crore(None, "INR crore") is None
    assert unit_factor_to_crore("") is None


def test_mixed_units_are_converted_before_ratio():
    lines = [FinLine(line_item="pat", value=10, unit="INR crore", period_index=0),
             FinLine(line_item="revenue_from_operations", value=10000, unit="INR lakh", period_index=0)]
    assert compute_ratios(lines)["pat_margin"].value == pytest.approx(0.10)  # 10 cr / 100 cr


def test_unknown_units_same_string_ratio_ok_but_mixed_not():
    same = [FinLine(line_item="pat", value=10, unit="unknown", period_index=0),
            FinLine(line_item="revenue_from_operations", value=100, unit="unknown", period_index=0)]
    assert compute_ratios(same)["pat_margin"].value == pytest.approx(0.1)
    mixed = [FinLine(line_item="pat", value=10, unit="unknown", period_index=0),
             FinLine(line_item="revenue_from_operations", value=100, unit="INR crore", period_index=0)]
    r = compute_ratios(mixed)["pat_margin"]
    assert r.value is None and r.missing


def test_canonical_sector():
    assert canonical_sector("Finance") == "Financial Services"
    assert canonical_sector("Health Technology") == "Healthcare"
    assert canonical_sector("Specialty Chemicals Manufacturing") == "Materials & Chemicals"
    assert canonical_sector("Underwater basket weaving") is None
    assert canonical_sector(None) is None


# ------------------------------------------------------------------ ratios (hand computed)
def fixture_lines():
    return (L("revenue_from_operations", [1200, 1000, 800]) + L("pat", [120, 80, 40]) + L("ebitda", [240, 200, 160])
            + L("pbt", [160, 110, 55]) + L("finance_costs", [40, 30, 20]) + L("net_worth", [600, 480, 400])
            + L("total_borrowings", [300, 250, 200]) + L("total_assets", [1500, 1300, 1100])
            + L("trade_receivables", [219, 150, 100]) + L("cfo", [180, 120, 100])
            + L("cost_of_materials", [600, 500, 400]) + L("inventories", [100, 100, 100]) + L("trade_payables", [50, 50, 50]))


def test_growth_margin_returns():
    r = compute_ratios(fixture_lines())
    assert r["revenue_growth_yoy"].value == pytest.approx(0.2)
    assert r["revenue_cagr"].value == pytest.approx((1200 / 800) ** 0.5 - 1)
    assert r["pat_growth_yoy"].value == pytest.approx(0.5)
    assert r["pat_margin"].value == pytest.approx(0.10)
    assert r["ebitda_margin"].value == pytest.approx(0.20)
    assert r["roe"].value == pytest.approx(120 / ((600 + 480) / 2))
    assert r["roce"].value == pytest.approx((160 + 40) / (600 + 300))           # no current liabilities: NW + debt
    assert r["debt_to_equity"].value == pytest.approx(0.5)
    assert r["interest_cover"].value == pytest.approx(200 / 40)
    assert r["asset_turnover"].value == pytest.approx(1200 / ((1500 + 1300) / 2))
    assert r["roe"].formula and r["roe"].inputs and r["roe"].period


def test_days_and_cash_conversion():
    r = compute_ratios(fixture_lines())
    assert r["receivable_days"].value == pytest.approx(219 / 1200 * 365)       # 66.6
    assert r["receivable_days_change"].value == pytest.approx((219 / 1200 * 365) / (100 / 800 * 365) - 1)
    assert r["inventory_days"].value == pytest.approx(100 / 600 * 365)
    assert r["payable_days"].value == pytest.approx(50 / 600 * 365)
    assert r["cfo_to_ebitda"].value == pytest.approx(180 / 240)
    assert r["cfo_to_pat"].value == pytest.approx(1.5)
    assert r["cfo_to_ebitda_3y"].value == pytest.approx((180 + 120 + 100) / (240 + 200 + 160))
    assert r["working_capital_trend"].value is not None


def test_missing_inputs_listed_and_none():
    r = compute_ratios(L("pat", [10, 8]))
    assert r["pat_margin"].value is None and "revenue" in r["pat_margin"].missing
    assert r["roce"].value is None and r["roce"].missing
    assert r["pat_growth_yoy"].value == pytest.approx(0.25)


def test_growth_from_nonpositive_base_is_none():
    r = compute_ratios(L("pat", [10, -5, -8]))
    assert r["pat_growth_yoy"].value is None and "not positive" in (r["pat_growth_yoy"].note or "")
    assert r["pat_cagr"].value is None


def test_revenue_fallback_and_derived_ebitda():
    lines = L("total_income", [110, 100]) + L("other_income", [10, 10]) + L("pbt", [30]) + L("finance_costs", [5]) + L("depreciation", [5])
    r = compute_ratios(lines)
    assert r["revenue_growth_yoy"].value == pytest.approx(100 / 90 - 1)
    assert r["ebitda_margin"].value == pytest.approx(40 / 100)


def test_stub_periods_ignored_and_consolidated_preferred():
    lines = [FinLine(line_item="pat", value=50, unit="INR crore", period_index=0, period_months=6),
             FinLine(line_item="pat", value=10, unit="INR crore", period_index=1, consolidated=False),
             FinLine(line_item="pat", value=12, unit="INR crore", period_index=1, consolidated=True),
             FinLine(line_item="pat", value=6, unit="INR crore", period_index=2)]
    # stub dropped -> latest is p1 (12), prior p2 (6)
    assert compute_ratios(lines)["pat_growth_yoy"].value == pytest.approx(1.0)


# ------------------------------------------------------------------ valuation
def ipo(**kw):
    base = dict(id=1, price_band_low=90.0, price_band_high=100.0, issue_price=None, post_issue_shares=None)
    base.update(kw)
    return NS(**base)


def val_lines():
    return (L("pat", [100, 80, 60]) + L("net_worth", [500]) + L("revenue_from_operations", [1000, 800])
            + L("ebitda", [200]) + L("total_borrowings", [150]) + L("cash_and_equivalents", [50]))


def test_valuation_with_shares():
    v = valuation_at_band(ipo(), val_lines(), shares_post_issue=1e8)
    assert v.value("market_cap_low_cr") == pytest.approx(900)
    assert v.value("market_cap_high_cr") == pytest.approx(1000)
    assert v.value("pe_high") == pytest.approx(10.0)
    assert v.value("pb_high") == pytest.approx(2.0)
    assert v.value("ev_ebitda_high") == pytest.approx((1000 + 150 - 50) / 200)
    assert v.value("ev_sales_low") == pytest.approx((900 + 100) / 1000)
    assert v.value("peg_high") == pytest.approx(10.0 / (((100 / 60) ** 0.5 - 1) * 100))
    assert v.metrics["pe_high"].formula


def test_valuation_missing_shares_gives_none_with_reason():
    v = valuation_at_band(ipo(), val_lines(), shares_post_issue=None)
    assert v.value("market_cap_high_cr") is None and v.value("pe_high") is None
    assert any("post-issue share count unknown" in r for r in v.reasons)
    assert "post_issue_shares" in v.metrics["market_cap_high_cr"].missing


def test_valuation_unknown_unit_gives_none():
    lines = L("pat", [100], unit="unknown") + L("net_worth", [500], unit="unknown")
    v = valuation_at_band(ipo(), lines, shares_post_issue=1e8)
    assert v.value("market_cap_high_cr") == pytest.approx(1000)
    assert v.value("pe_high") is None and v.reasons


def test_valuation_negative_earnings_pe_none():
    v = valuation_at_band(ipo(), L("pat", [-10]), shares_post_issue=1e8)
    assert v.value("pe_high") is None


def test_peer_comparison_and_issuer_selected_warning():
    v = valuation_at_band(ipo(), val_lines(), shares_post_issue=1e8)
    peers = [PeerRow(name=f"TEST_P{i}", pe=pe) for i, pe in enumerate([8, 10, 20])]
    c = peer_comparison(v, peers)
    assert c.comparisons["pe"].peer_median == 10 and c.comparisons["pe"].n_peers == 3
    assert c.comparisons["pe"].premium_pct == pytest.approx(0.0)
    assert c.issuer_selected and any("issuer" in w for w in c.warnings)
    c2 = peer_comparison(v, [PeerRow(name="TEST_A", pe=5, origin="analyst")])
    assert not c2.issuer_selected and c2.comparisons["pe"].premium_pct == pytest.approx(100.0)
    assert c2.comparisons["pb"].premium_pct is None and c2.comparisons["pb"].reason


# ------------------------------------------------------------------ red flags: every rule
def flags_for(**kw):
    return evaluate_report(IssueContext(company_name="TEST_Co", open_date=date(2025, 1, 10), **kw))


def check(rule_id, hit_kw, ok_kw, miss_kw=None):
    hit, ok = flags_for(**hit_kw), flags_for(**ok_kw)
    assert rule_id in ids(hit.flags), f"{rule_id} should trigger"
    assert rule_id not in ids(ok.flags) and rule_id in ok.passed, f"{rule_id} should pass"
    miss = flags_for(**(miss_kw or {}))
    assert rule_id not in ids(miss.flags)
    ne = {n.rule_id: n for n in miss.not_evaluated}
    assert rule_id in ne and ne[rule_id].missing


def test_rule_ofs():
    check("OFS_SHARE_HIGH", dict(ofs_fraction=0.8), dict(ofs_fraction=0.5))
    assert evaluate(IssueContext(ofs_cr=950, fresh_issue_cr=50))[0].severity == "concern"


def test_rule_promoter():
    check("PROMOTER_POST_LOW", dict(promoter_holding_post=0.30), dict(promoter_holding_post=0.55))
    assert "PROMOTER_POST_LOW" in ids(evaluate(IssueContext(promoter_holding_post=30.0)))   # percent form


def test_rule_receivables():
    hit = L("trade_receivables", [300, 200, 100]) + L("revenue_from_operations", [1000, 1000, 1000])
    ok = L("trade_receivables", [105, 102, 100]) + L("revenue_from_operations", [1000, 1000, 1000])
    check("RECEIVABLE_DAYS_UP", dict(lines=hit), dict(lines=ok))


def test_rule_cfo_ebitda():
    hit = L("cfo", [10, 10, 10]) + L("ebitda", [100, 100, 100])
    ok = L("cfo", [90, 90, 90]) + L("ebitda", [100, 100, 100])
    check("CFO_EBITDA_LOW_3Y", dict(lines=hit), dict(lines=ok))
    # only two years available -> not evaluable
    two = flags_for(lines=L("cfo", [10, 10]) + L("ebitda", [100, 100]))
    assert "CFO_EBITDA_LOW_3Y" in {n.rule_id for n in two.not_evaluated}


def test_rule_rpt():
    base = L("revenue_from_operations", [1000])
    check("RPT_REVENUE_HIGH", dict(lines=base + L("related_party_revenue", [150])), dict(lines=base + L("related_party_revenue", [50])))


def test_rule_contingent():
    nw = L("net_worth", [100])
    check("CONTINGENT_LIAB_HIGH", dict(lines=nw + L("contingent_liabilities", [60])), dict(lines=nw + L("contingent_liabilities", [10])))
    sev = evaluate(IssueContext(lines=nw + L("contingent_liabilities", [150])))
    assert [f for f in sev if f.rule_id == "CONTINGENT_LIAB_HIGH"][0].severity == "severe"


def test_rule_preipo():
    kw = dict(price_band_low=100.0)
    hit = [PreIPOPlacement(on=date(2024, 8, 1), price=60.0)]
    ok_price = [PreIPOPlacement(on=date(2024, 8, 1), price=85.0)]
    old = [PreIPOPlacement(on=date(2023, 1, 1), price=10.0)]   # older than 12 months
    check("PREIPO_DISCOUNT", dict(pre_ipo_placements=hit, **kw), dict(pre_ipo_placements=ok_price, **kw), dict(**kw))
    assert "PREIPO_DISCOUNT" in flags_for(pre_ipo_placements=old, **kw).passed
    assert "PREIPO_DISCOUNT" in flags_for(pre_ipo_placements=[], **kw).passed


def test_rule_cfo_negative_with_profit():
    check("CFO_NEG_PROFITABLE", dict(lines=L("cfo", [-5]) + L("pat", [20])), dict(lines=L("cfo", [5]) + L("pat", [20])))
    assert "CFO_NEG_PROFITABLE" in ids(evaluate(IssueContext(lines=L("cfo", [-5]) + L("pat", [20]))))
    assert "CFO_NEG_PROFITABLE" not in ids(evaluate(IssueContext(lines=L("cfo", [-5]) + L("pat", [-20]))))


def test_rule_concentration():
    check("REVENUE_CONCENTRATION", dict(top_customer_share=0.4), dict(top_customer_share=0.1, top5_customer_share=0.3))


def test_rule_debt_use():
    check("DEBT_REPAYMENT_USE", dict(fresh_issue_cr=100, use_of_proceeds_cr={"debt_repayment": 70}),
          dict(fresh_issue_cr=100, use_of_proceeds_cr={"debt_repayment": 20, "capex": 80}), dict(fresh_issue_cr=100))


def test_rule_small_fresh_large_ofs():
    check("SMALL_FRESH_LARGE_OFS", dict(fresh_issue_cr=50, ofs_cr=800), dict(fresh_issue_cr=500, ofs_cr=800), dict(ofs_cr=800))


def test_rule_margin_jump():
    rev = L("revenue_from_operations", [1000, 1000, 1000])
    check("MARGIN_JUMP", dict(lines=rev + L("pat", [200, 50, 40])), dict(lines=rev + L("pat", [60, 50, 40])), dict(lines=L("pat", [60])))


def test_rule_auditor():
    check("AUDITOR_ISSUE", dict(auditor_changed=True), dict(auditor_changed=False, auditor_qualification=False))
    q = [f for f in evaluate(IssueContext(auditor_qualification=True)) if f.rule_id == "AUDITOR_ISSUE"][0]
    assert q.severity == "severe"


def test_rule_litigation():
    check("LITIGATION_COUNT_HIGH", dict(litigation_count=80), dict(litigation_count=5))
    nw = L("net_worth", [100])
    check("LITIGATION_AMOUNT_HIGH", dict(lines=nw, litigation_amount_cr=40), dict(lines=nw, litigation_amount_cr=5), dict(litigation_amount_cr=40))


def test_rule_loss_leverage_cover_decline():
    check("LOSS_MAKING", dict(lines=L("pat", [-5])), dict(lines=L("pat", [5])))
    lev = L("total_borrowings", [500]) + L("net_worth", [100])
    check("HIGH_LEVERAGE", dict(lines=lev, sector="Consumer Services"), dict(lines=L("total_borrowings", [50]) + L("net_worth", [100]), sector="Consumer Services"),
          dict(lines=lev))
    # financial companies are exempt (passes, never flagged)
    assert "HIGH_LEVERAGE" not in ids(evaluate(IssueContext(lines=lev, sector="Finance")))
    cov = L("pbt", [2]) + L("finance_costs", [20])
    check("LOW_INTEREST_COVER", dict(lines=cov), dict(lines=L("pbt", [100]) + L("finance_costs", [20])))
    check("REVENUE_DECLINE", dict(lines=L("revenue_from_operations", [80, 100])), dict(lines=L("revenue_from_operations", [120, 100])))


def test_rule_set_shape_and_not_evaluated_is_not_a_flag():
    assert len(RULES) >= 15
    assert all(r.threshold and r.rationale for r in RULES)
    assert len({r.rule_id for r in RULES}) == len(RULES)
    rep = evaluate_report(IssueContext())
    assert rep.flags == [] and len(rep.not_evaluated) == len(RULES) and rep.rule_version == "rf:v1"
    flag = evaluate(IssueContext(ofs_fraction=0.9))[0]
    assert flag.data_class == "derived" and flag.evidence and flag.evidence[0].verification == "recomputed"


def test_flag_evidence_carries_line_page_quote():
    lines = L("cfo", [-5], page=212, quote="Net cash used in operating activities (5.0)") + L("pat", [20])
    f = [f for f in evaluate(IssueContext(lines=lines)) if f.rule_id == "CFO_NEG_PROFITABLE"][0]
    assert any(e.page == 212 for e in f.evidence)


# ------------------------------------------------------------------ allotment
def test_allotment_edges():
    assert retail_allotment_probability(0.4) == 1.0           # undersubscribed
    assert retail_allotment_probability(1.0) == 1.0
    assert retail_allotment_probability(0.0) == 1.0
    assert retail_allotment_probability(4.0) == pytest.approx(0.25)
    assert retail_allotment_probability(4.0, lots_applied=5) == pytest.approx(0.25)   # lottery: independent
    assert retail_allotment_probability(None) is None
    assert retail_allotment_probability(-1.0) is None
    assert retail_allotment_probability(2.0, lots_applied=0) is None
    # applications known: lots/applications wins over times
    assert retail_allotment_probability(50.0, applications=1000, retail_lots_available=250) == pytest.approx(0.25)
    assert retail_allotment_probability(50.0, applications=100, retail_lots_available=250) == 1.0
    e = estimate_retail_allotment(5.0)
    assert e.data_class == "estimate" and e.assumptions


def pred(**kw):
    base = dict(ipo_id=1, stage="B", cutoff=None, model_id="TEST_m", method="t", evidence_status="sufficient", point_forecast_shown=True)
    base.update(kw)
    return PredictionOut(**base)


def test_expected_value_from_distribution():
    p = pred(distribution=[DistributionBin(gain=-0.1, prob=0.25), DistributionBin(gain=0.1, prob=0.25), DistributionBin(gain=0.3, prob=0.5)])
    r = expected_listing_value(p, lot_size=100, issue_price=100.0, p_allot=0.5)
    assert r["expected_gain_fraction"] == pytest.approx(0.15)
    assert r["expected_gain_per_lot_inr"] == pytest.approx(1500)
    assert r["p_loss"] == pytest.approx(0.25)
    assert r["expected_value_per_application_inr"] == pytest.approx(750)
    assert r["basis"] == "distribution"


def test_expected_value_edge_cases():
    r = expected_listing_value(pred(evidence_status="insufficient", insufficient_reasons=["no data"]), lot_size=10, issue_price=100.0, p_allot=1.0)
    assert r["expected_gain_fraction"] is None and "no data" in r["reason"]
    r = expected_listing_value(pred(mean_gain=0.08, probabilities={"loss": 0.3}), lot_size=10, issue_price=100.0, p_allot=None)
    assert r["expected_gain_per_lot_inr"] == pytest.approx(80) and r["expected_value_per_application_inr"] is None and r["p_loss"] == 0.3
    r = expected_listing_value(pred(quantiles={"q05": -0.1, "q25": -0.02, "q50": 0.04, "q75": 0.1, "q95": 0.3}), lot_size=10, issue_price=100.0, p_allot=1.0)
    assert r["basis"] == "quantile_mean_approx" and 0 < r["p_loss"] < 0.5 and r["warnings"]
    r = expected_listing_value(pred(), lot_size=10, issue_price=100.0, p_allot=1.0)
    assert r["expected_gain_fraction"] is None and r["reason"]
    r = expected_listing_value(pred(mean_gain=0.1, point_forecast_shown=False), lot_size=10, issue_price=100.0, p_allot=1.0)
    assert any("base rates" in w for w in r["warnings"])


# ------------------------------------------------------------------ assessments
def test_assessments_insufficient_evidence():
    axes = assess_axes(IssueContext(company_name="TEST_Empty"), None, [])
    by = {a.axis: a for a in axes}
    assert set(by) == {"business_quality", "valuation", "governance_forensics", "listing_outlook", "post_listing_outlook", "summary"}
    for a in axes:
        assert a.label == "insufficient_evidence" and a.score is None and a.insufficient and a.rule_version == "ax:v1" and a.rationale


def test_assessments_scored_paths():
    ctx = IssueContext(company_name="TEST_Good", lines=fixture_lines(), ofs_fraction=0.2, promoter_holding_post=0.6,
                       qib_times=60, nii_times=40, retail_times=9, total_times=45, auditor_changed=False, litigation_count=3,
                       peers=[PeerRow(name=f"TEST_{i}", pe=pe, origin="analyst") for i, pe in enumerate([15, 18, 20])])
    val = valuation_at_band(ipo(), fixture_lines(), shares_post_issue=2e7)       # mcap 200 cr, P/E ~1.7
    flags = evaluate(ctx)
    by = {a.axis: a for a in assess_axes(ctx, val, flags)}
    assert by["listing_outlook"].label == "strong"
    assert by["valuation"].label == "strong" and by["valuation"].score == 1.0
    assert by["governance_forensics"].label in ("strong", "adequate")
    assert by["business_quality"].score is not None and not by["business_quality"].insufficient
    assert by["post_listing_outlook"].insufficient
    assert by["summary"].score is not None and by["summary"].label != "insufficient_evidence"


def test_assessment_valuation_issuer_peers_capped():
    ctx = IssueContext(peers=[PeerRow(name=f"TEST_{i}", pe=pe) for i, pe in enumerate([15, 18, 20])])   # default origin = issuer RHP
    val = valuation_at_band(ipo(), fixture_lines(), shares_post_issue=2e7)
    a = {x.axis: x for x in assess_axes(ctx, val, [])}["valuation"]
    assert a.label == "adequate" and "issuer-selected" in a.rationale


def test_assessment_red_flags_reduce_governance():
    ctx = IssueContext(ofs_fraction=0.3, promoter_holding_post=0.6, litigation_count=1, auditor_changed=False)
    clean = {x.axis: x for x in assess_axes(ctx, None, [])}["governance_forensics"]
    bad = evaluate(IssueContext(auditor_qualification=True, ofs_fraction=0.95))
    pen = {x.axis: x for x in assess_axes(ctx, None, bad)}["governance_forensics"]
    assert pen.score < clean.score


# ------------------------------------------------------------------ context builder
def test_build_issue_context_from_orm_like_rows():
    i = NS(id=7, company=NS(legal_name="TEST_Co Ltd", sector=None), sector="Finance", price_band_low=90, price_band_high=95, issue_price=None,
           lot_size=150, issue_size_cr=500, fresh_issue_cr=100, ofs_cr=400, ofs_fraction=0.8, pre_issue_shares=None, post_issue_shares=None,
           promoter_holding_pre=None, promoter_holding_post=0.4, open_date=date(2025, 1, 1), board="mainboard", source_id="TEST_src")
    subs = [NS(category="retail", times_subscribed=2.0, applications=None, is_final=False, as_of=None, issue_day=1),
            NS(category="retail", times_subscribed=3.5, applications=900, is_final=True, as_of=None, issue_day=3),
            NS(category="qib", times_subscribed=50.0, applications=None, is_final=True, as_of=None, issue_day=3)]
    fl = [NS(line_item="pat", value=5.0, unit="INR crore", period_index=0, period_label="FY25", page=3, quote="q")]
    ctx = build_issue_context(i, fl, subs, litigation_count=4)
    assert ctx.retail_times == 3.5 and ctx.retail_applications == 900 and ctx.qib_times == 50.0 and ctx.litigation_count == 4
    assert ctx.lines[0].page == 3 and ctx.company_name == "TEST_Co Ltd" and ctx.subscription_final is True


def test_load_issue_context_sqlite():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from ipo_intel.analytics.context import load_issue_context
    from ipo_intel.db.models import IPO, Base, Company, FinancialLine, Source, SubscriptionSnapshot
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(Source(source_id="TEST_src", name="t", publisher="t", data_class="derived", reliability="C", license="test"))
        c = Company(legal_name="TEST_DB Co")
        s.add(c); s.flush()
        p = IPO(company_id=c.id, status="open", source_id="TEST_src", data_class="derived", price_band_low=100, price_band_high=110, lot_size=100)
        s.add(p); s.flush()
        s.add(FinancialLine(ipo_id=p.id, period_index=0, line_item="pat", value=12.0, unit="INR crore", data_class="derived"))
        s.add(SubscriptionSnapshot(ipo_id=p.id, category="retail", times_subscribed=0.8, source_id="TEST_src", data_class="derived"))
        s.commit()
        ctx = load_issue_context(s, p.id)
        assert ctx.company_name == "TEST_DB Co" and ctx.retail_times == 0.8 and ctx.lines[0].value == 12.0
        assert retail_allotment_probability(ctx.retail_times) == 1.0
        with pytest.raises(LookupError):
            load_issue_context(s, 9999)


def test_pre_tax_profit_is_never_mapped_to_pat():
    from ipo_intel.analytics.taxonomy import canonical_line_item as c
    assert c("Restated profit before tax (V - VI = VII)") == "pbt"
    assert c("Restated profit for the period/year (VII + VIII = IX)") == "pat"
    assert c("Restated profit before exceptional item and tax (III + IV = V)") is None
    assert c("Total income (I)") == "total_income"


def test_balance_sheet_only_stub_period_is_not_latest_annual():
    """RHP layout: FY24-FY26 annual + a 3-month stub whose P&L has months=3 but whose balance sheet has months=None."""
    def ln(item, val, idx, end, months, label):
        return FinLine(line_item=item, value=val, unit="INR Crore", period_index=idx, period_end=end,
                       period_months=months, period_label=label, consolidated=True)
    lines = []
    for idx, (yr, rev, pat, nw, debt) in {3: (2024, 100, 10, 50, 20), 2: (2025, 150, 15, 65, 20),
                                         1: (2026, 225, 30, 95, 10)}.items():
        end = date(yr, 3, 31)
        lines += [ln("revenue_from_operations", rev, idx, end, 12, f"YEAR ENDED {yr}"),
                  ln("pat", pat, idx, end, 12, f"YEAR ENDED {yr}"),
                  ln("net_worth", nw, idx, end, None, f"AS AT {yr}"),
                  ln("total_borrowings", debt, idx, end, None, f"AS AT {yr}")]
    stub = date(2026, 6, 30)
    lines += [ln("revenue_from_operations", 60, 0, stub, 3, "PERIOD ENDED 30 June 2026"),
              ln("pat", 9, 0, stub, 3, "PERIOD ENDED 30 June 2026"),
              ln("net_worth", 105, 0, stub, None, "AS AT 30th June 2026"),
              ln("total_borrowings", 8, 0, stub, None, "AS AT 30th June 2026")]
    r = compute_ratios(lines)
    assert r["revenue_cagr"].value == pytest.approx((225 / 100) ** 0.5 - 1)
    assert "30" not in (r["revenue_cagr"].period or "").replace("2026", "")
    assert r["pat_margin"].value == pytest.approx(30 / 225)
    assert r["roe"].value is not None          # closing balance of FY26 pairs with FY26 PAT
    assert r["debt_to_equity"].value == pytest.approx(10 / 95)


def test_months_unknown_period_off_fiscal_year_end_is_not_annual():
    def ln(item, val, idx, end, months):
        return FinLine(line_item=item, value=val, unit="INR Crore", period_index=idx, period_end=end,
                       period_months=months, consolidated=True)
    lines = []
    for idx, (yr, rev, pat) in {3: (2024, 100, 10), 2: (2025, 150, 15), 1: (2026, 225, 30)}.items():
        lines += [ln("revenue_from_operations", rev, idx, date(yr, 3, 31), 12), ln("pat", pat, idx, date(yr, 3, 31), 12)]
    lines += [ln("revenue_from_operations", 50, 0, date(2026, 6, 30), None), ln("pat", 5, 0, date(2026, 6, 30), None)]
    r = compute_ratios(lines)
    assert r["pat_margin"].value == pytest.approx(30 / 225)
    # old all-NULL data (no 12-month periods to anchor on) keeps working
    old = [ln("revenue_from_operations", v, i, date(2026 - i, 3, 31), None) for i, v in enumerate([225, 150, 100])]
    old += [ln("pat", v, i, date(2026 - i, 3, 31), None) for i, v in enumerate([30, 15, 10])]
    assert compute_ratios(old)["revenue_cagr"].value == pytest.approx((225 / 100) ** 0.5 - 1)
