"""Discovery run: web research (Sonnet + server-side web_search/web_fetch) for currently open and upcoming
NSE/BSE mainboard IPOs, then a code task that upserts what was found.

Honesty rules:
- Only candidates with at least one source URL actually returned by web_search/web_fetch are kept.
- Fields the model did not read stay null; dates/numbers that do not parse or are implausible become null with
  a note. Existing non-null IPO fields are never overwritten (differences are recorded in quality_flags).
- One Source row per URL. data_class 'third_party' when the page is an exchange, SEBI, registrar or company
  page (by domain, decided in code), 'unverified' otherwise. IPO.data_class follows the best source.
- Status is derived from dates (ingest.manual.derive_status); without dates the source's reported status is
  used and flagged; with neither, the candidate is rejected rather than guessed.
- Without an LLM (or with web research disabled) the run is created and immediately marked 'blocked'.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import date
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select

from ..config import settings
from ..contracts import Evidence, EventType, PlanTask, ResearchPlan
from ..db import session_scope
from ..db.models import IPO, Company, ResearchRun, Source
from .catalogue import CATALOGUE
from .client import llm_configured
from .errors import NOT_CONFIGURED, TaskSkipped, require
from .events import emit
from .planner import PlanOutcome
from .util import utcnow

log = logging.getLogger(__name__)

DISCOVERY_QUERY = "Discover currently open and upcoming NSE/BSE mainboard IPOs (web research)"
EXCHANGE_DOMAINS = ("nseindia.com", "bseindia.com")
SEBI_DOMAINS = ("sebi.gov.in",)
REGISTRAR_DOMAINS = ("kfintech.com", "linkintime.co.in", "mpms.mufg.com", "bigshareonline.com", "skylinerta.com",
                     "cameoindia.com", "purvashare.com", "maashitla.com", "integratedregistry.in")
REPORTED_STATUSES = {"upcoming", "open", "closed", "rhp_filed", "drhp_filed"}
_NAME_STOP = {"limited", "ltd", "india", "private", "pvt", "the", "and", "company", "industries", "services",
              "technologies", "solutions", "enterprises"}


def _domain(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _matches(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify_source(url: str, company: str) -> tuple[str, str, str]:
    """(publisher_type, data_class, reliability) decided from the URL's domain, never from the model."""
    host = _domain(url)
    if _matches(host, EXCHANGE_DOMAINS):
        return "exchange", "third_party", "A"
    if _matches(host, SEBI_DOMAINS):
        return "sebi", "third_party", "A"
    if _matches(host, REGISTRAR_DOMAINS):
        return "registrar", "third_party", "B"
    label = host.split(".")[-2] if host.count(".") >= 1 else host
    toks = [t for t in re.findall(r"[a-z]+", company.lower()) if len(t) >= 4 and t not in _NAME_STOP]
    if toks and any(t in label for t in toks):
        return "company", "third_party", "B"
    return "other", "unverified", "C"


def _norm_name(name: str) -> str:
    toks = re.findall(r"[a-z0-9]+", (name or "").lower())
    return " ".join(t for t in toks if t not in ("limited", "ltd", "pvt", "private"))


def _date(v: Any, notes: list[str], field: str) -> date | None:
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        notes.append(f"{field} {v!r} is not an ISO date; left null")
        return None


def _pos(v: Any, notes: list[str], field: str, *, integer: bool = False) -> float | int | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        notes.append(f"{field} {v!r} is not a number; left null")
        return None
    if not x > 0:
        notes.append(f"{field} {v!r} is not positive; left null")
        return None
    return int(x) if integer else x


