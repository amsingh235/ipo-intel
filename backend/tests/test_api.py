"""API tests against a real Postgres test DB (ipo_intel_t_api) with TEST_-prefixed synthetic rows.
Sibling modules (documents, analytics, ml, agents, ingest.manual) are replaced by test-only stand-ins injected
into sys.modules; the production routes never contain stand-in data."""
from __future__ import annotations

import json
import sys
import threading
import time
import types
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from ipo_intel.api import deps
from ipo_intel.api.main import app
from ipo_intel.api.routers import runs as runs_router
from ipo_intel.config import settings
from ipo_intel.contracts import DISCLAIMER, PredictionOut
from ipo_intel.db import models as m
from ipo_intel.db.session import SessionLocal, create_all, engine

TEST_URL = "postgresql+psycopg://ipo:ipo@localhost:5432/ipo_intel_t_api"
UTC = timezone.utc


# ----------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def db_url():
    assert TEST_URL.endswith("ipo_intel_t_api")
    eng = engine(TEST_URL)
    m.Base.metadata.drop_all(eng)
    create_all(TEST_URL)
    _seed(TEST_URL)
    yield TEST_URL
    m.Base.metadata.drop_all(eng)


def _seed(url: str) -> None:
    S = SessionLocal(url)
    with S() as s:
        for sid, name, dc, rel in (("test_src", "TEST source", "third_party", "B"),
                                   ("manual_entry", "Manual entry", "unverified", "D"),
                                   ("test_gmp", "TEST GMP tracker", "unverified", "D")):
            s.add(m.Source(source_id=sid, name=name, publisher="TEST_publisher", url=None, data_class=dc,
                           reliability=rel, license="test", published_at=None))
        s.flush()

        def ipo(name, status, *, issue=None, sector="TEST_Tech", board="mainboard", listing=None, size=500.0, ofs=0.3,
                band=(None, None), flags=None, src="test_src", sym=None):
            c = m.Company(legal_name=name, nse_symbol=sym, sector=sector)
            s.add(c)
            s.flush()
            i = m.IPO(company_id=c.id, board=board, status=status, issue_price=issue, price_band_low=band[0],
                      price_band_high=band[1], listing_date=listing, open_date=(listing - timedelta(days=7)) if listing else None,
                      close_date=(listing - timedelta(days=3)) if listing else None, issue_size_cr=size, ofs_fraction=ofs,
                      lot_size=100, source_id=src, data_class="third_party" if src == "test_src" else "unverified",
                      quality_flags=flags or {}, lead_managers=["TEST_LM"], sector=sector)
            s.add(i)
            s.flush()
            return i

        a = ipo("TEST_Alpha", "listed", issue=100.0, listing=date(2024, 3, 1), size=400, ofs=0.0, sym="TALPHA")
        b = ipo("TEST_Beta", "listed", issue=200.0, listing=date(2024, 6, 3), size=1500, ofs=1.0, sector="TEST_Pharma")
        g = ipo("TEST_Gamma", "listed", issue=100.0, listing=date(2023, 5, 2), size=6000, ofs=0.6,
                flags={"missing_close": True, "note": "x"})
        sme = ipo("TEST_SmeCo", "listed", issue=50.0, listing=date(2023, 8, 1), board="sme", size=30, ofs=0.0)
        d = ipo("TEST_Delta", "upcoming", band=(90.0, 95.0), size=300)
        s.add_all([
            m.ListingOutcome(ipo_id=a.id, exchange="NSE", open=120.0, close=110.0, listing_price=120.0, source_id="test_src", data_class="third_party"),
            m.ListingOutcome(ipo_id=a.id, exchange="BSE", open=999.0, close=999.0, source_id="test_src", data_class="third_party"),
            m.ListingOutcome(ipo_id=b.id, exchange="BSE", open=180.0, close=190.0, source_id="test_src", data_class="third_party"),
            m.ListingOutcome(ipo_id=g.id, exchange="NSE", open=150.0, close=None, source_id="test_src", data_class="third_party"),
            m.ListingOutcome(ipo_id=sme.id, exchange="NSE", open=None, close=None, source_id="test_src", data_class="third_party"),
            m.SubscriptionSnapshot(ipo_id=a.id, as_of=datetime(2024, 2, 27, tzinfo=UTC), issue_day=3, category="total", times_subscribed=50.0, is_final=True, source_id="test_src", data_class="third_party"),
            m.SubscriptionSnapshot(ipo_id=a.id, as_of=datetime(2024, 2, 26, tzinfo=UTC), issue_day=2, category="total", times_subscribed=8.0, is_final=False, source_id="test_src", data_class="third_party"),
            m.SubscriptionSnapshot(ipo_id=a.id, as_of=datetime(2024, 2, 27, tzinfo=UTC), issue_day=3, category="retail", times_subscribed=12.0, is_final=True, source_id="test_src", data_class="third_party"),
            m.SubscriptionSnapshot(ipo_id=b.id, as_of=datetime(2024, 5, 31, tzinfo=UTC), issue_day=3, category="total", times_subscribed=1.5, is_final=True, source_id="test_src", data_class="third_party"),
            m.GMPObservation(ipo_id=d.id, company_name="TEST_Delta", observed_on=date(2026, 12, 10), timing="bidding", gmp_low=9.5, gmp_high=9.5, gmp_mid=9.5, tracker="TEST_tracker", source_id="test_gmp", data_class="unverified"),
            m.GMPObservation(ipo_id=d.id, company_name="TEST_Delta", observed_on=date(2026, 12, 12), timing="listing_eve", gmp_low=19.0, gmp_high=19.0, gmp_mid=19.0, tracker="TEST_tracker", source_id="test_gmp", data_class="unverified"),
            m.AnchorAllocation(ipo_id=a.id, investor="TEST_Fund", investor_type="mutual_fund", amount_cr=10.0, source_id="test_src"),
            m.PeerMapping(ipo_id=a.id, peer_name="TEST_Peer", origin="analyst", metrics={"pe": 20.0}, data_class="derived"),
            m.FinancialLine(ipo_id=a.id, period_label="FY2024", period_index=0, line_item="revenue", value=100.0, unit="INR crore", page=5, data_class="official", verification="quote_matched", source_id="test_src"),
            m.ModelVersion(model_id="TEST_model_A", task="listing_gain", stage="A", role="champion", metrics={"headline_metric": "mae", "value": 0.2, "baseline_value": 0.25, "gate": {"passed": True}}),
            m.Assessment(ipo_id=a.id, axis="valuation", score=0.4, label="fair", rule_version="rv:1", rationale="TEST", evidence=[]),
        ])
        d_doc = m.Document(ipo_id=a.id, doc_type="RHP", title="TEST_doc", sha256="a" * 64, n_pages=2, storage_key="a" * 64 + ".pdf", status="segmented", source_id="test_src")
        s.add(d_doc)
        s.flush()
        s.add_all([m.DocumentPage(document_id=d_doc.id, page_no=1, text="TEST page one"),
                   m.DocumentPage(document_id=d_doc.id, page_no=2, text="TEST page two"),
                   m.DocumentSection(document_id=d_doc.id, key="cover", title="Cover", page_start=1, page_end=1)])
        run = m.ResearchRun(ipo_id=a.id, query="TEST query", mode="full", status="running", plan={"rationale": "r", "tasks": [], "planner": "rules"},
                            cost_usd=0.5, input_tokens=100, output_tokens=50)
        s.add(run)
        s.flush()
        t1 = m.AgentTask(run_id=run.id, key="t1", role="risk_analyst", task_type="x", title="T1", executor="code", status="succeeded", weight=2.0,
                         envelope={"task_key": "t1", "role": "risk_analyst", "objective": "o", "executor": {"kind": "code"},
                                   "findings": [{"claim": "TEST finding"}]})
        t2 = m.AgentTask(run_id=run.id, key="t2", role="news_analyst", task_type="x", title="T2", executor="llm", status="blocked", error="no key", depends_on=["t1"])
        s.add_all([t1, t2])
        s.add(m.Report(run_id=run.id, ipo_id=a.id, title="TEST report", sections=[{"key": "s", "title": "S", "markdown": "# hi", "status": "ready"}], markdown="# hi", html="<h1>hi</h1>"))
        now = datetime.now(UTC)
        s.add_all([m.LLMCall(run_id=run.id, model="test-model", input_tokens=10, output_tokens=5, cost_usd=0.25, created_at=now),
                   m.LLMCall(run_id=run.id, model="test-model", input_tokens=10, output_tokens=5, cost_usd=0.5, created_at=now),
                   m.LLMCall(run_id=run.id, model="test-model", input_tokens=10, output_tokens=5, cost_usd=100.0, created_at=now - timedelta(days=70))])
        s.commit()


