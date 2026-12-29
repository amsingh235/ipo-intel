"""The report's closing verdict line is built only from code outputs (summary axis label + prediction service)."""
from types import SimpleNamespace as NS

from ipo_intel.agents.synthesis import verdict


def _axis(label):
    return NS(status="succeeded", envelope={"output": {"axes": [{"axis": "business_quality", "label": "strong"},
                                                                {"axis": "summary", "label": label}]}})


def _pred(**stages):
    return NS(status="succeeded", envelope={"output": {"predictions": stages}})


A = {"model_id": "listing_gain_A_baserates_v2", "evidence_status": "insufficient",
     "probabilities": {"gain_gt_0": 0.7427, "loss": 0.2184},
     "quantiles": {"q50": 0.0983}, "interval80": {"lo": -0.0604, "hi": 0.6, "level": 0.8},
     "track_record": {"n_history": 102, "period": "2021-12-20..2023-12-29"}}


def test_stage_a_base_rate_is_labelled_as_such():
    v = verdict({"axis_assessment": _axis("weak"), "prediction": _pred(A=A)})
    assert v["line"] == ("Verdict: This is a weak IPO with poor structure; my confidence of it opening positive "
                         "is 74% (stage A base rate), and comparable IPOs typically gained about +10% on listing "
                         "(80% range \u22126% to +60%).")
    assert v["gain_kind"] == "base_rate" and v["gain_median"] == 0.0983 and v["gain_lo"] == -0.0604
    assert v["gain_hi"] == 0.6 and v["prospect"] == "positive"
    assert v["stage"] == "A" and v["p_open_above_issue"] == 0.7427
    assert "102 mainboard IPOs" in v["basis"] and "not a forecast specific to this IPO" in v["basis"]


def test_latest_gated_stage_wins_and_direction_follows_probability():
    b_ok = {"model_id": "b", "evidence_status": "sufficient", "probabilities": {"gain_gt_0": 0.82},
            "median_gain": 0.1832, "interval80": {"lo": 0.02, "hi": 0.41}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, B=b_ok)})
    assert v["line"] == ("Verdict: This is a strong IPO with good structure; my confidence of it opening positive "
                         "is 82% (stage B model), and the expected listing gain is about +18% "
                         "(80% range +2% to +41%).")
    assert v["gain_kind"] == "forecast" and v["gain_median"] == 0.1832
    b_low = {**b_ok, "probabilities": {"gain_gt_0": 0.3}, "median_gain": -0.0812,
             "interval80": {"lo": -0.25, "hi": 0.05}}
    v = verdict({"axis_assessment": _axis("adequate"), "prediction": _pred(A=A, B=b_low)})
    assert v["line"] == ("Verdict: This is a moderate IPO with mixed structure; my confidence of it opening negative "
                         "is 70% (stage B model), and the expected listing gain is about \u22128% "
                         "(80% range \u221225% to +5%).")
    assert v["prospect"] == "negative"


def test_a_stage_that_failed_its_gate_is_never_used_as_a_forecast():
    b_fail = {"model_id": "b", "evidence_status": "insufficient", "probabilities": {"gain_gt_0": 0.95}}
    l_fail = {"model_id": "l", "evidence_status": "insufficient", "probabilities": {"gain_gt_0": 0.99}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, B=b_fail, L=l_fail)})
    assert v["stage"] == "A" and "74% (stage A base rate)" in v["line"] and v["gain_kind"] == "base_rate"


def test_missing_inputs_are_stated_not_filled():
    v = verdict({"axis_assessment": _axis("insufficient_evidence")})
    assert v["line"] == ("Verdict: There is not enough verified evidence to rate this IPO's structure; my confidence "
                         "of it opening positive cannot be stated, because the prediction task did not run.")
    assert v["p_open_above_issue"] is None and v["basis"] is None
    assert v["prospect"] is None and v["gain_kind"] is None and v["gain_median"] is None
    v = verdict({"prediction": NS(status="skipped", envelope=None)})
    assert "cannot be stated" in v["line"]


def test_never_shown_as_certain():
    l_hot = {"model_id": "l", "evidence_status": "sufficient", "probabilities": {"gain_gt_0": 0.9971}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, L=l_hot)})
    assert v["line"].startswith("Verdict: This is a strong IPO with good structure; my confidence of it opening positive is more than 99% (stage L model)") and "100%" not in v["line"]
    l_cold = {**l_hot, "probabilities": {"gain_gt_0": 0.002}}
    v = verdict({"axis_assessment": _axis("weak"), "prediction": _pred(A=A, L=l_cold)})
    assert "opening negative is more than 99%" in v["line"]


