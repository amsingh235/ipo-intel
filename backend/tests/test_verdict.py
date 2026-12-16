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
     "track_record": {"n_history": 102, "period": "2021-12-20..2023-12-29"}}


def test_stage_a_base_rate_is_labelled_as_such():
    v = verdict({"axis_assessment": _axis("weak"), "prediction": _pred(A=A)})
    assert v["line"] == ("Verdict: This is a weak IPO with poor structure; my confidence of it opening positive "
                         "(above the issue price) is 74% (stage A base rate).")
    assert v["stage"] == "A" and v["p_open_above_issue"] == 0.7427
    assert "102 mainboard IPOs" in v["basis"] and "not a forecast specific to this IPO" in v["basis"]


def test_latest_gated_stage_wins_and_direction_follows_probability():
    b_ok = {"model_id": "b", "evidence_status": "sufficient", "probabilities": {"gain_gt_0": 0.82}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, B=b_ok)})
    assert v["line"] == ("Verdict: This is a strong IPO with good structure; my confidence of it opening positive "
                         "(above the issue price) is 82% (stage B model).")
    b_low = {**b_ok, "probabilities": {"gain_gt_0": 0.3}}
    v = verdict({"axis_assessment": _axis("adequate"), "prediction": _pred(A=A, B=b_low)})
    assert v["line"] == ("Verdict: This is a moderate IPO with mixed structure; my confidence of it opening negative "
                         "(at or below the issue price) is 70% (stage B model).")


def test_a_stage_that_failed_its_gate_is_never_used_as_a_forecast():
    b_fail = {"model_id": "b", "evidence_status": "insufficient", "probabilities": {"gain_gt_0": 0.95}}
    l_fail = {"model_id": "l", "evidence_status": "insufficient", "probabilities": {"gain_gt_0": 0.99}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, B=b_fail, L=l_fail)})
    assert v["stage"] == "A" and "74% (stage A base rate)" in v["line"]


def test_missing_inputs_are_stated_not_filled():
    v = verdict({"axis_assessment": _axis("insufficient_evidence")})
    assert v["line"] == ("Verdict: There is not enough verified evidence to rate this IPO's structure; my confidence "
                         "of it opening positive cannot be stated, because the prediction task did not run.")
    assert v["p_open_above_issue"] is None and v["basis"] is None
    v = verdict({"prediction": NS(status="skipped", envelope=None)})
    assert "cannot be stated" in v["line"]


def test_never_shown_as_certain():
    l_hot = {"model_id": "l", "evidence_status": "sufficient", "probabilities": {"gain_gt_0": 0.9971}}
    v = verdict({"axis_assessment": _axis("strong"), "prediction": _pred(A=A, L=l_hot)})
    assert v["line"].endswith("is more than 99% (stage L model).") and "100%" not in v["line"]
    l_cold = {**l_hot, "probabilities": {"gain_gt_0": 0.002}}
    v = verdict({"axis_assessment": _axis("weak"), "prediction": _pred(A=A, L=l_cold)})
    assert "opening negative (at or below the issue price) is more than 99%" in v["line"]
