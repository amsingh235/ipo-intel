"""Agent runtime tests (module #5). Postgres test DB `ipo_intel_t_agents` (never the product DB).

The Claude transport is a fake injected through client.set_client() in this file only; code-task functions are
monkeypatched where a test needs controlled behaviour. Fixture companies are named TEST_*.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from ipo_intel.agents import catalogue, client, events, executor, planner, pricing, runtime, synthesis, tasks_code, \
    tasks_llm, verify
from ipo_intel.agents.catalogue import TaskSpec
from ipo_intel.agents.client import LLMClient
from ipo_intel.agents.context import RunState, TaskContext
from ipo_intel.agents.errors import NOT_CONFIGURED, TaskFailed
from ipo_intel.contracts import DISCLAIMER, AgentRole, EventType
from ipo_intel.db import create_all, session_scope
from ipo_intel.db.models import (IPO, AgentEvent, AgentTask, Company, Document, DocumentPage, LLMCall, Report,
                                 ResearchRun, Source, SubscriptionSnapshot)

URL = "postgresql+psycopg://ipo:ipo@localhost:5432/ipo_intel_t_agents"
LLM_TYPES = [t for t in catalogue.research_types("full") if catalogue.CATALOGUE[t].executor == "llm"]


# ---------------------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="session", autouse=True)
def _schema():
    create_all(URL)
    with session_scope(URL) as s:
        if s.get(Source, "TEST_source") is None:
            s.add(Source(source_id="TEST_source", name="TEST synthetic fixture", publisher="tests",
                         data_class="third_party", reliability="C", license="test only"))
        if s.get(Source, "TEST_rhp") is None:
            s.add(Source(source_id="TEST_rhp", name="TEST synthetic RHP", publisher="tests",
                         data_class="official", reliability="A", license="test only"))


@pytest.fixture(autouse=True)
def _no_key_client():
    """Default: Claude NOT configured (as in this container). Tests that need Claude inject a fake."""
    client.set_client(LLMClient(configured=False))
    yield
    client.set_client(None)


@pytest.fixture
def ipo_id() -> int:
    with session_scope(URL) as s:
        comp = Company(legal_name=f"TEST_Alpha Widgets {uuid.uuid4().hex[:8]} Limited")
        s.add(comp)
        s.flush()
        ipo = IPO(company_id=comp.id, board="mainboard", status="closed", open_date=date(2026, 12, 1),
                  close_date=date(2026, 12, 3), price_band_low=95.0, price_band_high=100.0, lot_size=150,
                  issue_size_cr=500.0, fresh_issue_cr=200.0, ofs_cr=300.0, sector="TEST sector",
                  source_id="TEST_source", data_class="third_party")
        s.add(ipo)
        s.flush()
        for cat, x in (("retail", 4.0), ("qib", 20.0), ("total", 10.0)):
            s.add(SubscriptionSnapshot(ipo_id=ipo.id, category=cat, times_subscribed=x, is_final=True,
                                       as_of=datetime(2026, 12, 3, 12, tzinfo=timezone.utc),
                                       source_id="TEST_source", data_class="third_party"))
        return ipo.id


# ---------------------------------------------------------------------------------------------- fake Claude
def usage(inp=1000, out=500, cache_read=0):
    return SimpleNamespace(input_tokens=inp, output_tokens=out, cache_read_input_tokens=cache_read,
                           cache_creation_input_tokens=0, cache_creation=None, server_tool_use=None)


def message(content, stop="end_turn", u=None, details=None):
    return SimpleNamespace(content=content, stop_reason=stop, stop_details=details, usage=u or usage())


def text(t):
    return SimpleNamespace(type="text", text=t)


def tool_use(name, inp, i="tu_1"):
    return SimpleNamespace(type="tool_use", name=name, input=inp, id=i)


class FakeStream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        yield SimpleNamespace(type="message_start", message=SimpleNamespace(usage=self.msg.usage))
        yield SimpleNamespace(type="content_block_delta")
        yield SimpleNamespace(type="message_delta", usage=SimpleNamespace(output_tokens=self.msg.usage.output_tokens))

    def get_final_message(self):
        return self.msg


class FakeRaw:
    """Stands in for anthropic.Anthropic: messages.create / messages.stream -> responder(params)."""

    def __init__(self, responder):
        self.calls: list[tuple[str, dict]] = []
        self.lock = threading.Lock()
        outer = self

        class _M:
            def create(self, **params):
                with outer.lock:
                    outer.calls.append(("create", params))
                r = responder(params)
                if isinstance(r, Exception):
                    raise r
                return r

            def stream(self, **params):
                with outer.lock:
                    outer.calls.append(("stream", params))
                r = responder(params)
                if isinstance(r, Exception):
                    raise r
                return FakeStream(r)

        self.messages = _M()


def submission(claim="TEST finding", evidence=None, **extra):
    return {"summary_markdown": "TEST narrative.", "findings": [
        {"claim": claim, "type": "opinion", "evidence": evidence or [], "confidence": 0.6, "materiality": "medium",
         "axis": "general"}], "data_collected": ["TEST"], "missing_information": [], "contradictions": [],
        "recommendation_to_orchestrator": None, "confidence": 0.5, **extra}


def task_key_of(params) -> str:
    msgs = params["messages"]
    first = msgs[0]["content"]
    blocks = first if isinstance(first, list) else [{"text": first}]
    txt = " ".join(b.get("text", "") for b in blocks if isinstance(b, dict))
    for line in txt.splitlines():
        if line.startswith("Task key: "):
            return line[len("Task key: "):].strip()
    return ""


# ---------------------------------------------------------------------------------------------- helpers
def run_rows(run_id):
    with session_scope(URL) as s:
        run = s.get(ResearchRun, run_id)
        tasks = {t.key: t for t in s.execute(select(AgentTask).where(AgentTask.run_id == run_id)).scalars()}
        evs = s.execute(select(AgentEvent).where(AgentEvent.run_id == run_id).order_by(AgentEvent.id)).scalars().all()
        return run, tasks, evs


def make_run(ipo_id=None, mode="full", budget=10.0, query="TEST query") -> int:
    with session_scope(URL) as s:
        r = ResearchRun(query=query, ipo_id=ipo_id, mode=mode, status="created", budget_usd=budget)
        s.add(r)
        s.flush()
        return r.id


def preset(types: list[str], mode="full") -> planner.PlanOutcome:
    raw = {"rationale": "TEST", "tasks": [{"key": t, "task_type": t, "depends_on": []} for t in types]}
    plan, rej, _ = planner.validate_plan(raw, mode=mode, ensure_spine=False)
    assert not rej
    return planner.PlanOutcome(plan, "rules", [])


def stub_code(monkeypatch, name, fn=None, *, output=None):
    """Replace a code task with a deterministic stub (test-only)."""
    def _f(ctx):
        if fn:
            r = fn(ctx)
            if r is not None:
                return r
        ctx.progress(1, 1, "test units")
        return ctx.envelope(data_collected=[f"TEST stub {name}"], output=output or {})
    monkeypatch.setattr(tasks_code, name, _f)


# ============================================================================================== planner
def test_validate_plan_rejects_bad_nodes():
    raw = {"rationale": "TEST", "tasks": [
        {"key": "resolve_ipo", "task_type": "resolve_ipo", "depends_on": []},
        {"key": "magic", "task_type": "magic_crystal_ball", "depends_on": []},              # unknown type
        {"key": "ratios", "task_type": "ratios", "depends_on": []},                        # missing required
        {"key": "subs", "task_type": "subscription_demand", "depends_on": ["resolve_ipo"]},
        {"key": "pred", "task_type": "prediction", "depends_on": ["nope"]},                # unknown key
        {"key": "news", "task_type": "news_scan", "depends_on": ["subs"]},                 # disallowed dep
        {"key": "subs", "task_type": "subscription_demand", "depends_on": []},             # duplicate key
        {"key": "BAD KEY", "task_type": "base_rates", "depends_on": []},                   # invalid key
        {"key": "allot", "task_type": "allotment_ev", "depends_on": ["pred", "subs"]},     # depends on rejected
        {"key": "disc", "task_type": "discover_ipos", "depends_on": []},                   # discovery only
    ]}
    plan, rejected, notes = planner.validate_plan(raw, mode="full")
    reasons = {r.key: r.reason for r in rejected}
    assert "unknown task type" in reasons["magic"]
    assert "missing required dependency of type 'financial_extract'" in reasons["ratios"]
    assert "unknown key 'nope'" in reasons["pred"]
    assert "may not depend on subscription_demand" in reasons["news"]
    assert reasons["subs"] == "duplicate key"
    assert "invalid key" in reasons["BAD KEY"]
    assert "rejected node 'pred'" in reasons["allot"]
    assert "reserved for discovery" in reasons["disc"]
    keys = [t.key for t in plan.tasks]
    assert {"resolve_ipo", "subs", "verify", "assemble_report"} <= set(keys)   # spine added
    assert any("verify" in n for n in notes)
    # topological order and normalised soft edges
    assert keys.index("resolve_ipo") < keys.index("subs") < keys.index("verify") < keys.index("assemble_report")
    asm = next(t for t in plan.tasks if t.key == "assemble_report")
    assert {"resolve_ipo", "subs", "verify"} <= set(asm.depends_on)


def test_validate_plan_rejects_cycles():
    a = TaskSpec("a", AgentRole.QUANT, "code", "A", "A", "x:y", soft=("b",))
    b = TaskSpec("b", AgentRole.QUANT, "code", "B", "B", "x:y", soft=("a",))
    c = TaskSpec("c", AgentRole.QUANT, "code", "C", "C", "x:y", requires=("a",))
    d = TaskSpec("d", AgentRole.QUANT, "code", "D", "D", "x:y")
    raw = {"rationale": "cycle", "tasks": [{"key": "a", "task_type": "a", "depends_on": ["b"]},
                                           {"key": "b", "task_type": "b", "depends_on": ["a"]},
                                           {"key": "c", "task_type": "c", "depends_on": ["a"]},
                                           {"key": "d", "task_type": "d", "depends_on": ["d"]}]}
    plan, rejected, _ = planner.validate_plan(raw, catalogue={"a": a, "b": b, "c": c, "d": d}, ensure_spine=False)
    reasons = {r.key: r.reason for r in rejected}
    assert reasons["a"] == reasons["b"] == "dependency cycle"
    assert reasons["c"] == "depends on rejected node 'a'"         # downstream of a cycle, not on it
    assert "itself" in reasons["d"]
    assert plan.tasks == []


def test_rules_plan_modes():
    full, rej, _ = planner.validate_plan(planner.plan_rules("full"), mode="full")
    code, rej2, _ = planner.validate_plan(planner.plan_rules("code_only"), mode="code_only")
    assert not rej and not rej2
    assert {t.task_type for t in full.tasks} == set(catalogue.research_types("full"))
    assert all(catalogue.CATALOGUE[t.task_type].executor == "code" for t in code.tasks)
    assert len(catalogue.REPORT_SECTIONS) == 16


# ============================================================================================== executor
def test_topological_order_and_skip_on_failed_dependency(monkeypatch, ipo_id):
    for name in ("load_documents", "offer_terms", "ratios", "red_flags", "valuation", "historical_analogs",
                 "base_rates", "prediction", "gmp_view", "allotment_ev", "axis_assessment"):
        stub_code(monkeypatch, name, lambda ctx: time.sleep(0.05))

    def boom(ctx):
        raise RuntimeError("TEST parser exploded")
    monkeypatch.setattr(tasks_code, "financial_extract", boom)
    rid = runtime.start_run("TEST", ipo_id=ipo_id, mode="code_only", db_url=URL, tick_s=0.02)
    assert runtime.join(rid, 60)
    run, tasks, evs = run_rows(rid)
    assert tasks["financial_extract"].status == "failed"
    assert "RuntimeError: TEST parser exploded" in tasks["financial_extract"].error
    for k in ("ratios", "valuation"):
        assert tasks[k].status == "skipped"
        assert tasks[k].error.startswith("dependency 'financial_extract' failed: RuntimeError")
    assert tasks["axis_assessment"].status == "succeeded"          # soft dependency only
    assert tasks["assemble_report"].status == "succeeded"
    assert run.status == "partial"
    # every task started only after all of its dependencies reached a terminal state
    started = {e.task_id: e.id for e in evs if e.type == "task.started"}
    ended = {e.task_id: e.id for e in evs if e.type in ("task.completed", "task.failed", "task.skipped",
                                                         "task.blocked", "task.stalled")}
    for t in tasks.values():
        if t.id in started:
            for d in t.depends_on:
                assert ended[tasks[d].id] < started[t.id], (t.key, d)


def test_blocked_without_key_code_tasks_still_run(ipo_id):
    assert runtime.llm_configured() is False
    rid = runtime.start_run("TEST", ipo_id=ipo_id, mode="full", db_url=URL)
    assert runtime.join(rid, 120)
    run, tasks, evs = run_rows(rid)
    assert run.plan["planner"] == "rules"
    for t in LLM_TYPES:
        assert tasks[t].status == "blocked" and tasks[t].error == NOT_CONFIGURED
        assert tasks[t].started_at is None                          # never shown as running
    assert tasks["resolve_ipo"].status == "succeeded"
    assert tasks["subscription_demand"].status == "succeeded"
    assert tasks["subscription_demand"].envelope["output"]["latest"]["retail"]["times_subscribed"] == 4.0
    assert tasks["assemble_report"].status == "succeeded"
    assert all(t.status != "running" for t in tasks.values())
    assert NOT_CONFIGURED in run.error and run.status == "partial"
    with session_scope(URL) as s:
        assert s.execute(select(func.count()).select_from(LLMCall).where(LLMCall.run_id == rid)).scalar() == 0
        rep = s.execute(select(Report).where(Report.run_id == rid)).scalar_one()
        sections = rep.sections
        html = rep.html
    assert [x["key"] for x in sections] == [k for k, _ in catalogue.REPORT_SECTIONS]
    assert len(sections) == 16
    exe = sections[0]
    assert exe["status"] == "not_run" and "Not run:" in exe["markdown"] and NOT_CONFIGURED in exe["markdown"]
    assert sections[1]["status"] in ("complete", "partial") and "TEST_Alpha Widgets" in sections[1]["markdown"]
    assert DISCLAIMER in sections[-1]["markdown"].replace("&amp;", "&")
    for sec in sections:
        assert sec["status"] != "not_run" or "Not run:" in sec["markdown"]   # never filler
    assert "<table>" in html
    assert sum(1 for e in evs if e.type == "report.section_ready") == 16
    assert evs[-1].type == "run.completed" and evs[-1].payload["status"] == "partial"


def test_budget_cutoff_blocks_remaining_llm_tasks(monkeypatch, ipo_id):
    big = usage(inp=10_000, out=100_000)        # Sonnet: 0.02 + 1.00 USD > budget 0.5

    def responder(params):
        return message([tool_use("submit_findings", submission())], stop="tool_use", u=big)
    raw = FakeRaw(responder)
    client.set_client(LLMClient(raw, configured=True))
    monkeypatch.setattr(tasks_llm, "_section_blocks", lambda ctx, doc, emit=True: ([], []))
    rid = make_run(ipo_id, budget=0.5)
    ex = executor.RunExecutor(rid, db_url=URL, max_workers=1, tick_s=0.02,
                              plan=preset(["resolve_ipo", "industry_analysis", "synthesis", "independent_review"]))
    ex.execute()
    run, tasks, evs = run_rows(rid)
    assert tasks["industry_analysis"].status == "succeeded"
    for k in ("synthesis", "independent_review"):
        assert tasks[k].status == "blocked" and "budget exhausted" in tasks[k].error
    assert run.cost_usd == pytest.approx(pricing.cost_usd("claude-sonnet-5-5", input_tokens=10_000,
                                                          output_tokens=100_000)[0])
    assert any(e.type == "warning" and e.payload.get("kind") == "budget_exhausted" for e in evs)
    assert "budget exhausted" in run.error
    assert len(raw.calls) == 1


def test_precall_budget_check_refuses_call(ipo_id):
    raw = FakeRaw(lambda p: message([tool_use("submit_findings", submission())], stop="tool_use"))
    client.set_client(LLMClient(raw, configured=True))
    rid = make_run(ipo_id, budget=0.0001)
    ex = executor.RunExecutor(rid, db_url=URL, max_workers=1, tick_s=0.02,
                              plan=preset(["resolve_ipo", "synthesis"]))
    ex.execute()
    _, tasks, _ = run_rows(rid)
    assert tasks["synthesis"].status == "blocked" and "budget would be exceeded" in tasks["synthesis"].error
    assert raw.calls == []                                         # nothing was sent


def test_cancellation(monkeypatch, ipo_id):
    entered = threading.Event()

    def slow(ctx):
        for i in range(200):                                       # live work: reports progress every step
            entered.set()
            ctx.progress(i, 200, "TEST units")
            ctx.check_stop()
            time.sleep(0.05)
    stub_code(monkeypatch, "subscription_demand", slow)
    rid = runtime.start_run("TEST", ipo_id=ipo_id, mode="code_only", db_url=URL, tick_s=0.02, max_workers=1)
    assert entered.wait(30)
    assert runtime.cancel_run(rid, db_url=URL) == "cancelling"
    assert runtime.join(rid, 60)
    run, tasks, evs = run_rows(rid)
    assert run.status == "cancelled"
    assert tasks["subscription_demand"].status == "cancelled"
    assert any(t.status == "cancelled" and t.error == "run cancelled" and t.started_at is None
               for t in tasks.values())
    assert evs[-1].type == "run.completed" and evs[-1].payload["status"] == "cancelled"
    assert runtime.cancel_run(rid, db_url=URL) == "cancelled"     # terminal: unchanged


def test_stall_detection(monkeypatch, ipo_id):
    def silent(ctx):
        time.sleep(2.5)                                            # no heartbeat, no progress
    stub_code(monkeypatch, "subscription_demand", silent)
    for name in ("prediction", "allotment_ev", "load_documents", "financial_extract", "red_flags",
                 "historical_analogs", "base_rates", "gmp_view", "axis_assessment", "offer_terms", "ratios",
                 "valuation"):
        stub_code(monkeypatch, name)
    rid = runtime.start_run("TEST", ipo_id=ipo_id, mode="code_only", db_url=URL, stall_seconds=1.0, tick_s=0.05)
    assert runtime.join(rid, 60)
    time.sleep(2.0)                                                # let the abandoned worker return
    run, tasks, evs = run_rows(rid)
    t = tasks["subscription_demand"]
    assert t.status == "stalled" and "no heartbeat" in t.error
    assert tasks["allotment_ev"].status == "skipped" and "stalled" in tasks["allotment_ev"].error
    assert any(e.type == "task.stalled" and e.task_id == t.id for e in evs)
    with session_scope(URL) as s:                                  # result never overwrote the stalled state
        assert s.get(AgentTask, t.id).status == "stalled"


def test_recover_stalled(ipo_id):
    rid = make_run(ipo_id)
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    with session_scope(URL) as s:
        run = s.get(ResearchRun, rid)
        run.status = "running"
        s.add(AgentTask(run_id=rid, key="resolve_ipo", role="orchestrator", task_type="resolve_ipo", title="t",
                        executor="code", status="running", started_at=old, last_heartbeat_at=old))
        s.add(AgentTask(run_id=rid, key="verify", role="independent_reviewer", task_type="verify", title="t",
                        executor="code", status="queued"))
        s.add(AgentEvent(run_id=rid, type="run.status", payload={"status": "running"}, ts=old))
    n = runtime.recover_stalled(URL)
    assert n >= 1
    run, tasks, _ = run_rows(rid)
    assert tasks["resolve_ipo"].status == "stalled"
    assert tasks["verify"].status == "cancelled"
    assert run.status == "failed" and "executor stopped" in run.error


# ============================================================================================== events
def test_event_ordering_and_resume_concurrent():
    rid = make_run()

    def burst(n):
        for i in range(25):
            with session_scope(URL) as s:
                events.emit(s, rid, EventType.WARNING, payload={"writer": n, "i": i})
    threads = [threading.Thread(target=burst, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    with session_scope(URL) as s:
        evs = events.events_after(s, rid, 0, limit=1000)
        ids = [e.id for e in evs]
        assert len(evs) == 200 and ids == sorted(ids)
        for n in range(8):   # per-writer order preserved
            seq = [e.payload["i"] for e in evs if e.payload["writer"] == n]
            assert seq == list(range(25))
        mid = ids[99]
        rest = events.events_after(s, rid, mid)
        assert [e.id for e in rest] == ids[100:]
        page = events.events_after(s, rid, 0, limit=10)
        assert [e.id for e in page] == ids[:10]
        assert all(e.type == EventType.WARNING and e.run_id == rid for e in evs)


def test_events_after_resolves_task_key(ipo_id):
    rid = runtime.start_run("TEST", ipo_id=ipo_id, mode="code_only", db_url=URL)
    assert runtime.join(rid, 120)
    with session_scope(URL) as s:
        evs = events.events_after(s, rid, 0)
        assert evs[0].type == EventType.RUN_CREATED and evs[-1].type == EventType.RUN_COMPLETED
        keys = {e.task_key for e in evs if e.type == EventType.TASK_QUEUED}
        assert "resolve_ipo" in keys and "assemble_report" in keys
        prog = [e for e in evs if e.type == EventType.TASK_PROGRESS]
        assert prog and all({"done", "total", "unit"} <= set(e.payload) for e in prog)


# ============================================================================================== verify
def _verify_ctx(run_id, doc_id, ipo_id):
    with session_scope(URL) as s:
        t = AgentTask(run_id=run_id, key="verify", role="independent_reviewer", task_type="verify", title="v",
                      executor="code", status="running", started_at=datetime.now(timezone.utc))
        s.add(t)
        s.flush()
        tid = t.id
    state = RunState(run_id=run_id, db_url=URL, query="TEST", mode="full", ipo_id=ipo_id, document_ids={doc_id})
    return TaskContext(state, task_id=tid, key="verify", spec=catalogue.CATALOGUE["verify"], title="v",
                       objective="v", params={}, deps={})


def test_verify_downgrades_on_quote_mismatch(monkeypatch, ipo_id):
    page_text = "TEST RHP page. Our top five customers contributed 81.2% of revenue from operations in FY2026."
    with session_scope(URL) as s:
        d = Document(ipo_id=ipo_id, doc_type="RHP", title="TEST RHP", sha256="0" * 64, n_pages=1,
                     status="segmented", source_id="TEST_rhp")
        s.add(d)
        s.flush()
        s.add(DocumentPage(document_id=d.id, page_no=7, text=page_text))
        doc_id = d.id

    def fake_verify_quote(session, document_id, page_no, quote):   # test-only stand-in for documents.service
        pg = session.get(DocumentPage, (document_id, 7))
        found = pg is not None and quote in pg.text
        return SimpleNamespace(found=found, page_no=7 if found else None, score=1.0 if found else 0.1,
                               method="exact")
    real_require = verify.require
    monkeypatch.setattr(verify, "require", lambda m, a: fake_verify_quote if a == "verify_quote" else real_require(m, a))

    rid = make_run(ipo_id)
    env = {"task_key": "drhp_business", "role": "drhp_forensic_analyst", "objective": "o",
           "executor": {"kind": "llm", "model": "claude-sonnet-5-5"},
           "findings": [
               {"claim": "Top five customers are 81.2% of revenue", "type": "fact", "data_class": "ai_interpretation",
                "evidence": [{"document_id": doc_id, "page": 3, "quote": "top five customers contributed 81.2%"}]},
               {"claim": "Promoter pledged all shares", "type": "fact", "data_class": "ai_interpretation",
                "evidence": [{"document_id": doc_id, "page": 7, "quote": "promoters have pledged 100% of shares"}]},
               {"claim": "Unsupported fact", "type": "fact", "evidence": []},
               {"claim": "Speculative opinion", "type": "opinion", "evidence": [], "confidence": 0.9},
               {"claim": "Web claim", "type": "reported_claim",
                "evidence": [{"url": "https://example.com/never-retrieved"}]}]}
    with session_scope(URL) as s:
        s.add(AgentTask(run_id=rid, key="drhp_business", role="drhp_forensic_analyst", task_type="drhp_business",
                        title="b", executor="llm", status="succeeded", envelope=env))
    ctx = _verify_ctx(rid, doc_id, ipo_id)
    out = verify.run_verify(ctx)
    _, tasks, evs = run_rows(rid)
    f = {x["claim"]: x for x in tasks["drhp_business"].envelope["findings"]}
    ok = f["Top five customers are 81.2% of revenue"]
    assert ok["evidence"][0]["verification"] == "quote_matched" and ok["evidence"][0]["page"] == 7
    assert ok["data_class"] == "official"                          # takes the document's class
    bad = f["Promoter pledged all shares"]
    assert bad["data_class"] == "unverified" and bad["evidence"][0]["verification"] == "quote_mismatch"
    assert "Unsupported fact" not in f                             # fact without evidence dropped
    assert f["Speculative opinion"]["data_class"] == "unverified" and f["Speculative opinion"]["confidence"] <= 0.3
    assert f["Web claim"]["data_class"] == "unverified"
    kinds = [e.payload["kind"] for e in evs if e.type == "review.challenge"]
    assert {"quote_mismatch", "page_mismatch", "no_evidence", "url_not_retrieved"} <= set(kinds)
    assert any(e.type == "review.resolved" for e in evs)            # page corrected
    assert out.output["quote_mismatch"] == 1 and out.output["dropped"] == 1


def test_verify_flags_number_conflicts(ipo_id):
    rid = make_run(ipo_id)
    calc = lambda v: {"task_key": "x", "role": "orchestrator", "objective": "o", "executor": {"kind": "code"},
                      "calculations": [{"name": "price_band_high", "formula_ref": "t", "result": v}]}  # noqa: E731
    with session_scope(URL) as s:
        s.add(AgentTask(run_id=rid, key="resolve_ipo", role="orchestrator", task_type="resolve_ipo", title="r",
                        executor="code", status="succeeded", envelope=calc(100.0)))
        s.add(AgentTask(run_id=rid, key="offer_terms", role="drhp_forensic_analyst", task_type="offer_terms",
                        title="o", executor="code", status="succeeded", envelope=calc(110.0)))
    out = verify.run_verify(_verify_ctx(rid, -1, ipo_id))
    assert out.output["number_conflicts"][0]["name"] == "price_band_high"


# ============================================================================================== full fake-LLM run
def test_llm_run_with_fake_client(monkeypatch, ipo_id):
    monkeypatch.setattr(tasks_llm, "_section_blocks", lambda ctx, doc, emit=True: ([], []))
    stub_code(monkeypatch, "prediction", output={"predictions": {"A": None, "B": None, "L": None}, "stages": []})
    plan = {"rationale": "TEST plan", "tasks": [
        {"key": "resolve_ipo", "task_type": "resolve_ipo", "title": "r", "objective": "o", "depends_on": [],
         "focus": None},
        {"key": "subs", "task_type": "subscription_demand", "title": "s", "objective": "o",
         "depends_on": ["resolve_ipo"], "focus": None},
        {"key": "pred", "task_type": "prediction", "title": "p", "objective": "o", "depends_on": ["resolve_ipo"],
         "focus": None},
        {"key": "quant", "task_type": "quant_explanation", "title": "q", "objective": "o", "depends_on": ["pred"],
         "focus": "TEST focus"},
        {"key": "ghost", "task_type": "telepathy", "title": "x", "objective": "o", "depends_on": [], "focus": None},
        {"key": "ratios", "task_type": "ratios", "title": "x", "objective": "o", "depends_on": ["subs"],
         "focus": None},
        {"key": "verify", "task_type": "verify", "title": "v", "objective": "o", "depends_on": ["quant"],
         "focus": None},
        {"key": "synth", "task_type": "synthesis", "title": "s", "objective": "o", "depends_on": ["verify"],
         "focus": None},
        {"key": "review", "task_type": "independent_review", "title": "r", "objective": "o",
         "depends_on": ["synth"], "focus": None},
        {"key": "report", "task_type": "assemble_report", "title": "a", "objective": "o", "depends_on": [],
         "focus": None}]}

    def responder(params):
        if params.get("output_config", {}).get("format"):            # planner (structured output)
            return message([SimpleNamespace(type="thinking", thinking=""), text(json.dumps(plan))])
        key = task_key_of(params)
        if key == "review":
            return message([], stop="refusal", details=SimpleNamespace(category="cyber", explanation=None))
        if key == "synth":
            return message([tool_use("submit_findings", submission(
                verdict_markdown="Verdict TEST: ratings as computed; 987.65 is untraceable."))], stop="tool_use")
        if key == "quant" and len(params["messages"]) == 1:       # first turn: use a tool, then submit
            return message([tool_use("get_ipo_facts", {"ipo_id": 0}, "tu_q1")], stop="tool_use")
        return message([tool_use("submit_findings", submission(claim=f"TEST claim from {key}"))], stop="tool_use")
    raw = FakeRaw(responder)
    client.set_client(LLMClient(raw, configured=True))
    rid = runtime.start_run("TEST", ipo_id=ipo_id, mode="full", db_url=URL, tick_s=0.02)
    assert runtime.join(rid, 120)
    run, tasks, evs = run_rows(rid)
    assert run.plan["planner"] == "llm"
    rej = {e.payload["key"]: e.payload["reason"] for e in evs if e.type == "plan.node_rejected"}
    assert "unknown task type" in rej["ghost"] and "ratios" in rej
    assert tasks["quant"].status == "succeeded" and tasks["synth"].status == "succeeded"
    assert tasks["review"].status == "failed" and "refusal" in tasks["review"].error
    assert any(e.type == "warning" and e.payload.get("kind") == "refusal" for e in evs)
    assert run.status == "partial"
    # quant ran its tool loop: tool_result was sent back, and the focus reached the task message
    quant_calls = [p for _, p in raw.calls if task_key_of(p) == "quant"]
    assert len(quant_calls) == 2 and quant_calls[1]["messages"][-1]["content"][0]["type"] == "tool_result"
    assert "TEST focus" in quant_calls[0]["messages"][0]["content"][-1]["text"]
    # API parameter shapes: effort via output_config, no forced tool_choice, no thinking budget, strict tools
    for mode, p in raw.calls:
        assert "tool_choice" not in p and "thinking" not in p and p["output_config"]["effort"]
        for tdef in p.get("tools", []):
            if "input_schema" in tdef:
                assert tdef["strict"] is True and tdef["input_schema"]["additionalProperties"] is False
        assert p["system"][-1]["cache_control"] == {"type": "ephemeral"}
        assert (mode == "stream") == (p["max_tokens"] >= client.STREAM_MIN_MAX_TOKENS)
    assert {m for m, _ in raw.calls} == {"stream", "create"}       # quant (12k) non-streaming, others streamed
    # accounting: one LLMCall row + llm.call event per request, cost from the price table
    with session_scope(URL) as s:
        calls = s.execute(select(LLMCall).where(LLMCall.run_id == rid)).scalars().all()
    assert len(calls) == len(raw.calls) == sum(1 for e in evs if e.type == "llm.call")
    for c in calls:
        assert c.cost_usd == pytest.approx(pricing.cost_usd(c.model, input_tokens=c.input_tokens,
                                                            output_tokens=c.output_tokens)[0])
    assert run.cost_usd == pytest.approx(sum(c.cost_usd for c in calls))
    assert {c.model for c in calls} == {"claude-opus-5-5", "claude-haiku-5-5"}
    assert any(c.stop_reason == "refusal" for c in calls)
    # verify downgraded the evidence-less LLM finding; findings were streamed as events
    qf = tasks["quant"].envelope["findings"][0]
    assert qf["data_class"] == "unverified"
    assert any(e.type == "finding.emitted" for e in evs)
    # report: synthesis narrative present, untraceable number flagged, verdict ends with the disclaimer
    with session_scope(URL) as s:
        rep = s.execute(select(Report).where(Report.run_id == rid)).scalar_one()
    sec = {x["key"]: x for x in rep.sections}
    assert sec["executive_summary"]["status"] == "complete" and "TEST narrative" in sec["executive_summary"]["markdown"]
    assert "987.65" in sec["review"]["markdown"]
    assert any(e.type == "review.challenge" and e.payload.get("kind") == "untraced_number" for e in evs)
    assert "Not run:" in sec["business"]["markdown"] and "not planned" in sec["business"]["markdown"]


def test_worker_must_submit_or_fail(monkeypatch, ipo_id):
    monkeypatch.setattr(tasks_llm, "_section_blocks", lambda ctx, doc, emit=True: ([], []))
    raw = FakeRaw(lambda p: message([text("I think it is fine.")]))   # never calls submit_findings
    client.set_client(LLMClient(raw, configured=True))
    rid = make_run(ipo_id)
    executor.RunExecutor(rid, db_url=URL, tick_s=0.02, plan=preset(["resolve_ipo", "synthesis"])).execute()
    _, tasks, _ = run_rows(rid)
    assert tasks["synthesis"].status == "failed" and "without calling submit_findings" in tasks["synthesis"].error
    assert len(raw.calls) == 2                                      # one nudge, then honest failure


def test_truncated_output_fails(monkeypatch, ipo_id):
    monkeypatch.setattr(tasks_llm, "_section_blocks", lambda ctx, doc, emit=True: ([], []))
    raw = FakeRaw(lambda p: message([text("partial")], stop="max_tokens"))
    client.set_client(LLMClient(raw, configured=True))
    rid = make_run(ipo_id)
    executor.RunExecutor(rid, db_url=URL, tick_s=0.02, plan=preset(["resolve_ipo", "synthesis"])).execute()
    _, tasks, _ = run_rows(rid)
    assert tasks["synthesis"].status == "failed" and "max_tokens" in tasks["synthesis"].error


# ============================================================================================== client
def _api_error(cls, status, etype):
    import httpx2
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx2.Response(status, request=req, headers={"retry-after": "0"})
    return cls("TEST error", response=resp, body={"type": "error", "error": {"type": etype, "message": "x"}})


def test_client_retries_overloaded_then_records(ipo_id):
    import anthropic
    seq = [_api_error(anthropic.OverloadedError, 529, "overloaded_error"),
           _api_error(anthropic.RateLimitError, 429, "rate_limit_error"),
           message([text("ok")])]
    raw = FakeRaw(lambda p: seq.pop(0))
    slept = []
    llm = LLMClient(raw, configured=True, sleep=slept.append)
    rid = make_run(ipo_id)
    msg = llm.call(client.CallScope(run_id=rid, db_url=URL), tier="extractor", system="s",
                   messages=[{"role": "user", "content": "hi"}], max_tokens=1000)
    assert client.text_of(msg) == "ok" and len(slept) == 2 and len(raw.calls) == 3
    _, _, evs = run_rows(rid)
    assert [e.payload["kind"] for e in evs if e.type == "warning"] == ["llm_retry", "llm_retry"]
    with session_scope(URL) as s:
        assert s.execute(select(func.count()).select_from(LLMCall).where(LLMCall.run_id == rid)).scalar() == 1


def test_client_auth_error_blocks_and_never_leaks(monkeypatch, ipo_id):
    import anthropic
    raw = FakeRaw(lambda p: _api_error(anthropic.AuthenticationError, 401, "authentication_error"))
    llm = LLMClient(raw, configured=True, sleep=lambda s: None)
    rid = make_run(ipo_id)
    with pytest.raises(client.LLMUnavailable):
        llm.call(client.CallScope(run_id=rid, db_url=URL), tier="analyst", system="s",
                 messages=[{"role": "user", "content": "hi"}], max_tokens=1000)
    assert len(raw.calls) == 1                                      # not retried


def test_llm_configured_reads_env_without_revealing(monkeypatch):
    client.set_client(None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-TEST-dummy-not-a-key")
    monkeypatch.setattr(client, "_cred_cache", None)
    assert runtime.llm_configured() is True
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(client, "_cred_cache", None)
    assert runtime.llm_configured() is False


def test_pricing_table():
    assert pricing.cost_usd("claude-opus-5-5", input_tokens=1_000_000, output_tokens=1_000_000)[0] == 24.0
    assert pricing.cost_usd("claude-haiku-5-5", input_tokens=50_000)[0] == pytest.approx(0.005)
    assert pricing.cost_usd("claude-haiku-5-5", input_tokens=200_000)[0] == pytest.approx(0.1)  # >100K card
    assert pricing.cost_usd("claude-sonnet-5-5", cache_read_tokens=1_000_000, web_search_requests=3)[0] == \
        pytest.approx(0.13)
    cost, known = pricing.cost_usd("claude-unknown-9", input_tokens=1_000_000)
    assert not known and cost == 4.0                                # conservative upper bound, flagged


# ============================================================================================== discovery
def test_discovery_blocked_without_key():
    rid = runtime.start_discovery(db_url=URL)
    run, tasks, evs = run_rows(rid)
    assert run.status == "blocked" and NOT_CONFIGURED in run.error
    assert tasks["discover_ipos"].status == "blocked" and tasks["discover_ipos"].error == NOT_CONFIGURED
    assert tasks["upsert_discovered"].status == "skipped"
    assert evs[-1].type == "run.failed" and evs[-1].payload["status"] == "blocked"


def test_discovery_upserts_only_sourced_mainboard(monkeypatch):
    name = f"TEST_Discovered {uuid.uuid4().hex[:6]} Limited"
    nse = f"https://www.nseindia.com/market-data/issue-information?symbol=T{uuid.uuid4().hex[:5]}"
    blog = f"https://ipo-blog.example.com/{uuid.uuid4().hex[:6]}"
    open_d = (date.today() + timedelta(days=5)).isoformat()
    cands = [
        {"company_name": name, "board": "mainboard", "exchanges": "NSE, BSE", "status_reported": "upcoming",
         "open_date": open_d, "close_date": (date.today() + timedelta(days=7)).isoformat(), "listing_date": None,
         "price_band_low": 200, "price_band_high": 190, "lot_size": 75, "issue_size_cr": 1200.5,
         "fresh_issue_cr": None, "ofs_cr": None, "lead_managers": ["TEST Capital"], "registrar": None,
         "source_urls": [nse, blog], "notes": None},
        {"company_name": "TEST_SME Co Limited", "board": "sme", "source_urls": [blog], "lead_managers": []},
        {"company_name": "TEST_Ghost Limited", "board": "mainboard", "open_date": open_d, "lead_managers": [],
         "source_urls": ["https://not-retrieved.example.org/x"]},
    ]

    def responder(params):
        if len(params["messages"]) == 1:
            return message([SimpleNamespace(type="server_tool_use", name="web_search", id="s1"),
                            SimpleNamespace(type="web_search_tool_result", tool_use_id="s1", content=[
                                SimpleNamespace(type="web_search_result", url=nse, title="NSE issue page",
                                                page_age=None),
                                SimpleNamespace(type="web_search_result", url=blog, title="blog", page_age=None)]),
                            tool_use("submit_candidates", {"candidates": cands, "missing_information": []})],
                           stop="tool_use")
        raise AssertionError("unexpected extra call")
    client.set_client(LLMClient(FakeRaw(responder), configured=True))
    rid = runtime.start_discovery(db_url=URL)
    assert runtime.join(rid, 60)
    run, tasks, evs = run_rows(rid)
    assert tasks["discover_ipos"].status == "succeeded" and tasks["upsert_discovered"].status == "succeeded"
    out = tasks["upsert_discovered"].envelope["output"]
    assert len(out["created"]) == 1 and out["created"][0]["status"] == "upcoming"
    reasons = " ".join(e["reason"] for e in out["excluded"])
    assert "board 'sme'" in reasons and "was actually retrieved" in reasons
    with session_scope(URL) as s:
        ipo = s.get(IPO, out["created"][0]["ipo_id"])
        assert ipo.company.legal_name == name and ipo.data_class == "third_party"
        assert ipo.price_band_low is None and ipo.price_band_high is None     # inverted band rejected, not guessed
        assert ipo.lot_size == 75 and ipo.issue_size_cr == 1200.5 and ipo.fresh_issue_cr is None
        src = s.get(Source, ipo.source_id)
        assert src.url == nse and src.data_class == "third_party" and src.reliability == "A"
        blog_src = s.execute(select(Source).where(Source.url == blog)).scalar_one()
        assert blog_src.data_class == "unverified"
    assert sum(1 for e in evs if e.type == "source.fetched") == 2


# ============================================================================================== report helpers
def test_report_escapes_untrusted_text():
    env = {"findings": [{"claim": "<script>alert(1)</script>", "type": "opinion", "data_class": "unverified",
                         "evidence": [{"quote": "<img src=x onerror=1>", "document_id": 1, "page": 2}],
                         "materiality": "low", "confidence": 0.1}], "output": {"summary_markdown": "<b>x</b>"}}
    md = synthesis.r_narrative("business")(env)
    assert "<script>" not in md and "<img" not in md and "<b>" not in md


def test_untraced_number_heuristic():
    corpus = synthesis.corpus_numbers([json.dumps({"median_gain": 0.345, "issue_size_cr": 740.0, "lot": 28})])
    assert synthesis.untraced_numbers("Median gain 34.5% on a ₹740 crore issue, lot 28 in 2023.", corpus) == []
    assert synthesis.untraced_numbers("Margin of 61.3% is unusual.", corpus) == ["61.3"]


def test_dependency_unavailable_message():
    with pytest.raises(TaskFailed) as ei:
        tasks_code.require("ipo_intel.no_such_module_xyz", "f")
    assert str(ei.value).startswith("dependency unavailable: ipo_intel.no_such_module_xyz.f: ModuleNotFoundError")


# ============================================================================================== external worker
TEST_PAGES = [
    "TEST_Alpha Widgets RED HERRING PROSPECTUS. Synthetic fixture text for tests only.",
    "RISK FACTORS\nTEST risk: the company derives 64.5% of its revenue from its single largest customer, "
    "TEST Customer One, under a contract that expires in March 2027.",
    "OBJECTS OF THE OFFER\nTEST objects: repayment of borrowings of Rs 120.0 crore availed from a promoter group "
    "entity.",
]


@pytest.fixture
def ipo_with_doc(ipo_id):
    from ipo_intel.documents import service as docs
    with session_scope(URL) as s:
        doc = docs.ingest_text_pages(s, ipo_id=ipo_id, pages=list(TEST_PAGES), doc_type="RHP",
                                     source_id="TEST_rhp", title="TEST RHP")
        return ipo_id, doc.id


def _envelope(doc_id, good_quote, bad_quote):
    return {"summary_markdown": "TEST external worker narrative.",
            "findings": [
                {"claim": "Single-customer concentration of 64.5% of revenue", "type": "fact",
                 "evidence": [{"document_id": doc_id, "page": 2, "quote": good_quote, "url": None}],
                 "confidence": 0.8, "materiality": "high", "axis": "business_quality"},
                {"claim": "Promoters have pledged their shares", "type": "fact",
                 "evidence": [{"document_id": doc_id, "page": 2, "quote": bad_quote, "url": None}],
                 "confidence": 0.7, "materiality": "high", "axis": "governance_forensics"},
                {"claim": "Fact with no evidence at all", "type": "fact", "evidence": [], "confidence": 0.9,
                 "materiality": "low", "axis": "general"}],
            "data_collected": ["TEST pages 1-3"], "missing_information": [], "contradictions": [],
            "recommendation_to_orchestrator": None, "confidence": 0.6}


def test_effective_mode_external_switch(monkeypatch):
    monkeypatch.setenv("IPO_EXTERNAL_WORKER", "1")
    assert runtime.effective_mode("full") == "external"             # no key configured in tests
    assert runtime.effective_mode("code_only") == "code_only"
    monkeypatch.delenv("IPO_EXTERNAL_WORKER")
    assert runtime.effective_mode("full") == "full"


def test_external_worker_lifecycle(monkeypatch, ipo_with_doc, capsys):
    from ipo_intel.agents import external
    from ipo_intel.agents.errors import AWAITING_WORKER, EXTERNAL_MODEL, NO_WORKER
    ipo_id, doc_id = ipo_with_doc
    rid = external.start("TEST", ipo_id=ipo_id, db_url=URL)
    run, tasks, evs = run_rows(rid)
    assert run.mode == "external" and run.status == "awaiting_worker" and run.plan["planner"] == "rules"
    from ipo_intel.agents.visual import build_visual
    snap = build_visual(rid, URL)                                          # mid-run snapshot page
    import html as _html
    import json as _json
    import re as _re

    def blob(page):                                                        # the embedded run data, one JSON blob
        m = _re.search(r'<script type="application/json" id="data">(.*?)</script>', page, _re.S)
        assert m and "</" not in m.group(1) and "<" not in m.group(1)       # every "<" is written as \u003c
        return _json.loads(m.group(1))
    d0 = blob(snap)
    assert "In progress: snapshot at" in snap and "In progress: snapshot at" in d0["state"]
    assert "drhp_risk_factors" in [t["key"] for t in d0["agents"]["tasks"]]
    assert _html.escape(d0["hero"]["line"]) in snap and d0["hero"]["line"].startswith("Verdict: ")
    assert snap.count('<script') == 2 and snap.index('<script>') > snap.index('</main>')   # data blob + one inline script, last
    assert "The 16-section report is assembled when the run finishes." in snap
    assert tasks["load_documents"].status == "succeeded" and tasks["resolve_ipo"].status == "succeeded"
    t = tasks["drhp_risk_factors"]
    assert t.status == "blocked" and t.error == AWAITING_WORKER and t.started_at is None and t.model is None
    assert tasks["synthesis"].status == "queued" and tasks["assemble_report"].status == "queued"
    assert not any(x.status == "running" for x in tasks.values())          # nothing pretends to work
    assert not any(e.type == "task.started" and e.task_id == t.id for e in evs)

    pend = external.pending(rid, URL)
    keys = [c["key"] for c in pend["claimable"]]
    assert "drhp_risk_factors" in keys and "synthesis" not in keys
    c = next(c for c in pend["claimable"] if c["key"] == "drhp_risk_factors")
    assert c["references"]["primary_document_id"] == doc_id and c["envelope_schema"]["properties"]["findings"]
    assert any(w["key"] == "synthesis" and "drhp_risk_factors" in w["waiting_on"] for w in pend["waiting"])

    b = external.brief(rid, "drhp_risk_factors", URL)
    from ipo_intel.agents import prompts
    assert b["system_prompt"] == prompts.system_prompt("forensic")    # same prompt as the API path
    assert "Task key: drhp_risk_factors" in b["task_message_blocks"][-1]
    with pytest.raises(external.ExternalError):
        external.submit(rid, "drhp_risk_factors", {}, db_url=URL)      # not claimed yet

    out = external.claim(rid, "drhp_risk_factors", db_url=URL)
    assert out["status"] == "running"
    _, tasks, evs = run_rows(rid)
    assert tasks["drhp_risk_factors"].status == "running" and tasks["drhp_risk_factors"].model == EXTERNAL_MODEL
    st = [e for e in evs if e.type == "task.started" and e.task_id == t.id]
    assert st and st[-1].payload["executor"] == "claude_code"
    with pytest.raises(external.ExternalError):
        external.claim(rid, "drhp_risk_factors", db_url=URL)           # already claimed
    external.heartbeat(rid, "drhp_risk_factors", note="reading page 2", db_url=URL)
    page, is_err = external.call_tool(rid, "drhp_risk_factors", "get_page", {"document_id": doc_id, "page": 2},
                                      db_url=URL)
    assert not is_err and "<untrusted_document" in page and "64.5%" in page
    with pytest.raises(external.ExternalError):
        external.submit(rid, "drhp_risk_factors", {"findings": "not a list"}, db_url=URL)   # schema check

    res = external.submit(rid, "drhp_risk_factors",
                          _envelope(doc_id, "derives 64.5% of its revenue from its single largest customer",
                                    "promoters have pledged 100% of their shareholding"), db_url=URL)
    assert res["status"] == "succeeded"
    run, tasks, evs = run_rows(rid)
    env = tasks["drhp_risk_factors"].envelope
    assert env["executor"]["model"] == EXTERNAL_MODEL and env["output"]["usage_known"] is False
    f = {x["claim"]: x for x in env["findings"]}
    good, bad = f["Single-customer concentration of 64.5% of revenue"], f["Promoters have pledged their shares"]
    assert good["evidence"][0]["verification"] == "quote_matched" and good["data_class"] == "official"
    assert bad["evidence"][0]["verification"] == "quote_mismatch" and bad["data_class"] == "unverified"
    assert "Fact with no evidence at all" not in f
    ch = [e for e in evs if e.type == "review.challenge" and e.payload.get("task_key") == "drhp_risk_factors"]
    assert {c.payload["kind"] for c in ch} >= {"quote_mismatch", "no_evidence"}
    done = [e for e in evs if e.type == "task.completed" and e.task_id == t.id][-1]
    assert done.payload["usage"] is None and done.payload["executor"] == "claude_code"
    assert sum(1 for e in evs if e.type == "finding.emitted" and e.task_id == t.id) == 2
    with session_scope(URL) as s:
        assert s.execute(select(func.count()).select_from(LLMCall).where(LLMCall.run_id == rid)).scalar() == 0

    # stall watchdog applies to claimed external tasks
    monkeypatch.setattr(client.settings(), "external_stall_seconds", 1)
    external.claim(rid, "drhp_objects", db_url=URL)
    time.sleep(1.6)
    external.pending(rid, URL)
    _, tasks, evs = run_rows(rid)
    assert tasks["drhp_objects"].status == "stalled"
    assert any(e.type == "task.stalled" and e.task_id == tasks["drhp_objects"].id for e in evs)
    assert external.claim(rid, "drhp_objects", retry=True, db_url=URL)["attempt"] == 2
    monkeypatch.setattr(client.settings(), "external_stall_seconds", 900)
    external.fail(rid, "drhp_objects", "TEST: not attempted", db_url=URL)

    # the worker declines the remaining worker tasks -> verify runs by itself -> synthesis becomes claimable
    while True:          # tasks become claimable in waves as their dependencies finish
        wave = [c["key"] for c in external.pending(rid, URL)["claimable"]
                if c["key"] not in ("synthesis", "independent_review")]
        if not wave:
            break
        for k in wave:
            external.fail(rid, k, "TEST: not attempted", db_url=URL)
    _, tasks, _ = run_rows(rid)
    assert tasks["verify"].status == "succeeded"
    assert tasks["synthesis"].status == "blocked" and tasks["synthesis"].error == AWAITING_WORKER
    with pytest.raises(external.ExternalError):
        external.claim(rid, "synthesis", model="gpt", db_url=URL)          # unknown model label
    with pytest.raises(external.ExternalError):
        external.claim(rid, "synthesis", effort="low", db_url=URL)         # effort without a model
    assert external.claim(rid, "synthesis", model="opus", effort="low", db_url=URL)["model"] \
        == "claude-code-session/opus@low"
    syn = {**_envelope(doc_id, "derives 64.5% of its revenue", "no such text anywhere"),
           "verdict_markdown": "TEST verdict narrative."}
    external.submit(rid, "synthesis", syn, db_url=URL)
    _, tasks, evs = run_rows(rid)
    assert tasks["synthesis"].model == "claude-code-session/opus@low"
    assert tasks["synthesis"].envelope["executor"] == {"kind": "llm", "model": "claude-code-session/opus@low",
                                                       "effort": "low"}
    st = [e for e in evs if e.type == "task.started" and e.task_id == tasks["synthesis"].id][-1]
    assert st.payload["model_label"] == "self-reported"
    assert "independent_review" in [c["key"] for c in external.pending(rid, URL)["claimable"]]

    st = external.finish(rid, db_url=URL)
    assert st["status"] == "partial" and st["report_id"]
    assert st["verdict"].startswith("Verdict: ")                         # code-built closing line
    with session_scope(URL) as s:
        md = s.get(Report, st["report_id"]).markdown
    assert md.rstrip().splitlines()[-1] == f"**{st['verdict']}**"        # it is the report's last line
    page = build_visual(rid, URL)
    import html as _html
    d1 = blob(page)
    assert "Finished (partial)" in page and "Finished (partial)" in d1["state"]
    assert page.count('<details class="sec">') == 16 and '<div class="report">' in page
    assert {"drhp_risk_factors", "synthesis", "assemble_report"} <= {t["key"] for t in d1["agents"]["tasks"]}
    assert f'<p class="last">{_html.escape(st["verdict"])}</p>\n</main>' in page and d1["hero"]["line"] == st["verdict"]
    assert page.rstrip().endswith("</script>\n</body></html>")
    run, tasks, evs = run_rows(rid)
    assert tasks["independent_review"].status == "blocked" and tasks["independent_review"].error == NO_WORKER
    assert tasks["assemble_report"].status == "succeeded"
    with session_scope(URL) as s:
        rep = s.get(Report, st["report_id"])
        sec = {x["key"]: x for x in rep.sections}
    assert sec["executive_summary"]["status"] == "complete"
    assert "TEST external worker narrative" in sec["executive_summary"]["markdown"]
    assert "no worker submitted" in sec["review"]["markdown"] and "Not run:" in sec["review"]["markdown"]
    assert sec["forensic"]["status"] == "partial" and "quote_mismatch" in sec["forensic"]["markdown"]
    assert evs[-1].type == "run.completed" and evs[-1].payload["status"] == "partial"
    with pytest.raises(external.ExternalError):
        external.finish(rid, db_url=URL)                                # already finished

    assert external.main(["--db-url", URL, "status", str(rid)]) == 0
    assert "drhp_risk_factors" in capsys.readouterr().out
    assert external.main(["--db-url", URL, "claim", str(rid), "verify"]) == 2   # code tasks cannot be claimed


def test_external_cancel_covers_awaiting_tasks(ipo_id):
    from ipo_intel.agents import external
    rid = external.start("TEST", ipo_id=ipo_id, db_url=URL)
    assert runtime.cancel_run(rid, db_url=URL) == "cancelled"
    run, tasks, _ = run_rows(rid)
    assert run.status == "cancelled"
    assert not any(t.status in ("queued", "running") or (t.error or "").startswith("awaiting") for t in tasks.values())


def test_system_citation_requires_every_number_to_trace_to_the_code_output():
    """LLM workers may cite platform outputs as system://<task>; numbers they did not get from it are caught."""
    from ipo_intel.agents.verify import _numbers, _untraced_number
    out = {"stages": ["A"], "predictions": {"A": {"probabilities": {"gain_gt_0": 0.7427, "loss": 0.2184},
                                                  "quantiles": {"q50": 0.0983}, "track_record": {"n_history": 102}}}}
    vals = _numbers(out, [])
    assert _untraced_number("Computed by the prediction service: P(gain) 74.3%, loss 21.8%, median +9.8%, "
                            "from 102 IPOs listed 20 Dec 2021 to 29 Dec 2023 (stage A, Q1).", vals) is None
    assert _untraced_number("Computed by the prediction service: P(gain) 81% from 102 IPOs.", vals) == "81%"