def _ids(url: str) -> dict[str, int]:
    with SessionLocal(url)() as s:
        return {n: i for i, n in s.execute(select(m.IPO.id, m.Company.legal_name).join(m.Company))}


@pytest.fixture()
def client(db_url, tmp_path, monkeypatch):
    app.dependency_overrides[deps.get_db_url] = lambda: db_url
    monkeypatch.setattr(deps, "runtime_settings_path", lambda: tmp_path / "runtime_settings.json")
    monkeypatch.setattr(settings(), "documents_dir", tmp_path / "docs")
    monkeypatch.setattr(runs_router, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(deps, "llm_configured", lambda: False)
    c = TestClient(app)
    c.ids = _ids(db_url)   # type: ignore[attr-defined]
    yield c
    app.dependency_overrides.clear()


def _mod(monkeypatch, name: str, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, name, mod)
    return mod


# ----------------------------------------------------------------------------------- system
def test_health_shape(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    d = r.json()
    assert set(d) >= {"status", "db", "llm_configured", "web_research_enabled", "models", "version"}
    assert d["db"] is True and d["status"] == "ok" and d["llm_configured"] is False
    assert set(d["models"]) == {"orchestrator", "analyst", "extractor"}
    assert d["disclaimer"] == DISCLAIMER


def test_settings_roundtrip_and_secret_refusal(client, tmp_path):
    d = client.get("/api/settings").json()
    assert set(d) == {"models", "efforts", "run_budget_usd", "monthly_budget_usd", "month_to_date_cost_usd",
                      "llm_configured", "web_research_enabled"}
    assert d["month_to_date_cost_usd"] == pytest.approx(0.75)   # old-month 100.0 call excluded
    r = client.put("/api/settings", json={"run_budget_usd": 3.5, "web_research_enabled": False})
    assert r.status_code == 200
    assert r.json()["run_budget_usd"] == 3.5 and r.json()["web_research_enabled"] is False
    saved = json.loads((tmp_path / "runtime_settings.json").read_text())
    assert saved == {"run_budget_usd": 3.5, "web_research_enabled": False}
    assert client.get("/api/health").json()["web_research_enabled"] is False
    assert client.get("/api/settings").json()["run_budget_usd"] == 3.5


@pytest.mark.parametrize("body", [{"anthropic_api_key": "sk-ant-x"}, {"ANTHROPIC_API_KEY": "x"}, {"api_token": "t"},
                                  {"run_budget_usd": 1, "client_secret": "s"}, {"password": "p"}])
def test_settings_refuses_secrets(client, tmp_path, body):
    r = client.put("/api/settings", json=body)
    assert r.status_code == 400 and "secrets are never accepted" in r.json()["detail"]
    assert "sk-ant-x" not in r.text
    assert not (tmp_path / "runtime_settings.json").exists()


@pytest.mark.parametrize("body,code", [({"model_orchestrator": "x"}, 422), ({"run_budget_usd": -1}, 422),
                                       ({"run_budget_usd": True}, 422), ({"web_research_enabled": "yes"}, 422),
                                       ({}, 400), ([1], 400)])
def test_settings_rejects_unknown_or_invalid(client, tmp_path, body, code):
    assert client.put("/api/settings", json=body).status_code == code
    assert not (tmp_path / "runtime_settings.json").exists()


def test_sources(client):
    rows = client.get("/api/sources").json()
    by = {r["source_id"]: r for r in rows}
    assert set(rows[0]) == {"source_id", "name", "publisher", "url", "data_class", "reliability", "license",
                            "retrieved_at", "published_at", "notes", "record_count"}
    assert by["test_src"]["record_count"] > 5 and by["test_gmp"]["record_count"] == 2


# ----------------------------------------------------------------------------------- dashboard / history
def test_dashboard_shape_and_values(client):
    d = client.get("/api/dashboard").json()
    assert set(d) >= {"counts", "base_rates", "model_summary", "pipeline", "recent_runs", "recent_reports", "by_year",
                      "by_sector", "data_warnings"}
    assert set(d["counts"]) == {"historical_ipos", "with_listing_outcome", "upcoming", "documents", "research_runs", "reports"}
    assert d["counts"]["historical_ipos"] == 4 and d["counts"]["with_listing_outcome"] == 3 and d["counts"]["upcoming"] == 1
    br = d["base_rates"]
    # gains: Alpha +0.2 (NSE row wins over bogus BSE), Beta -0.1 (BSE fallback), Gamma +0.5
    assert br["n"] == 3 and br["share_open_above_issue"] == pytest.approx(2 / 3)
    assert br["median_listing_gain"] == pytest.approx(0.2) and br["mean_listing_gain"] == pytest.approx((0.2 - 0.1 + 0.5) / 3)
    assert br["share_close_below_issue"] == pytest.approx(0.5)   # closes known for Alpha (+10%) and Beta (-5%) only
    assert set(br) == {"n", "share_open_above_issue", "median_listing_gain", "mean_listing_gain", "share_close_below_issue", "period"}
    assert [p["company_name"] for p in d["pipeline"]] == ["TEST_Delta"]
    assert d["pipeline"][0]["gmp_implied_gain"] == pytest.approx(19.0 / 95.0)   # latest quote / band high
    assert {y["year"] for y in d["by_year"]} == {2023, 2024}
    assert set(d["model_summary"][0]) == {"model_id", "stage", "role", "headline_metric", "value", "baseline_value", "gate_passed"}
    assert d["model_summary"][0]["gate_passed"] is True
    assert len(d["recent_runs"]) == 1 and d["recent_runs"][0]["tasks_total"] == 2
    w = " | ".join(d["data_warnings"])
    assert "No listing outcomes after 2024-06-03" in w and "Data-quality flags across loaded IPOs: missing_close (1)" in w
    assert "LLM is not configured" in w


def test_history_stats(client):
    by_year = client.get("/api/history/stats?group_by=year").json()
    assert [r["group"] for r in by_year] == [2023, 2024]
    assert set(by_year[0]) == {"group", "n", "share_open_above_issue", "median_gain", "mean_gain", "share_close_below_issue"}
    y24 = by_year[1]
    assert y24["n"] == 2 and y24["mean_gain"] == pytest.approx(0.05) and y24["share_open_above_issue"] == 0.5
    sizes = client.get("/api/history/stats?group_by=size_bucket").json()
    assert [r["group"] for r in sizes] == ["<500cr", "1000-5000cr", ">=5000cr"]
    subs = {r["group"]: r["n"] for r in client.get("/api/history/stats?group_by=subscription_bucket").json()}
    assert subs == {"<2x": 1, "50-100x": 1, "unknown": 1}
    assert client.get("/api/history/stats?group_by=ofs_bucket").status_code == 200
    assert client.get("/api/history/stats?group_by=sector").json()[0]["n"] >= 1
    assert client.get("/api/history/stats?group_by=bogus").status_code == 422


# ----------------------------------------------------------------------------------- ipos
def test_ipo_list_shape_filters_pagination(client):
    d = client.get("/api/ipos").json()
    assert d["total"] == 5 and len(d["items"]) == 5
    item = next(i for i in d["items"] if i["company_name"] == "TEST_Alpha")
    assert set(item) == {"id", "company_name", "nse_symbol", "board", "status", "sector", "industry", "open_date", "close_date",
                         "listing_date", "issue_price", "price_band_low", "price_band_high", "issue_size_cr", "ofs_fraction",
                         "subscription_total", "listing_gain", "day1_return", "gmp_implied_gain", "quality_flags",
                         "data_class", "source_id"}
    assert item["listing_gain"] == pytest.approx(0.2) and item["day1_return"] == pytest.approx(0.1)
    assert item["subscription_total"] == 50.0           # final snapshot beats the earlier partial one
    gamma = next(i for i in d["items"] if i["company_name"] == "TEST_Gamma")
    assert gamma["day1_return"] is None and gamma["quality_flags"] == ["missing_close", "note: x"]
    sme = next(i for i in d["items"] if i["company_name"] == "TEST_SmeCo")
    assert sme["listing_gain"] is None                    # null, never 0
    assert [i["company_name"] for i in client.get("/api/ipos?status=upcoming").json()["items"]] == ["TEST_Delta"]
    assert client.get("/api/ipos?board=sme").json()["total"] == 1
    assert client.get("/api/ipos?q=alph").json()["total"] == 1 and client.get("/api/ipos?q=TALPHA").json()["total"] == 1
    assert client.get("/api/ipos?year=2023").json()["total"] == 2
    assert client.get("/api/ipos?sector=test_pharma").json()["total"] == 1
    s = client.get("/api/ipos?sort=listing_gain&order=desc&status=listed").json()["items"]
    assert [i["company_name"] for i in s][:3] == ["TEST_Gamma", "TEST_Alpha", "TEST_Beta"] and s[-1]["listing_gain"] is None
    s = client.get("/api/ipos?sort=issue_size&order=asc").json()["items"]
    assert s[0]["company_name"] == "TEST_SmeCo"
    p1 = client.get("/api/ipos?page=1&page_size=2&sort=issue_size").json()
    p3 = client.get("/api/ipos?page=3&page_size=2&sort=issue_size").json()
    assert p1["total"] == 5 and len(p1["items"]) == 2 and len(p3["items"]) == 1
    assert client.get("/api/ipos?page=0").status_code == 422 and client.get("/api/ipos?sort=bogus").status_code == 422


def test_ipo_detail(client):
    d = client.get(f"/api/ipos/{client.ids['TEST_Alpha']}").json()
    assert set(d) >= {"company", "lot_size", "face_value", "fresh_issue_cr", "ofs_cr", "lead_managers", "registrar",
                      "prospectus_url", "subscription", "listing", "gmp_observations", "anchors", "documents", "peers",
                      "assessments", "latest_run", "reports", "sources", "listing_gain"}
    assert set(d["company"]) == {"id", "legal_name", "cin", "isin", "website", "description"}
    assert len(d["subscription"]) == 3 and {x["exchange"] for x in d["listing"]} == {"NSE", "BSE"}
    assert d["documents"][0]["doc_type"] == "RHP" and d["peers"][0]["peer_name"] == "TEST_Peer"
    assert d["assessments"][0]["axis"] == "valuation" and d["latest_run"]["status"] == "running"
    assert d["reports"][0]["title"] == "TEST report" and {s["source_id"] for s in d["sources"]} == {"test_src"}
    g = client.get(f"/api/ipos/{client.ids['TEST_Delta']}").json()
    assert [o["implied_gain"] for o in g["gmp_observations"]] == [pytest.approx(0.1), pytest.approx(0.2)]
    assert all(o["data_class"] == "unverified" and "Unofficial" in o["label"] for o in g["gmp_observations"])


def test_404s(client):
    for path in ("/api/ipos/999999", "/api/ipos/999999/predictions", "/api/ipos/999999/valuation", "/api/ipos/999999/risk",
                 "/api/ipos/999999/financials", "/api/ipos/999999/analogs", "/api/documents/999999",
                 "/api/documents/999999/pages/1", "/api/documents/999999/file", "/api/runs/999999",
                 "/api/runs/999999/events.json", "/api/runs/999999/events", "/api/reports/999999"):
        assert client.get(path).status_code == 404, path
    did = _doc_id(client)
    assert client.get(f"/api/documents/{did}/pages/99").status_code == 404
    assert client.post("/api/runs/999999/cancel").status_code == 404
    assert client.patch("/api/ipos/999999", json={"lot_size": 1}).status_code == 404
    assert client.post("/api/ipos/999999/gmp", json={"observed_on": "2026-01-01", "gmp_low": 1, "tracker": "t"}).status_code == 404


# ----------------------------------------------------------------------------------- manual entry (stand-in ingest.manual)
@pytest.fixture()
def manual(monkeypatch, db_url):
    def create_upcoming(session, payload):
        if "company_name" not in payload:
            raise ValueError("company_name required")
        c = m.Company(legal_name=payload["company_name"])
        session.add(c)
        session.flush()
        i = m.IPO(company_id=c.id, status="upcoming", source_id="manual_entry", data_class="unverified",
                  price_band_low=payload.get("price_band_low"), price_band_high=payload.get("price_band_high"))
        session.add(i)
        session.flush()
        return i

    def add_subscription(session, ipo_id, payload):
        r = m.SubscriptionSnapshot(ipo_id=ipo_id, source_id="manual_entry", data_class="unverified", **payload)
        session.add(r)
        session.flush()
        return r

    def add_gmp(session, ipo_id, payload):
        if not payload.get("tracker"):
            raise ValueError("tracker required")
        r = m.GMPObservation(ipo_id=ipo_id, company_name="TEST", observed_on=payload["observed_on"], timing=payload["timing"],
                             gmp_low=payload["gmp_low"], gmp_high=payload["gmp_high"], gmp_mid=payload["gmp_low"],
                             tracker=payload["tracker"], source_id="manual_entry", data_class="unverified")
        session.add(r)
        session.flush()
        return r

    return _mod(monkeypatch, "ipo_intel.ingest.manual", create_upcoming=create_upcoming, add_subscription=add_subscription, add_gmp=add_gmp)


def test_manual_create_patch_subscription_gmp(client, manual):
    r = client.post("/api/ipos", json={"company_name": "TEST_Manual", "price_band_low": 10, "price_band_high": 12})
    assert r.status_code == 201
    d = r.json()
    assert d["company_name"] == "TEST_Manual" and d["data_class"] == "unverified" and d["source_id"] == "manual_entry"
    iid = d["id"]
    r = client.patch(f"/api/ipos/{iid}", json={"lot_size": 1200, "open_date": "2026-12-20", "status": "open"})
    assert r.status_code == 200 and r.json()["lot_size"] == 1200 and r.json()["status"] == "open"
    assert client.patch(f"/api/ipos/{iid}", json={"company_id": 3}).status_code == 422     # unknown field
    assert client.patch(f"/api/ipos/{iid}", json={"status": "bogus"}).status_code == 422
    assert client.patch(f"/api/ipos/{client.ids['TEST_Alpha']}", json={"lot_size": 5}).status_code == 409  # loaded data immutable
    sub = {"as_of": "2026-12-21T10:00:00Z", "issue_day": 1, "category": "retail", "times_subscribed": 2.5, "is_final": False}
    r = client.post(f"/api/ipos/{iid}/subscription", json=sub)
    assert r.status_code == 201 and r.json()["subscription"][0]["times_subscribed"] == 2.5
    assert client.post(f"/api/ipos/{iid}/subscription", json={**sub, "category": "bogus"}).status_code == 422
    assert client.post(f"/api/ipos/{iid}/subscription", json={**sub, "times_subscribed": -1}).status_code == 422
    g = {"observed_on": "2026-12-22", "gmp_low": 5, "tracker": "TEST_tracker", "timing": "bidding"}
    r = client.post(f"/api/ipos/{iid}/gmp", json=g)
    assert r.status_code == 201 and r.json()["gmp_observations"][0]["data_class"] == "unverified"
    assert client.post(f"/api/ipos/{iid}/gmp", json={**g, "tracker": ""}).status_code == 422
    assert client.post(f"/api/ipos/{iid}/gmp", json={k: v for k, v in g.items() if k != "tracker"}).status_code == 422
    assert client.post("/api/ipos", json={"nope": 1}).status_code == 422                     # ValueError from ingest -> 422


def test_manual_503_when_module_missing(client, monkeypatch):
    monkeypatch.setitem(sys.modules, "ipo_intel.ingest.manual", None)   # import raises
    r = client.post("/api/ipos", json={"company_name": "TEST_X"})
    assert r.status_code == 503 and r.json()["detail"].startswith("ipo_intel.ingest.manual not available")
    r = client.post(f"/api/ipos/{client.ids['TEST_Delta']}/gmp", json={"observed_on": "2026-01-01", "gmp_low": 1, "tracker": "t"})
    assert r.status_code == 503


# ----------------------------------------------------------------------------------- documents
def _doc_id(client) -> int:
    return client.get(f"/api/ipos/{client.ids['TEST_Alpha']}").json()["documents"][0]["id"]


def test_documents_routes(client, tmp_path):
    did = _doc_id(client)
    d = client.get(f"/api/documents/{did}").json()
    assert set(d) >= {"id", "ipo_id", "doc_type", "title", "url", "n_pages", "sha256", "retrieved_at", "sections"}
    assert d["sections"] == [{"key": "cover", "title": "Cover", "page_start": 1, "page_end": 1}]
    assert client.get(f"/api/documents/{did}/pages/2").json() == {"page_no": 2, "text": "TEST page two"}
    assert client.get(f"/api/documents/{did}/file").status_code == 404        # not stored yet
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / ("a" * 64 + ".pdf")).write_bytes(b"%PDF-1.4 TEST")
    r = client.get(f"/api/documents/{did}/file")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")


def test_document_upload_with_standin_and_503(client, monkeypatch):
    seen = {}

    def ingest_pdf(session, *, ipo_id, path, doc_type, url=None, source_id=None, title=None):
        seen.update(ipo_id=ipo_id, doc_type=doc_type, size=Path(path).stat().st_size, title=title)
        d = m.Document(ipo_id=ipo_id, doc_type=doc_type, sha256="b" * 64, n_pages=1, status="parsed", title=title)
        session.add(d)
        session.flush()
        session.add(m.DocumentSection(document_id=d.id, key="cover", title="Cover", page_start=1, page_end=1))
        return d

    _mod(monkeypatch, "ipo_intel.documents.service", ingest_pdf=ingest_pdf)
    iid = client.ids["TEST_Delta"]
    files = {"file": ("TEST_rhp.pdf", b"%PDF-1.7 fake", "application/pdf")}
    r = client.post(f"/api/ipos/{iid}/documents", files=files, data={"doc_type": "RHP"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["n_pages"] == 1 and d["sections"][0]["key"] == "cover" and seen["doc_type"] == "RHP" and seen["ipo_id"] == iid
    assert client.post(f"/api/ipos/{iid}/documents", files={"file": ("x.pdf", b"not a pdf", "application/pdf")}, data={"doc_type": "RHP"}).status_code == 400
    assert client.post(f"/api/ipos/{iid}/documents", files=files, data={"doc_type": "nonsense"}).status_code == 422
    monkeypatch.setitem(sys.modules, "ipo_intel.documents.service", None)
    r = client.post(f"/api/ipos/{iid}/documents", files=files, data={"doc_type": "RHP"})
    assert r.status_code == 503 and "ipo_intel.documents.service not available" in r.json()["detail"]


# ----------------------------------------------------------------------------------- predictions / models / analytics
def _pred(stage="A"):
    return PredictionOut(ipo_id=1, stage=stage, cutoff=None, model_id="TEST_model", method="test", evidence_status="insufficient",
                         insufficient_reasons=["test"], point_forecast_shown=False,
                         analogs=[{"ipo_id": 2, "company_name": "TEST_Analog", "year": 2023, "listing_gain": 0.1}])


def test_predictions_models_analogs(client, monkeypatch):
    class PS:
        def predict(self, session, ipo_id):
            return {"A": _pred("A"), "B": None, "L": None}

        def performance(self):
            return {"models": [], "backtests": {}, "gmp_study": {}, "data_quality": {}}

    _mod(monkeypatch, "ipo_intel.ml.service", PredictionService=PS)
    iid = client.ids["TEST_Delta"]
    d = client.get(f"/api/ipos/{iid}/predictions").json()
    assert set(d) == {"A", "B", "L"} and d["B"] is None and d["A"]["stage"] == "A" and d["A"]["point_forecast_shown"] is False
    assert set(d["A"]) == set(PredictionOut.model_fields)
    assert client.get(f"/api/ipos/{iid}/analogs").json()[0]["company_name"] == "TEST_Analog"
    assert client.get("/api/models/performance").json() == {"models": [], "backtests": {}, "gmp_study": {}, "data_quality": {}}


def test_ml_503(client, monkeypatch):
    monkeypatch.setitem(sys.modules, "ipo_intel.ml.service", None)
    iid = client.ids["TEST_Delta"]
    for p in (f"/api/ipos/{iid}/predictions", f"/api/ipos/{iid}/analogs", "/api/models/performance"):
        r = client.get(p)
        assert r.status_code == 503 and r.json()["detail"].startswith("ipo_intel.ml.service not available"), p
    _mod(monkeypatch, "ipo_intel.ml.service")   # module present, class missing
    r = client.get("/api/models/performance")
    assert r.status_code == 503 and "PredictionService" in r.json()["detail"]


@dataclass
class _Ratio:
    value: float | None
    formula: str
    inputs: dict = field(default_factory=dict)
    period: str | None = None
    missing: list = field(default_factory=list)


def _analytics(monkeypatch, *, with_flags=True):
    seen = {}

    def valuation_at_band(ipo, lines, *, shares_post_issue):
        seen["lines"] = len(lines)
        seen["shares"] = shares_post_issue
        return {"pe_high": None, "mcap_high_cr": None, "missing": ["eps"]}

    _mod(monkeypatch, "ipo_intel.analytics.valuation", valuation_at_band=valuation_at_band,
         peer_comparison=lambda target, peers: {"n_peers": len(peers), "premium_vs_median": None})
    _mod(monkeypatch, "ipo_intel.analytics.ratios", compute_ratios=lambda lines: {"roce": _Ratio(None, "ebit/ce", {}, "FY2024", ["ebit"])})
    if with_flags:
        class IssueContext:
            def __init__(self, ipo=None, lines=None):
                self.ipo, self.lines = ipo, lines
        _mod(monkeypatch, "ipo_intel.analytics.red_flags", IssueContext=IssueContext,
             evaluate=lambda ctx: [{"rule_id": "rf:v1:ofs", "severity": "watch", "title": "TEST", "detail": f"{len(ctx.lines)} lines",
                                    "evidence": [], "data_class": "derived"}])
    else:
        monkeypatch.setitem(sys.modules, "ipo_intel.analytics.red_flags", None)
    return seen


def test_valuation_risk_financials(client, monkeypatch):
    seen = _analytics(monkeypatch)
    aid = client.ids["TEST_Alpha"]
    v = client.get(f"/api/ipos/{aid}/valuation").json()
    assert set(v) == {"metrics", "peers", "comparison", "assessment", "missing"}
    assert v["assessment"]["axis"] == "valuation" and v["comparison"]["n_peers"] == 1
    assert any("post-issue share count" in x for x in v["missing"]) and seen["lines"] == 1 and seen["shares"] is None
    r = client.get(f"/api/ipos/{aid}/risk").json()
    assert set(r) >= {"flags", "findings", "run_id"} and r["flags"][0]["rule_id"] == "rf:v1:ofs"
    assert r["findings"][0]["claim"] == "TEST finding" and r["run_id"] is not None
    f = client.get(f"/api/ipos/{aid}/financials").json()
    assert set(f) >= {"lines", "ratios", "anomalies"} and f["lines"][0]["line_item"] == "revenue" and f["lines"][0]["value"] == 100.0
    assert f["ratios"]["roce"] == {"value": None, "formula_ref": "ebit/ce", "period": "FY2024", "inputs": {}, "missing": ["ebit"]}
    assert f["anomalies"][0]["severity"] == "watch" and f["anomalies_unavailable_reason"] is None
    # no data for Delta: empty, honest
    f = client.get(f"/api/ipos/{client.ids['TEST_Delta']}/financials").json()
    assert f["lines"] == [] and f["ratios"] == {}
    assert any("no financial lines" in x for x in client.get(f"/api/ipos/{client.ids['TEST_Delta']}/valuation").json()["missing"])


def test_analytics_503_and_degraded_financials(client, monkeypatch):
    aid = client.ids["TEST_Alpha"]
    for name in ("valuation", "ratios", "red_flags"):
        monkeypatch.setitem(sys.modules, f"ipo_intel.analytics.{name}", None)
    monkeypatch.setitem(sys.modules, "ipo_intel.analytics", None)
    for p in ("valuation", "risk", "financials"):
        r = client.get(f"/api/ipos/{aid}/{p}")
        assert r.status_code == 503 and "analytics not available" in r.json()["detail"], p
    _analytics(monkeypatch, with_flags=False)          # ratios present, red-flag engine absent
    f = client.get(f"/api/ipos/{aid}/financials")
    assert f.status_code == 200 and f.json()["anomalies"] == [] and "not available" in f.json()["anomalies_unavailable_reason"]


# ----------------------------------------------------------------------------------- runs
@pytest.fixture()
def agents(monkeypatch):
    calls: dict = {"configured": True}

    def start_run(query, *, ipo_id=None, mode="full", budget_usd=None, db_url=None):
        calls["start_run"] = dict(query=query, ipo_id=ipo_id, mode=mode, budget_usd=budget_usd, db_url=db_url)
        return 4242

    rt = _mod(monkeypatch, "ipo_intel.agents.runtime", llm_configured=lambda: calls["configured"], start_run=start_run,
              start_discovery=lambda *, db_url=None: 777, cancel_run=lambda run_id, *, db_url=None: "cancelling",
              recover_stalled=lambda db_url=None: calls.setdefault("recovered", db_url) and 0)

    def events_after(session, run_id, after_id, limit=500):
        from ipo_intel.contracts import RunEvent
        rows = session.execute(select(m.AgentEvent).where(m.AgentEvent.run_id == run_id, m.AgentEvent.id > after_id)
                               .order_by(m.AgentEvent.id).limit(limit)).scalars().all()
        return [RunEvent(id=e.id, run_id=e.run_id, ts=e.ts, type=e.type, payload=e.payload or {}) for e in rows]

    _mod(monkeypatch, "ipo_intel.agents.events", events_after=events_after)
    monkeypatch.setattr(deps, "llm_configured", lambda: calls["configured"])
    calls["rt"] = rt
    return calls


def test_runs_start_list_detail_cancel(client, agents, db_url):
    r = client.post("/api/runs", json={"query": "TEST q", "ipo_id": client.ids["TEST_Alpha"], "mode": "code_only", "budget_usd": 2})
    assert r.status_code == 201 and r.json() == {"run_id": 4242}
    assert agents["start_run"] == dict(query="TEST q", ipo_id=client.ids["TEST_Alpha"], mode="code_only", budget_usd=2, db_url=db_url)
    assert client.post("/api/runs", json={"query": "q", "ipo_id": 999999}).status_code == 404
    assert client.post("/api/runs", json={"query": ""}).status_code == 422
    assert client.post("/api/runs", json={"query": "q", "mode": "weird"}).status_code == 422
    runs = client.get("/api/runs").json()
    assert set(runs[0]) == {"id", "query", "ipo_id", "company_name", "mode", "status", "created_at", "started_at", "finished_at",
                            "cost_usd", "input_tokens", "output_tokens", "tasks_total", "tasks_done", "tasks_failed", "report_id"}
    rid = runs[0]["id"]
    assert runs[0]["company_name"] == "TEST_Alpha" and runs[0]["tasks_done"] == 1 and runs[0]["tasks_failed"] == 1 and runs[0]["report_id"]
    d = client.get(f"/api/runs/{rid}").json()
    assert set(d) >= {"plan", "planner", "tasks", "usage_by_model", "budget_usd", "error"} and d["planner"] == "rules"
    t = {x["key"]: x for x in d["tasks"]}
    assert set(t["t1"]) == {"id", "key", "role", "task_type", "title", "objective", "depends_on", "executor", "model", "status", "progress",
                            "weight", "attempt", "started_at", "finished_at", "heartbeat_at", "error", "envelope"}
    assert t["t1"]["envelope"]["findings"][0]["claim"] == "TEST finding" and t["t2"]["status"] == "blocked" and t["t2"]["error"] == "no key"
    assert t["t2"]["depends_on"] == ["t1"] and d["usage_by_model"]["test-model"]["calls"] == 3
    assert client.post(f"/api/runs/{rid}/cancel").json() == {"status": "cancelling"}


def test_discovery_409_without_llm_and_503(client, agents, monkeypatch):
    assert client.post("/api/discover/upcoming").json() == {"run_id": 777}
    agents["configured"] = False
    r = client.post("/api/discover/upcoming")
    assert r.status_code == 409 and "LLM not configured" in r.json()["detail"]
    monkeypatch.setitem(sys.modules, "ipo_intel.agents.runtime", None)
    assert client.post("/api/runs", json={"query": "q"}).status_code == 503
    assert client.post("/api/discover/upcoming").status_code == 503


def test_startup_calls_recover_stalled(agents, db_url):
    app.dependency_overrides[deps.get_db_url] = lambda: db_url
    with TestClient(app):
        pass
    app.dependency_overrides.clear()
    # lifespan resolves the URL itself (not via overrides); it must have been called with a URL string
    assert isinstance(agents.get("recovered"), str)


def _mk_run(db_url, n_events=0, types_=()):
    with SessionLocal(db_url)() as s:
        run = m.ResearchRun(query="TEST sse", status="running")
        s.add(run)
        s.flush()
        ids = []
        for i in range(n_events):
            e = m.AgentEvent(run_id=run.id, type=types_[i] if types_ else "task.progress", payload={"i": i})
            s.add(e)
            s.flush()
            ids.append(e.id)
        s.commit()
        return run.id, ids


def _parse_sse(text: str) -> list[dict]:
    out, cur = [], {}
    for line in text.replace("\r\n", "\n").split("\n"):
        if line == "":
            if cur:
                out.append(cur)
                cur = {}
        elif line.startswith(":"):
            cur.setdefault("comments", []).append(line)
        else:
            k, _, v = line.partition(": ")
            cur[k] = v
    if cur:
        out.append(cur)
    return [c for c in out if "id" in c]


def test_sse_stream_resume_and_close(client, agents, db_url):
    rid, ids = _mk_run(db_url, 4, ["run.created", "task.started", "task.progress", "run.completed"])
    r = client.get(f"/api/runs/{rid}/events")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    ev = _parse_sse(r.text)
    assert [e["id"] for e in ev] == [str(i) for i in ids]
    assert [e["event"] for e in ev] == ["run.created", "task.started", "task.progress", "run.completed"]
    body = json.loads(ev[2]["data"])
    assert body["id"] == ids[2] and body["run_id"] == rid and body["type"] == "task.progress" and body["payload"] == {"i": 2}
    # Last-Event-ID header resumption
    ev = _parse_sse(client.get(f"/api/runs/{rid}/events", headers={"Last-Event-ID": str(ids[1])}).text)
    assert [e["id"] for e in ev] == [str(ids[2]), str(ids[3])]
    # ?after= resumption
    ev = _parse_sse(client.get(f"/api/runs/{rid}/events?after={ids[2]}").text)
    assert [e["event"] for e in ev] == ["run.completed"]
    # header wins over query; bad id -> 400
    ev = _parse_sse(client.get(f"/api/runs/{rid}/events?after=0", headers={"Last-Event-ID": str(ids[2])}).text)
    assert [e["id"] for e in ev] == [str(ids[3])]
    assert client.get(f"/api/runs/{rid}/events", headers={"Last-Event-ID": "abc"}).status_code == 400
    # polling fallback
    pj = client.get(f"/api/runs/{rid}/events.json?after={ids[0]}").json()
    assert [e["id"] for e in pj] == ids[1:] and set(pj[0]) == {"id", "run_id", "task_key", "ts", "type", "payload"}


def test_sse_streams_events_inserted_while_open_and_stops_after_failed(client, agents, db_url):
    rid, ids = _mk_run(db_url, 1, ["run.created"])

    def later():
        time.sleep(0.4)
        with SessionLocal(db_url)() as s:
            s.add(m.AgentEvent(run_id=rid, type="task.started", payload={}))
            s.commit()
            time.sleep(0.2)
            s.add_all([m.AgentEvent(run_id=rid, type="run.failed", payload={"error": "x"}),
                       m.AgentEvent(run_id=rid, type="warning", payload={})])   # after terminal: must not be sent
            s.commit()

    t = threading.Thread(target=later)
    t.start()
    ev = _parse_sse(client.get(f"/api/runs/{rid}/events").text)
    t.join()
    assert [e["event"] for e in ev] == ["run.created", "task.started", "run.failed"]


def test_sse_closes_when_run_already_terminal_and_drained(client, agents, db_url):
    rid, ids = _mk_run(db_url, 2)
    with SessionLocal(db_url)() as s:
        s.get(m.ResearchRun, rid).status = "cancelled"
        s.commit()
    assert len(_parse_sse(client.get(f"/api/runs/{rid}/events").text)) == 2
    assert client.get(f"/api/runs/{rid}/events?after={ids[-1]}").text.strip() == ""    # nothing left -> closes, no hang


def test_sse_503_when_events_module_missing(client, monkeypatch, db_url):
    rid, _ = _mk_run(db_url, 0)
    monkeypatch.setitem(sys.modules, "ipo_intel.agents.events", None)
    for p in ("events", "events.json"):
        r = client.get(f"/api/runs/{rid}/{p}")
        assert r.status_code == 503 and "ipo_intel.agents.events not available" in r.json()["detail"]


# ----------------------------------------------------------------------------------- reports
def test_reports(client):
    lst = client.get("/api/reports").json()
    assert set(lst[0]) == {"id", "run_id", "ipo_id", "company_name", "title", "created_at", "version"}
    assert lst[0]["company_name"] == "TEST_Alpha"
    assert client.get(f"/api/reports?ipo_id={client.ids['TEST_Delta']}").json() == []
    d = client.get(f"/api/reports/{lst[0]['id']}").json()
    assert d["sections"] == [{"key": "s", "title": "S", "markdown": "# hi", "status": "ready"}]
    assert d["markdown"] == "# hi" and d["html"] == "<h1>hi</h1>" and d["disclaimer"] == DISCLAIMER


def test_cors_headers(client):
    r = client.options("/api/health", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"
