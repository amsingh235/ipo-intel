"""Research ranking: score, penalties, cap, unranked handling, ordering, and the page's JSON blob."""
from types import SimpleNamespace as NS

from ipo_intel.agents import rank
from ipo_intel.agents.rank import order, score_tasks


def _axes(**scores):
    axes = [{"axis": k, "label": "x", "score": v, "insufficient": v is None, "rationale": f"why {k}"}
            for k, v in scores.items()]
    return NS(status="succeeded", executor="code", envelope={"output": {"axes": axes}})


def _flags(*sev):
    return NS(status="succeeded", executor="code",
              envelope={"output": {"flags": [{"severity": s, "title": f"flag {i}"} for i, s in enumerate(sev)]}})


def _llm(n_verified=0, n_unverified=0, high=True):
    ev = lambda v: [{"verification": v}]  # noqa: E731
    fs = [{"type": "red_flag", "materiality": "high" if high else "low", "claim": f"c{i}", "evidence": ev("quote_matched")}
          for i in range(n_verified)]
    fs += [{"type": "red_flag", "materiality": "high", "claim": "u", "evidence": ev("unverified")}] * n_unverified
    return NS(status="succeeded", executor="llm", envelope={"findings": fs})


def test_base_is_mean_of_scored_axes_and_skips_insufficient():
    r = score_tasks({"axis_assessment": _axes(business_quality=0.6, governance_forensics=0.2, valuation=None,
                                              listing_outlook=None)})
    assert r["axes_scored"] == 2 and abs(r["base"] - 0.4) < 1e-9 and abs(r["score"] - 0.4) < 1e-9


def test_rule_flag_penalties_only_concern_and_critical():
    r = score_tasks({"axis_assessment": _axes(business_quality=0.8), "red_flags": _flags("concern", "critical", "watch")})
    assert r["n_rule_flags"] == 2 and abs(r["score"] - 0.7) < 1e-9
    assert r["flag_counts"] == {"concern": 1, "critical": 1, "watch": 1}


def test_finding_penalty_counts_only_verified_high_and_is_capped():
    ax = {"axis_assessment": _axes(business_quality=0.9)}
    llm = _llm(n_verified=3, n_unverified=4)
    r = score_tasks({**ax, "x": llm}, [llm])
    assert r["n_verified_findings"] == 3 and abs(r["score"] - 0.84) < 1e-9
    big = _llm(n_verified=15)
    r = score_tasks(ax, [big])
    assert abs(r["penalty_findings"] - 0.20) < 1e-9 and abs(r["score"] - 0.70) < 1e-9
    assert score_tasks(ax, [_llm(n_verified=3, high=False)])["n_verified_findings"] == 0


def test_score_clamped_and_unranked_when_no_axis_scored():
    r = score_tasks({"axis_assessment": _axes(business_quality=0.1), "red_flags": _flags(*["critical"] * 5)})
    assert r["score"] == 0.0
    r = score_tasks({"axis_assessment": _axes(business_quality=None, valuation=None)})
    assert r["base"] is None and r["score"] is None and r["axes_scored"] == 0 and r["why_up"] is None


def test_why_lines_copy_stored_text():
    r = score_tasks({"axis_assessment": _axes(business_quality=0.3, governance_forensics=0.9),
                     "red_flags": _flags("watch", "concern")}, [])
    assert r["why_up"]["text"] == "why governance_forensics"
    assert r["why_down"]["text"] == "flag 1"  # most severe first
    r = score_tasks({"axis_assessment": _axes(business_quality=0.3)}, [_llm(n_verified=1)])
    assert r["why_down"]["text"] == "c0"


def test_order_ties_and_unranked_last():
    items = [{"id": "u", "score": None, "p_open_above_issue": 0.9},
             {"id": "b", "score": 0.5, "p_open_above_issue": 0.6, "pe_high": 30},
             {"id": "a", "score": 0.5, "p_open_above_issue": 0.7, "pe_high": 50},
             {"id": "c", "score": 0.5, "p_open_above_issue": 0.6, "pe_high": 20},
             {"id": "d", "score": 0.5, "p_open_above_issue": 0.6, "pe_high": None},
             {"id": "top", "score": 0.8, "p_open_above_issue": None}]
    out = order(items)
    assert [x["id"] for x in out] == ["top", "a", "c", "b", "d", "u"]
    assert [x["rank"] for x in out] == [1, 2, 3, 4, 5, None]


def test_html_json_blob_has_no_raw_closing_tag(monkeypatch):
    item = {"run_id": 1, "company": "</script><b>X</b>", "score": 0.5, "axes_scored": 1, "axes": [], "flag_counts": {},
            "close_date": "2026-12-17", "link": None, "p_open_above_issue": 0.5, "line": "a </div> b",
            "penalty_rules": 0, "penalty_findings": 0, "n_verified_findings": 0, "rank": 1}
    monkeypatch.setattr(rank, "rank_runs", lambda ids, db_url=None: {"generated": "now", "formula": "f", "items": [item]})
    page = rank.build_rank_page([1], {1: "https://example.com/r"})
    blob = page.split('id="data">')[1].split("</script>")[0]
    assert "</" not in blob and "\\u003c/script" in blob
    assert "Upcoming IPOs: research ranking" in page and "not a recommendation" in page