def test_external_recompute_code_tasks(ipo_with_doc, capsys):
    from ipo_intel.agents import external
    ipo_id, _ = ipo_with_doc
    rid = external.start("TEST", ipo_id=ipo_id, db_url=URL)
    st = external.finish(rid, db_url=URL)                       # no worker submissions: LLM tasks blocked, report v1
    run0, tasks0, _ = run_rows(rid)
    assert run0.status in ("partial", "succeeded", "failed") and st["report_id"]
    before = {k: (t.attempt or 1) for k, t in tasks0.items()}
    with pytest.raises(external.ExternalError):
        external.recompute(rid, ["drhp_risk_factors"], "TEST", db_url=URL)      # LLM task refused
    with pytest.raises(external.ExternalError):
        external.recompute(rid, ["ratios"], "  ", db_url=URL)                   # reason required
    keys = ["ratios", "axis_assessment", "assemble_report"]
    res = external.recompute(rid, keys, "TEST: ratio engine fix", db_url=URL)
    assert [r["key"] for r in res["tasks"]] == keys, res
    # the fixture has no financial lines: ratios is skipped for its dependency exactly as in the original run
    assert [r["status"] for r in res["tasks"]] == ["skipped", "succeeded", "succeeded"], res
    assert res["verdict"].startswith("Verdict: ")
    run, tasks, evs = run_rows(rid)
    assert run.status == run0.status                                           # terminal status untouched
    for k in keys:
        ok = k != "ratios"
        assert tasks[k].attempt == before[k] + 1 and tasks[k].status == ("succeeded" if ok else "skipped")
        if ok:
            assert tasks[k].envelope["output"]["recompute_reason"] == "TEST: ratio engine fix"
        mine = [e for e in evs if e.task_id == tasks[k].id and (e.payload or {}).get("recompute")]
        assert [e.type for e in mine] == ["task.started", "task.completed" if ok else "task.skipped"]
        assert all(e.payload.get("reason") == "TEST: ratio engine fix" or e.payload.get("recompute_reason")
                   == "TEST: ratio engine fix" for e in mine)
    assert tasks["drhp_risk_factors"].attempt == before["drhp_risk_factors"]
    with session_scope(URL) as s:
        vers = sorted(s.execute(select(Report.version).where(Report.run_id == rid)).scalars())
    assert vers == [1, 2]
    assert external.main(["--db-url", URL, "recompute", str(rid), "ratios", "--reason", "cli"]) == 0
    out = capsys.readouterr().out
    assert '"key": "ratios"' in out and out.rstrip().splitlines()[-1].startswith("Verdict: ")
    assert external.main(["--db-url", URL, "recompute", str(rid), "synthesis", "--reason", "x"]) == 2