def test_gain_fallbacks_signs_and_missing_gain():
    # median_gain absent -> quantiles q50; a gain rounding to 0 prints 0%; real minus sign
    l_ok = {"model_id": "l", "evidence_status": "sufficient", "probabilities": {"gain_gt_0": 0.55},
            "quantiles": {"q50": 0.003}, "interval80": {"lo": -0.0604, "hi": 0.1}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, L=l_ok)})
    assert v["line"].endswith("is about 0% (80% range \u22126% to +10%).") and "-6%" not in v["line"]
    assert v["gain_median"] == 0.003 and v["gain_kind"] == "forecast"
    # gain values missing but P exists -> ends after the confidence clause
    b_nogain = {"model_id": "b", "evidence_status": "sufficient", "probabilities": {"gain_gt_0": 0.82}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, B=b_nogain)})
    assert v["line"].endswith("is 82% (stage B model).")
    assert v["gain_median"] is v["gain_lo"] is v["gain_hi"] is v["gain_kind"] is None
    a_nogain = {k: x for k, x in A.items() if k not in ("quantiles", "interval80")}
    v = verdict({"prediction": _pred(A=a_nogain)})
    assert v["line"].endswith("is 74% (stage A base rate).") and v["gain_kind"] is None


def test_prospect_bands():
    def pr(p):
        return verdict({"prediction": _pred(A={**A, "probabilities": {"gain_gt_0": p}})})["prospect"]
    assert [pr(0.6), pr(0.85), pr(0.5999), pr(0.4), pr(0.3999), pr(0.1)] == [
        "positive", "positive", "mixed", "mixed", "negative", "negative"]


SME_W = "SME issue: all models are calibrated on mainboard IPOs only; treat as out of domain."


def test_sme_issue_gets_no_probability_gain_or_prospect():
    resolved = NS(status="succeeded", envelope={"output": {"ipo": {"board": "sme"}}})
    for tasks in ({"prediction": _pred(A={**A, "warnings": [SME_W]})}, {"resolve_ipo": resolved, "prediction": _pred(A=A)},
                  {"resolve_ipo": resolved}):
        v = verdict({"axis_assessment": _axis("weak"), **tasks})
        assert v["line"] == ("Verdict: This is a weak IPO with poor structure; my confidence of it opening positive "
                             "cannot be stated, because this is an SME issue and the platform's models are calibrated "
                             "on mainboard IPOs only.")
        assert v["out_of_domain"] == "sme" and "SME" in v["basis"]
        assert all(v[k] is None for k in ("stage", "p_open_above_issue", "gain_median", "gain_lo", "gain_hi",
                                          "gain_kind", "prospect"))
    assert verdict({"prediction": _pred(A=A)})["out_of_domain"] is None


def _scored(label, score, n_flags=0, n_findings=0):
    axes = [{"axis": "business_quality", "label": "insufficient_evidence", "score": None},
            {"axis": "governance_forensics", "label": "strong", "score": 1.0},
            {"axis": "valuation", "label": "adequate", "score": 0.5},
            {"axis": "summary", "label": label, "score": score}]
    finding = {"type": "red_flag", "materiality": "high", "evidence": [{"verification": "quote_matched"}]}
    return ({"axis_assessment": NS(status="succeeded", envelope={"output": {"axes": axes}}),
             "red_flags": NS(status="succeeded", executor="code",
                             envelope={"output": {"flags": [{"severity": "concern"}] * n_flags}})},
            [NS(status="succeeded", executor="llm", envelope={"findings": [finding] * n_findings})])


def test_penalty_lowers_the_label_and_says_why():
    tasks, extra = _scored("strong", 0.75, n_flags=1, n_findings=10)
    v = verdict(tasks, extra)
    assert v["structure_label"] == "adequate" and "moderate IPO with mixed structure" in v["line"]
    assert (v["summary_score"], v["penalty"], v["adjusted_score"]) == (0.75, 0.25, 0.5)
    assert v["basis"] == ("Summary rated strong (0.75) on 2 of 4 areas; lowered to moderate after 0.25 of red-flag "
                          "penalties (1 rule flag, 10 verified high-materiality findings).")


def test_no_penalty_means_no_change():
    v = verdict(*_scored("strong", 0.75))
    assert v["structure_label"] == "strong" and v["penalty"] == 0 and v["adjusted_score"] == 0.75
    assert v["basis"] is None
    v = verdict(*_scored("strong", 0.75, n_flags=1))      # penalised but still in the strong band
    assert v["structure_label"] == "strong" and v["adjusted_score"] == 0.7 and v["basis"] is None


def test_penalty_never_raises_a_label():
    # the summary engine caps some high scores at adequate: the adjusted score must not undo that
    assert verdict(*_scored("adequate", 0.9, n_flags=1))["structure_label"] == "adequate"
    assert verdict(*_scored("weak", 0.39, n_flags=1))["structure_label"] == "weak"


def test_insufficient_evidence_is_unchanged_by_penalties():
    v = verdict(*_scored("insufficient_evidence", None, n_flags=2, n_findings=3))
    assert v["structure_label"] == "insufficient_evidence" and "not enough verified evidence" in v["line"]
    assert v["adjusted_score"] is None and v["penalty"] == 0.16 and v["basis"] is None