def _clean(c: dict) -> tuple[dict, list[str]]:
    notes: list[str] = []
    out = {"open_date": _date(c.get("open_date"), notes, "open_date"),
           "close_date": _date(c.get("close_date"), notes, "close_date"),
           "listing_date": _date(c.get("listing_date"), notes, "listing_date"),
           "price_band_low": _pos(c.get("price_band_low"), notes, "price_band_low"),
           "price_band_high": _pos(c.get("price_band_high"), notes, "price_band_high"),
           "lot_size": _pos(c.get("lot_size"), notes, "lot_size", integer=True),
           "issue_size_cr": _pos(c.get("issue_size_cr"), notes, "issue_size_cr"),
           "fresh_issue_cr": _pos(c.get("fresh_issue_cr"), notes, "fresh_issue_cr"),
           "ofs_cr": _pos(c.get("ofs_cr"), notes, "ofs_cr"),
           "lead_managers": [str(x).strip() for x in c.get("lead_managers") or [] if str(x).strip()],
           "registrar": (str(c["registrar"]).strip() or None) if c.get("registrar") else None,
           "exchanges": (str(c["exchanges"]).strip()[:40] or None) if c.get("exchanges") else None}
    lo, hi = out["price_band_low"], out["price_band_high"]
    if lo is not None and hi is not None and lo > hi:
        notes.append(f"price band low {lo} > high {hi}; both left null")
        out["price_band_low"] = out["price_band_high"] = None
    if out["open_date"] and out["close_date"] and out["close_date"] < out["open_date"]:
        notes.append("close date before open date; dates left null")
        out["open_date"] = out["close_date"] = None
    return out, notes


def _status(fields: dict, reported: Any) -> tuple[str | None, str]:
    derive = require("ipo_intel.ingest.manual", "derive_status")
    try:
        return derive(today=date.today(), open_date=fields["open_date"], close_date=fields["close_date"],
                      listing_date=fields["listing_date"]), "derived from dates"
    except ValueError:
        pass
    r = str(reported or "").strip().lower()
    if r in REPORTED_STATUSES:
        return r, "reported by source (no usable dates)"
    return None, "no dates and no recognisable status"


def _find_existing(s, name: str, fields: dict) -> IPO | None:
    norm = _norm_name(name)
    rows = s.execute(select(IPO).join(Company).where(func.lower(Company.legal_name).like(f"%{norm.split(' ')[0]}%"))
                     ).scalars().all() if norm else []
    for ipo in rows:
        if _norm_name(ipo.company.legal_name) != norm:
            continue
        if ipo.status in ("listed", "withdrawn", "lapsed") and ipo.listing_date and fields["open_date"] \
                and ipo.listing_date < fields["open_date"]:
            continue   # an earlier issue of the same company
        return ipo
    return None


def _ensure_source(s, url: str, title: str | None, company: str, run_id: int) -> tuple[Source, str]:
    ptype, dclass, rel = classify_source(url, company)
    sid = "web:" + hashlib.sha256(url.encode()).hexdigest()[:24]
    src = s.get(Source, sid)
    if src is None:
        src = Source(source_id=sid)
        s.add(src)
    src.name = (title or url)[:500]
    src.publisher = _domain(url) or "unknown"
    src.url = url
    src.data_class = dclass
    src.reliability = rel
    src.license = "Publicly accessible web page; publisher's terms apply (read via Claude web tools)"
    src.retrieved_at = utcnow()
    src.notes = f"{ptype} page; retrieved by Claude server-side web tools in discovery run {run_id}"
    s.flush()
    return src, ptype


def upsert_candidates(ctx):
    out = ctx.dep_output("discover_ipos") or {}
    cands = out.get("candidates") or []
    retrieved = set(out.get("retrieved_urls") or [])
    if not cands:
        raise TaskSkipped("discovery produced no candidates")
    created, updated, excluded = [], [], []
    for i, c in enumerate(cands, 1):
        ctx.check_stop()
        name = str(c.get("company_name") or "").strip()
        if not name:
            excluded.append({"company": None, "reason": "no company name"})
            continue
        if c.get("board") != "mainboard":
            excluded.append({"company": name, "reason": f"board {c.get('board')!r} (only confirmed mainboard kept)"})
            continue
        urls = [u for u in (c.get("source_urls") or []) if u in retrieved]
        if not urls:
            excluded.append({"company": name, "reason": "none of its source URLs was actually retrieved"})
            ctx.emit(EventType.WARNING, {"kind": "discovery_unsourced", "company": name,
                                         "claimed_urls": (c.get("source_urls") or [])[:10]})
            continue
        fields, notes = _clean(c)
        status, basis = _status(fields, c.get("status_reported"))
        if status is None:
            excluded.append({"company": name, "reason": basis})
            continue
        with ctx.session() as s:
            srcs = [_ensure_source(s, u, None, name, ctx.run_id) for u in urls]
            rank = {"exchange": 0, "sebi": 1, "registrar": 2, "company": 3, "other": 9}
            best_src, best_type = sorted(srcs, key=lambda x: rank[x[1]])[0]
            dclass = "third_party" if best_type != "other" else "unverified"
            ipo = _find_existing(s, name, fields)
            flags = {"discovered_by_run": ctx.run_id, "status_basis": basis,
                     "discovery_sources": [x[0].source_id for x in srcs], "discovery_notes": notes}
            if ipo is None:
                comp = Company(legal_name=name)
                s.add(comp)
                s.flush()
                key = "disc:" + hashlib.sha1(f"{_norm_name(name)}|{fields['open_date']}".encode()).hexdigest()[:20]
                ipo = IPO(company_id=comp.id, external_key=key, board="mainboard", status=status,
                          source_id=best_src.source_id, data_class=dclass, quality_flags=flags,
                          **{k: v for k, v in fields.items()})
                s.add(ipo)
                s.flush()
                created.append({"ipo_id": ipo.id, "company": name, "status": status})
            else:
                conflicts = {}
                for k, v in fields.items():
                    cur = getattr(ipo, k)
                    if v in (None, []):
                        continue
                    if cur in (None, []):
                        setattr(ipo, k, v)
                    elif cur != v:
                        conflicts[k] = {"existing": str(cur), "discovered": str(v)}
                qf = dict(ipo.quality_flags or {})
                qf.update({f"discovery_{k}": v for k, v in flags.items()})
                if conflicts:
                    qf["discovery_conflicts"] = conflicts
                ipo.quality_flags = qf
                if ipo.status in REPORTED_STATUSES | {"upcoming", "open", "closed"} and basis == "derived from dates":
                    ipo.status = status
                updated.append({"ipo_id": ipo.id, "company": name, "conflicts": conflicts})
            ipo_id = ipo.id
        ctx.emit(EventType.FACT_EXTRACTED, {"ipo_id": ipo_id, "field": "ipo_candidate", "value": name,
                                            "status": status, "verification": "unverified", "data_class": dclass,
                                            "sources": urls})
        ctx.progress(i, len(cands), "candidates")
    if not created and not updated:
        raise TaskSkipped("no candidate passed the checks: " + "; ".join(
            f"{e['company']}: {e['reason']}" for e in excluded[:10]))
    return ctx.envelope(inputs={"candidates": len(cands)},
                        data_collected=[f"{len(created)} IPO(s) created, {len(updated)} updated, "
                                        f"{len(excluded)} excluded"],
                        sources=[Evidence(url=u) for u in sorted(retrieved)], confidence=0.6,
                        missing=[f"{e['company']}: {e['reason']}" for e in excluded],
                        output={"created": created, "updated": updated, "excluded": excluded})


def discovery_plan() -> PlanOutcome:
    d, u = CATALOGUE["discover_ipos"], CATALOGUE["upsert_discovered"]
    plan = ResearchPlan(rationale="Fixed discovery plan: web research, then a code upsert with provenance.",
                        tasks=[PlanTask(key="discover_ipos", role=d.role, task_type=d.task_type, title=d.title,
                                        objective=d.objective, weight=d.weight),
                               PlanTask(key="upsert_discovered", role=u.role, task_type=u.task_type, title=u.title,
                                        objective=u.objective, depends_on=["discover_ipos"], weight=u.weight)])
    return PlanOutcome(plan, "rules", [], "discovery runs use a fixed plan")


def start_discovery(*, db_url: str | None = None) -> int:
    from .executor import RunExecutor
    from .runtime import _launch
    with session_scope(db_url) as s:
        run = ResearchRun(query=DISCOVERY_QUERY, mode="discovery", status="created",
                          budget_usd=settings().run_budget_usd)
        s.add(run)
        s.flush()
        run_id = run.id
        emit(s, run_id, EventType.RUN_CREATED, payload={"query": DISCOVERY_QUERY, "mode": "discovery",
                                                        "budget_usd": run.budget_usd,
                                                        "llm_configured": llm_configured(),
                                                        "web_research_enabled": settings().enable_web_research})
    reason = None if llm_configured() else NOT_CONFIGURED
    if reason is None and not settings().enable_web_research:
        reason = "web research disabled in settings (enable_web_research=false)"
    ex = RunExecutor(run_id, db_url=db_url, plan=discovery_plan())
    if reason:
        ex.execute()       # no Claude call is possible: tasks become blocked/skipped and the run 'blocked' now
        return run_id
    _launch(ex)
    return run_id
