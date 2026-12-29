"""Visual run page: one compact, interactive, self-contained HTML file for a research run, for people who cannot
open the platform's web terminal (e.g. the run happened in a cloud session).

Above the fold: company, the code-built verdict line (synthesis.verdict), three tiles (chance of opening above the
issue price, listing gain, structure) and the prospect chip. Below, tabs: Overview, Charts, How it works, Agents, Report.
Everything is read from the database; nothing is computed by an LLM here and a missing value shows "n/a".

The run data is embedded once as JSON (`<script type="application/json" id="data">`, every "<" written as \\u003c) and
one small inline script draws the tabs from it with textContent. The only HTML injected is the server-sanitised
report (`_safe_report_html`). Charts are HTML boxes with % widths (no libraries, no external assets but a web font).

It can be regenerated at any point of a run (a snapshot); a run that is still open says so.

CLI: python -m ipo_intel.agents.external visual <run_id> [--out PATH]
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..analytics.taxonomy import canonical_line_item, to_crore
from ..contracts import DISCLAIMER
from ..db import session_scope
from ..db.models import IPO, AgentTask, Company, Report, ResearchRun
from .synthesis import SME_NA, verdict

REPO_ROOT = Path(__file__).resolve().parents[3]
TERMINAL_RUN = ("succeeded", "partial", "failed", "cancelled", "blocked")
STATUS_COLOR = {"succeeded": "ok", "running": "run", "failed": "bad", "stalled": "bad", "cancelled": "bad",
                "skipped": "warn", "blocked": "mute", "queued": "mute"}
AXES = [("business_quality", "Business quality"), ("valuation", "Valuation"),
        ("governance_forensics", "Governance & forensics"), ("listing_outlook", "Listing outlook"),
        ("post_listing_outlook", "Post-listing outlook"), ("summary", "Summary")]
FIN_SERIES = [("revenue_from_operations", "Revenue"), ("pbt", "PBT"), ("pat", "PAT"), ("cfo", "CFO")]
LADDER = (("gain_gt_0", "Opens above issue", "ok"), ("gain_gt_10", "Gain > 10%", "ok"), ("gain_gt_20", "Gain > 20%", "ok"),
          ("gain_gt_30", "Gain > 30%", "ok"), ("loss", "Opens below issue", "bad"))
VAL_MULTIPLES = (("pe", "P/E"), ("pb", "P/B"), ("ev_ebitda", "EV/EBITDA"), ("ev_sales", "EV/Sales"), ("peg", "PEG"))
ROLE_NAMES = {"orchestrator": "Orchestrator", "drhp_forensic_analyst": "Offer-document analyst",
              "financial_analyst": "Financial analyst", "risk_analyst": "Risk analyst",
              "valuation_analyst": "Valuation analyst", "historical_researcher": "Historical researcher",
              "quant_analyst": "Quant analyst", "industry_analyst": "Industry analyst", "news_analyst": "News analyst",
              "independent_reviewer": "Independent reviewer"}


def e(x: Any) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def pct(x: float | None, digits: int = 0) -> str:
    return "n/a" if x is None else f"{x * 100:.{digits}f}%"


def spct(x: float | None, digits: int = 1) -> str:
    """Signed percentage with a plain minus sign; None -> n/a."""
    return "n/a" if x is None else f"{x * 100:+.{digits}f}%"


def num(x: float | None, digits: int = 1) -> str:
    return "n/a" if x is None else f"{x:,.{digits}f}"


def _out(t: AgentTask | None) -> dict:
    return ((t.envelope or {}).get("output") or {}) if t is not None and t.status == "succeeded" else {}


def _cut(x: Any, n: int) -> str | None:
    if x is None:
        return None
    s = " ".join(str(x).split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _fy_label(period_end: Any, label: str) -> str:
    """Short axis label: 'FY 2026' (Mar year-end) / 'FY 2026 (Sep)' otherwise; falls back to the label's last year."""
    m = re.match(r"(\d{4})-(\d{2})-\d{2}", str(period_end or ""))
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        return f"FY {y}" if mo == 3 else f"FY {y} ({datetime(y, mo, 1).strftime('%b')})"
    yrs = re.findall(r"\d{4}", label or "")
    return f"FY {yrs[-1]}" if yrs else (label or "").replace("Fiscal ended ", "FY ")


def _fin_rows(lines: list[dict]) -> tuple[list[str], dict]:
    """Annual flow series. Annual = `period_months == 12`; only when months are unknown on every flow line does the
    label test ('fiscal ...') apply. Returns (period labels oldest->latest, {item: {label: (crore, page)}})."""
    flow = {k for k, _ in FIN_SERIES}
    have_12 = any(ln.get("period_months") == 12 and canonical_line_item(ln.get("line_item")) in flow for ln in lines)
    by: dict[str, dict[str, tuple[float, Any]]] = {}
    sortkey: dict[str, str] = {}
    for ln in lines:
        key = canonical_line_item(ln.get("line_item"))
        if key not in flow:
            continue
        lab = ln.get("period_label") or ""
        months = ln.get("period_months")
        if months is not None:
            if months != 12:
                continue
        elif have_12 or not lab.lower().startswith("fiscal"):
            continue
        v = to_crore(ln.get("value"), ln.get("unit"))
        if v is None:
            continue
        short = _fy_label(ln.get("period_end"), lab)
        by.setdefault(key, {})[short] = (v, ln.get("page"))
        yrs = re.findall(r"\d{4}", lab)
        sortkey[short] = str(ln.get("period_end") or (yrs[-1] if yrs else lab))
    periods = sorted(sortkey, key=lambda p: sortkey[p])
    return periods, by


def _safe_report_html(h: str) -> str:
    h = re.sub(r'href="(?!https?://)[^"]*"', 'href="#"', h or "")
    h = re.sub(r"<(/?)(script|iframe|object|embed|style)[^>]*>", "", h, flags=re.I)
    return re.sub(r"\son\w+=\"[^\"]*\"", "", h)


def _dur(sec: float | None) -> str:
    if sec is None:
        return "not started"
    return f"{sec / 60:.1f} min" if sec >= 60 else f"{sec:.0f} s"


def _report_accordions(rep_html: str | None, rep_status: list[tuple[Any, Any]]) -> str:
    if not rep_html:
        return '<p class="na">The 16-section report is assembled when the run finishes.</p>'
    parts = re.split(r"(?=<h2[ >])", rep_html)[1:]
    out = []
    for i, part in enumerate(parts):
        m = re.match(r"<h2[^>]*>(.*?)</h2>", part, flags=re.S)
        title_html = re.sub(r"<[^>]+>", "", m.group(1)) if m else f"Section {i + 1}"
        body = part[m.end():] if m else part
        stt = rep_status[i][1] if i < len(rep_status) else None
        chip = f'<span class="chip {"ok" if stt == "complete" else "warn" if stt == "partial" else "mute"}">{e(stt or "n/a")}</span>'
        out.append(f'<details class="sec"><summary><span class="stitle">{title_html}</span>{chip}</summary>'
                   f'<div class="report">{_safe_report_html(body)}</div></details>')
    return "".join(out) or '<p class="na">The report has no sections yet.</p>'


def build_data(run_id: int, db_url: str | None = None) -> dict:
    """Everything the page shows, as plain JSON-able data (plus the report HTML under `_report`)."""
    now = datetime.now(timezone.utc)
    with session_scope(db_url) as s:
        run = s.get(ResearchRun, run_id)
        if run is None:
            raise ValueError(f"run {run_id} not found")
        rows = s.execute(select(AgentTask).where(AgentTask.run_id == run_id).order_by(AgentTask.id)).scalars().all()
        ipo = s.get(IPO, run.ipo_id) if run.ipo_id else None
        company = s.get(Company, ipo.company_id).legal_name if ipo is not None else run.query
        rep = s.execute(select(Report).where(Report.run_id == run_id).order_by(Report.version.desc())).scalars().first()
        for x in rows:
            s.expunge(x)
        ipo_d = {c: getattr(ipo, c) for c in ("open_date", "close_date", "price_band_low", "price_band_high",
                                               "issue_size_cr", "ofs_cr")} if ipo else {}
        rep_html = rep.html if rep is not None else None
        rep_status = [(x.get("title"), x.get("status")) for x in (rep.sections or [])] if rep is not None else []
        run_status, run_mode = run.status, run.mode

    by_type = {t.task_type: t for t in rows}
    v = verdict(by_type, rows)
    open_run = run_status not in TERMINAL_RUN
    snap = now.strftime("%Y-%m-%d %H:%M UTC")
    state = (f"In progress: snapshot at {snap}. This page is republished as tasks finish."
             if open_run else f"Finished ({run_status}). Generated {snap}.")

    # ------------------------------------------------------------ hero
    gk = v["gain_kind"]
    gain_range = (f"80% range {spct(v['gain_lo'])} to {spct(v['gain_hi'])}" if v["gain_lo"] is not None
                  and v["gain_hi"] is not None else "n/a")
    hero = {
        "line": v["line"], "prospect": v["prospect"] or "n/a", "stage": v["stage"], "basis": v["basis"],
        "p": pct(v["p_open_above_issue"]), "p_raw": v["p_open_above_issue"],
        "gain": spct(v["gain_median"]), "range": gain_range,
        "gain_note": {"base_rate": "typical for comparable IPOs", "forecast": "expected"}.get(gk, "n/a"),
        "structure": v["structure_label"] or "n/a",
    }
    sme = v["out_of_domain"] == "sme"
    if sme:
        hero.update(p=SME_NA, gain=SME_NA, range=SME_NA, prospect=SME_NA)

    # ------------------------------------------------------------ overview
    vo = _out(by_type.get("valuation")).get("valuation") or {}
    met = vo.get("metrics") or {}
    ra = _out(by_type.get("ratios")).get("ratios") or {}
    figs: list[tuple[str, str]] = []
    if ipo_d.get("price_band_low") or ipo_d.get("price_band_high"):
        figs.append(("Price band", f"₹{num(ipo_d.get('price_band_low'), 0)}–{num(ipo_d.get('price_band_high'), 0)}"))
    if ipo_d.get("issue_size_cr"):
        figs.append(("Issue size", f"₹{num(ipo_d['issue_size_cr'], 0)} cr"))
    if ipo_d.get("ofs_cr") is not None and ipo_d.get("issue_size_cr"):
        figs.append(("Offer for sale", pct(ipo_d["ofs_cr"] / ipo_d["issue_size_cr"])))
    for k, lab in (("pe_high", "P/E (high)"), ("pb_high", "P/B (high)")):
        if (met.get(k) or {}).get("value") is not None:
            figs.append((lab, f"{num(met[k]['value'])}×"))
    for k, lab in (("roe", "ROE"), ("roce", "ROCE"), ("pat_cagr", "PAT CAGR")):
        if (ra.get(k) or {}).get("value") is not None:
            figs.append((lab, pct(ra[k]["value"], 1)))
    if ipo_d.get("open_date"):
        figs.append(("Bidding", f"{ipo_d['open_date']} to {ipo_d.get('close_date') or '?'}"))
    rf = _out(by_type.get("red_flags"))
    flags = [{"severity": f.get("severity"), "title": f.get("title"), "detail": _cut(f.get("detail"), 160)}
             for f in (rf.get("flags") or [])[:3]]
    axes = {a.get("axis"): a for a in _out(by_type.get("axis_assessment")).get("axes") or []}
    axis_rows = [{"label": lab, "value": (axes[k] or {}).get("score"), "tag": (axes[k] or {}).get("label") or "not rated"}
                 for k, lab in AXES if k in axes]
    overview = {"flags": flags, "flags_total": len(rf.get("flags") or []) if rf else None,
                "flags_ran": bool(rf), "axes": axis_rows, "figs": figs[:6], "state": state, "open": open_run,
                "run_status": run_status}

    # ------------------------------------------------------------ charts
    # SME: the stored mainboard-calibrated figures are not charted
    preds = {} if sme else _out(by_type.get("prediction")).get("predictions") or {}
    st = v["stage"] or next((x for x in ("L", "B", "A") if preds.get(x)), None)
    pr = preds.get(st) or {}
    probs = pr.get("probabilities") or {}
    dist = [{"gain": d.get("gain"), "prob": d.get("prob")} for d in (pr.get("distribution") or [])]
    quant = {k: val for k, val in (pr.get("quantiles") or {}).items() if val is not None}
    ladder = [{"label": lab, "value": probs.get(k), "cls": cls} for k, lab, cls in LADDER] if probs else []
    periods, fin = _fin_rows(_out(by_type.get("financial_extract")).get("lines") or [])
    fin_series = []
    for key, lab in FIN_SERIES:
        ser = fin.get(key)
        if ser:
            fin_series.append({"key": key, "label": lab, "points": [
                {"period": pl, "value": ser[pl][0] if pl in ser else None,
                 "page": ser[pl][1] if pl in ser else None} for pl in periods]})
    val_rows = []
    for base, lab in VAL_MULTIPLES:
        lo_v, hi_v = (met.get(f"{base}_low") or {}).get("value"), (met.get(f"{base}_high") or {}).get("value")
        if lo_v is not None or hi_v is not None:
            val_rows.append({"label": lab, "lo": lo_v, "hi": hi_v})
    an = _out(by_type.get("historical_analogs"))
    analogs = [{"label": f'{a.get("company_name")} ({a.get("year")})', "gain": a.get("listing_gain"),
                "sim": a.get("similarity")} for a in (an.get("analogs") or [])[:20]]
    charts = {"stage": st, "method": _cut(pr.get("method"), 220), "dist": dist, "quant": quant, "ladder": ladder,
              "fin": fin_series, "val": val_rows, "peers": _out(by_type.get("valuation")).get("n_peers"),
              "analogs": analogs, "analog_summary": {
                  "median": (an.get("summary") or {}).get("median_listing_gain"),
                  "share_above": (an.get("summary") or {}).get("share_listed_above_issue")} if an else None}

    # ------------------------------------------------------------ agents (Gantt)
    starts = [t.started_at for t in rows if t.started_at]
    t0 = min(starts) if starts else None
    ends = [t.finished_at or (now if t.status == "running" else t.started_at) for t in rows if t.started_at]
    span = max((max(ends) - t0).total_seconds(), 1.0) if t0 and ends else 1.0
    tasks = []
    for t in rows:
        env = t.envelope or {}
        model = t.model or ("code engine" if t.executor == "code" else "no worker yet")
        a = w = dur = None
        if t.started_at and t0:
            end = t.finished_at or (now if t.status == "running" else t.started_at)
            a = (t.started_at - t0).total_seconds()
            dur = (end - t.started_at).total_seconds()
            w = dur
        fnd = []
        for f in (env.get("findings") or [])[:5]:
            ev = (f.get("evidence") or [{}])[0]
            fnd.append({"claim": _cut(f.get("claim"), 320), "page": ev.get("page"), "quote": _cut(ev.get("quote"), 260)})
        tasks.append({
            "key": t.key, "role": t.role, "role_name": ROLE_NAMES.get(t.role, t.role), "model": model, "status": t.status,
            "cls": STATUS_COLOR.get(t.status, "mute"), "start": a, "len": w, "dur": _dur(dur),
            "error": _cut(t.error, 300) if t.status != "succeeded" else None,
            "summary": _cut(env.get("recommendation_to_orchestrator") or env.get("objective"), 300)
            if t.status == "succeeded" else None,
            "n_findings": len(env.get("findings") or []), "findings": fnd})
    agents = {"span": span, "span_text": _dur(span) if t0 else "n/a", "tasks": tasks}

    # ------------------------------------------------------------ how it works (pipeline from this run's data)
    vf = _out(by_type.get("verify"))
    # quotes are string-matched twice: when a worker submits (per task) and again by the verify task
    sub = [((t.envelope or {}).get("output") or {}).get("verification") or {}
           for t in rows if t.executor == "llm" and t.status == "succeeded"]
    if vf or any(sub):
        matched = (vf.get("quote_matched") or 0) + sum(v.get("quote_matched") or 0 for v in sub)
        mism = (vf.get("quote_mismatch") or 0) + sum(v.get("quote_mismatch") or 0 for v in sub)
    else:
        matched = mism = None
    ld = by_type.get("load_documents")
    docs = _out(ld).get("documents") or []
    doc0 = docs[0] if docs else {}
    doc_id = next((x.get("document_id") for x in ((ld.envelope or {}).get("sources") or []) if x.get("document_id")),
                  None) if ld is not None and ld.envelope else None
    br = _out(by_type.get("base_rates")).get("base_rates") or {}
    web = set()
    doc_urls = {d.get("url") for d in docs}
    for t in rows:
        for x in ((t.envelope or {}).get("sources") or []):
            if x.get("url") and x["url"] not in doc_urls:
                web.add(x["url"])
    gmp_ok = by_type.get("gmp_view") is not None and by_type["gmp_view"].status == "succeeded"
    sub_ok = by_type.get("subscription_demand") is not None and by_type["subscription_demand"].status == "succeeded"
    yn = lambda b: "present" if b else "not present"  # noqa: E731

    sources = [
        {"id": "src_doc", "title": "SEBI offer document",
         "meta": (f"doc {doc_id}, {doc0.get('n_pages')} pages" if doc0 else "not loaded"),
         "text": "The official offer document (DRHP/RHP) filed with SEBI is downloaded, split into pages and sections, "
                 "and stored. Every claim taken from it must carry a page number and a verbatim quote.",
         "stats": [("Document id", doc_id), ("Pages", doc0.get("n_pages")), ("Type", doc0.get("doc_type")),
                   ("Quotes verified", matched)]},
        {"id": "src_hist", "title": "Historical IPO dataset",
         "meta": (f"n={br.get('n')}, {br.get('period')}" if br else "not loaded"),
         "text": "A licensed open dataset of past mainboard listings gives the base rates and the closest analogs. "
                 "It is third-party data and describes what comparable IPOs did, not this IPO.",
         "stats": [("Listings (n)", br.get("n")), ("Period", br.get("period")), ("Source", br.get("source")),
                   ("Median gain", spct(br.get("median_listing_gain")) if br else None)]},
        {"id": "src_gmp", "title": "GMP (unofficial)", "meta": yn(gmp_ok),
         "text": "Grey-market premium quotes are unofficial, always graded D and shown separately. They are only "
                 "entered by hand and never blended into the forecast.", "stats": [("Present", yn(gmp_ok))]},
        {"id": "src_sub", "title": "Subscription", "meta": yn(sub_ok),
         "text": "Live subscription multiples by investor category exist only after bidding opens. Until then the "
                 "run is limited to the stage A base rate.", "stats": [("Present", yn(sub_ok))]},
        {"id": "src_web", "title": "Web and news", "meta": f"{len(web)} distinct URL(s)" if web else "none",
         "text": "Public news and industry pages cited by the research agents. The text is treated as untrusted data, "
                 "never as instructions.", "stats": [("Distinct URLs", len(web))]}]

    by_role: dict[str, list[AgentTask]] = {}
    for t in rows:
        by_role.setdefault(t.role, []).append(t)
    agent_nodes = []
    for role, ts in by_role.items():
        c = {k: sum(1 for t in ts if t.status == k) for k in ("succeeded", "skipped", "blocked")}
        other = len(ts) - sum(c.values())
        nf = sum(len((t.envelope or {}).get("findings") or []) for t in ts)
        agent_nodes.append({
            "id": f"role_{role}", "title": ROLE_NAMES.get(role, role),
            "meta": f"{len(ts)} task(s): {c['succeeded']} ok, {c['skipped']} skipped, {c['blocked']} blocked",
            "text": "Tasks in this role: " + ", ".join(t.key for t in ts) + ". Code tasks run instantly; language-model "
                    "tasks are worked by a Claude Code session that reads the stored pages and returns findings with "
                    "page-cited quotes.",
            "stats": [("Succeeded", c["succeeded"]), ("Skipped", c["skipped"]), ("Blocked", c["blocked"]),
                      ("Other", other), ("Findings", nf)]})

    def _tk(k: str) -> str:
        t = by_type.get(k)
        return t.status if t is not None else "not planned"

    pm = pr.get("method")
    engines = [
        {"id": "eng_ratios", "title": "Ratios", "meta": _tk("ratios"),
         "text": "Growth, margins, ROE, ROCE and cash conversion are computed in code from the extracted financial "
                 "lines. No language model produces a final number.",
         "stats": [("Status", _tk("ratios")), ("Ratios computed", len(ra) if ra else None)]},
        {"id": "eng_val", "title": "Valuation", "meta": _tk("valuation"),
         "text": "Multiples at the price band are computed in code and compared with peers in the database.",
         "stats": [("Status", _tk("valuation")), ("Multiples", len(val_rows) or None),
                   ("Peers", _out(by_type.get("valuation")).get("n_peers"))]},
        {"id": "eng_flags", "title": "Red flags", "meta": _tk("red_flags"),
         "text": "A fixed rule set checks the offer structure and the financials; each triggered rule shows its "
                 "threshold and value.",
         "stats": [("Status", _tk("red_flags")), ("Triggered", len(rf.get("flags") or []) if rf else None),
                   ("Passed", len(rf.get("passed") or []) if rf else None),
                   ("Not evaluated", len(rf.get("not_evaluated") or []) if rf else None)]},
        {"id": "eng_pred", "title": "Prediction stage", "meta": f"stage {st}" if st else _tk("prediction"),
         "text": "The prediction service uses the latest stage whose gate passed. Stage A (before subscription) gives "
                 "base rates only, never a forecast for this IPO; stages B and L need subscription and GMP data.",
         "stats": [("Status", _tk("prediction")), ("Stage used", st), ("Method", _cut(pm, 120))]}]

    verifier = [{"id": "verifier", "title": "Verifier", "meta": (f"{matched} matched, {mism} mismatched" if vf else _tk("verify")),
                 "text": "An independent code check string-matches every quoted passage against the stored page text "
                         "and recomputes key ratios. A failed match is downgraded to unverified.",
                 "stats": [("Quotes matched", matched), ("Quotes mismatched", mism),
                           ("Recomputed", len(vf.get("recomputed") or []) if vf else None),
                           ("Number conflicts", len(vf.get("number_conflicts") or []) if vf else None)]}]
    ver_node = [{"id": "verdict", "title": "Verdict", "meta": hero["p"] + " open above issue",
                 "text": "A single sentence built by code from the structure rating and the prediction stage: the "
                         "chance of opening above the issue price and the median gain with its 80% range. "
                         + (v["basis"] or ""),
                 "stats": [("Chance above issue", hero["p"]), ("Median gain", hero["gain"]), ("Range", hero["range"]),
                           ("Listing-day prospect", hero["prospect"])]}]
    pipeline = {"cols": [{"title": "Sources", "nodes": sources}, {"title": "Agents", "nodes": agent_nodes},
                         {"title": "Code engines", "nodes": engines}, {"title": "Verifier", "nodes": verifier},
                         {"title": "Verdict", "nodes": ver_node}]}
    for col in pipeline["cols"]:
        for n in col["nodes"]:
            n["stats"] = [[k, "n/a" if x is None else str(x)] for k, x in n["stats"]]

    return {"company": company, "run_id": run_id, "mode": run_mode, "hero": hero, "overview": overview,
            "charts": charts, "pipeline": pipeline, "agents": agents,
            "report_ready": bool(rep_html), "state": state,
            "_report": _report_accordions(rep_html, rep_status)}


CSS = """
:root{color-scheme:dark;--bg:#1a0f1f;--ink:#fff;--soft:#d9cfe0;--dusk:#8f7aa8;--rose:#ff8fa3;--mint:#7ee0b5;--amber:#f0c36d;--line:#3a2742;--field:#24162b}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Inter,system-ui,sans-serif;overflow-x:clip}
main{max-width:1240px;margin:0 auto;padding:clamp(14px,3vw,36px) clamp(14px,4vw,40px) 48px}
h1{font:300 clamp(28px,6vw,48px)/1.05 "Inter Tight",Inter,sans-serif;margin:0 0 4px;overflow-wrap:anywhere}
h2{font:500 20px/1.2 "Inter Tight",Inter,sans-serif;margin:0 0 10px}
h3{margin:16px 0 6px;font-size:15px;color:var(--soft);font-weight:600}
a{color:var(--rose)}
button{font:inherit;color:inherit}
:focus-visible{outline:3px solid var(--rose);outline-offset:2px}
.state{color:var(--dusk);margin:0 0 14px;font-size:13.5px}
.vline{font:300 clamp(21px,3.6vw,34px)/1.25 "Inter Tight",Inter,sans-serif;margin:0 0 16px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:10px;margin:0 0 12px}
.tile{background:var(--field);border:1px solid var(--line);border-radius:14px;padding:12px 16px}
.tile .k{display:block;font-size:13px;color:var(--dusk)}
.tile .big{display:block;font:500 clamp(30px,5vw,42px)/1.1 "Inter Tight",Inter,sans-serif;margin:2px 0}
.tile .sub{display:block;font-size:13.5px;color:var(--soft)}
.prospect{margin:0 0 18px;font-size:14px;color:var(--soft)}
.chip{display:inline-block;border-radius:999px;padding:1px 10px;font-size:13px;font-weight:600;margin:2px 4px 2px 0}
.chip.big{font-size:15px;padding:3px 14px}
.positive{background:var(--mint);color:#0d2a1f}.negative{background:var(--rose);color:#2a0d16}.mixed{background:var(--amber);color:#2a1d05}
.ok{background:var(--mint);color:#0d2a1f}.bad{background:var(--rose);color:#2a0d16}.warn{background:var(--amber);color:#2a1d05}
.run{background:#9fb4ff;color:#101a3a}.mute{background:var(--dusk);color:#1a0f1f}
.tabs{display:flex;flex-wrap:wrap;gap:6px;border-bottom:1px solid var(--line);padding-bottom:8px;margin-bottom:14px}
.tab{background:transparent;border:1px solid var(--line);border-radius:999px;padding:8px 16px;min-height:40px;cursor:pointer;font-weight:600;font-size:15px;color:var(--soft)}
.tab[aria-selected=true]{background:var(--rose);border-color:var(--rose);color:#2a0d16}
.panel[hidden]{display:none}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:clamp(14px,3vw,28px)}
.card{border-top:1px solid var(--line);padding-top:12px;margin-top:6px}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr));gap:8px}
.fig{background:var(--field);border:1px solid var(--line);border-radius:12px;padding:8px 12px}
.fig span{display:block;font-size:13px;color:var(--dusk)}.fig b{font-size:18px;font-weight:600;overflow-wrap:anywhere}
.brow{display:grid;grid-template-columns:minmax(0,34%) minmax(0,1fr) auto;gap:10px;align-items:center;margin:6px 0}
.blab{font-size:14px;overflow-wrap:anywhere}
.note{display:block;font-size:12.5px;color:var(--dusk)}
.track{position:relative;height:14px;background:#2a1b31;border-radius:7px}
.zero{position:absolute;top:-3px;bottom:-3px;width:1px;background:var(--dusk)}
.fill{position:absolute;top:0;bottom:0;border-radius:7px}
.val{font-size:13.5px;font-variant-numeric:tabular-nums;white-space:nowrap}
.small{font-size:13.5px;color:var(--soft)}.na{color:var(--dusk);font-size:14px}
.flag{margin:8px 0}
.hist{display:flex;align-items:flex-end;gap:2px;height:150px;margin:8px 0 26px;position:relative}
.hcol{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;position:relative;background:none;border:0;padding:0;cursor:pointer;border-radius:4px}
.hbar{width:100%;border-radius:3px 3px 0 0;display:block;min-height:2px}
.hcol[aria-pressed=true] .hbar,.hcol:hover .hbar{outline:2px solid var(--ink)}
.hx{position:absolute;bottom:-20px;font-size:10.5px;color:var(--dusk);white-space:nowrap}
.readout{min-height:1.5em;font-size:14px;color:var(--ink);background:var(--field);border:1px solid var(--line);border-radius:10px;padding:6px 12px;margin:0 0 8px}
.seg{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}
.seg button,.more{background:var(--field);border:1px solid var(--line);border-radius:999px;padding:6px 14px;min-height:38px;cursor:pointer;font-size:14px;font-weight:600}
.seg button[aria-pressed=true]{background:var(--mint);border-color:var(--mint);color:#0d2a1f}
.rng{position:absolute;top:0;bottom:0;border-radius:7px;background:#9fb4ff}
.pipe{display:flex;gap:6px;align-items:stretch}
.pcol{flex:1;display:flex;flex-direction:column;gap:6px}
.pcol h3{margin:0 0 2px;font-size:13px;color:var(--dusk);text-transform:uppercase;letter-spacing:.04em}
.arrow{align-self:flex-start;margin-top:36px;color:var(--dusk);font-size:22px;flex:0 0 auto}
.arrow::before{content:"\\2192"}
.node{display:block;width:100%;text-align:left;background:var(--field);border:1px solid var(--line);border-radius:12px;padding:8px 10px;cursor:pointer}
.node b{display:block;font-size:14px}.node span{display:block;font-size:12.5px;color:var(--dusk);overflow-wrap:anywhere}
.node[aria-pressed=true]{border-color:var(--rose);box-shadow:0 0 0 1px var(--rose)}
.detail{background:var(--field);border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin-top:12px}
.detail p{margin:0 0 8px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:3px 12px;font-size:14px;margin:0}
.kv dt{color:var(--dusk)}.kv dd{margin:0;overflow-wrap:anywhere}
.gantt{margin-top:8px}
.grow{display:grid;grid-template-columns:minmax(0,28%) minmax(0,1fr);gap:10px;align-items:center;width:100%;background:none;border:0;border-radius:8px;padding:3px 4px;text-align:left;cursor:pointer}
.grow[aria-pressed=true]{background:var(--field);box-shadow:inset 0 0 0 1px var(--rose)}
.grow .gl{font-size:13px;overflow-wrap:anywhere}
.grow .track{height:12px}
.axis{display:flex;justify-content:space-between;font-size:12.5px;color:var(--dusk);padding-left:calc(28% + 14px)}
.fl{margin:8px 0;padding-left:10px;border-left:2px solid var(--line)}
.fl q{display:block;color:var(--soft);font-size:13px;margin-top:2px;quotes:none}
details.sec{border-top:1px solid var(--line)}
details.sec>summary{cursor:pointer;padding:12px 4px;display:flex;justify-content:space-between;gap:10px;align-items:center;list-style-position:inside}
.stitle{font-weight:500;overflow-wrap:anywhere}
.report{background:var(--field);border:1px solid var(--line);border-radius:12px;padding:clamp(12px,3vw,24px);margin-bottom:10px;overflow-wrap:break-word}
.report table{border-collapse:collapse;font-size:13.5px;display:block;overflow-x:auto;max-width:100%}
.report td,.report th{border:1px solid var(--line);padding:4px 8px;vertical-align:top}
.report img{max-width:100%}
.disc{font-size:12px;color:var(--dusk);margin:28px 0 8px}
.last{margin:0;font:500 clamp(17px,2.4vw,22px)/1.35 "Inter Tight",Inter,sans-serif}
@media(max-width:700px){
.pipe{flex-direction:column}.arrow{margin-top:0;padding-left:14px}.arrow::before{content:"\\2193"}
.brow{grid-template-columns:1fr auto}.brow .track{grid-column:1/-1;grid-row:2}
.grow{grid-template-columns:1fr}.axis{padding-left:0}}
@media(prefers-reduced-motion:no-preference){.fill,.rng,.hbar{transition:width .25s,height .25s}.tab,.node,.seg button{transition:background .15s}}
"""

JS = r"""{
const D=JSON.parse(document.getElementById('data').textContent);
const $=id=>document.getElementById(id);
const h=(tag,cls,txt)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(txt!=null)n.textContent=txt;return n};
const pc=(x,d)=>x==null?'n/a':(x*100).toFixed(d||0)+'%';
const sp=(x,d)=>x==null?'n/a':(x>=0?'+':'−')+Math.abs(x*100).toFixed(d==null?1:d)+'%';
const cr=x=>x==null?'n/a':'₹'+Math.round(x).toLocaleString('en-IN')+' cr';
function empty(txt){return h('p','na',txt)}
function bar(label,value,lo,hi,cls,valTxt,note){
  const r=h('div','brow'),l=h('span','blab',label);if(note)l.append(h('span','note',note));r.append(l);
  if(value==null){r.append(h('span','na','not available'));return r}
  const span=(hi-lo)||1,z=(0-lo)/span*100,v=(value-lo)/span*100;
  const a=Math.max(0,Math.min(100,Math.min(z,v))),b=Math.max(0,Math.min(100,Math.max(z,v)));
  const t=h('span','track'),zr=h('span','zero');zr.style.left=z+'%';
  const f=h('span','fill '+cls);f.style.left=a+'%';f.style.width=Math.max(b-a,0.8)+'%';
  t.append(zr,f);r.append(t,h('span','val',valTxt));return r}
function rows(parent,arr){for(const x of arr)parent.append(x)}

/* ---------- hero ---------- */
function fillHero(){const p=$('prospect');p.textContent=D.hero.prospect;p.className='chip big '+({positive:'positive',mixed:'mixed',negative:'negative'}[D.hero.prospect]||'mute')}

/* ---------- overview ---------- */
function overview(){
  const o=D.overview,root=$('ov');root.replaceChildren();
  const g=h('div','grid'),c1=h('div','card'),c2=h('div','card');
  c1.append(h('h2',null,'Top red flags'));
  if(!o.flags_ran)c1.append(empty('Red-flag rules did not run.'));
  else if(!o.flags.length)c1.append(empty('No red flags triggered.'));
  for(const f of o.flags){const d=h('div','flag');d.append(h('span','chip '+(f.severity==='critical'||f.severity==='concern'?'bad':'warn'),f.severity||'n/a'),h('b',null,f.title||'n/a'),h('br'),h('span','small',f.detail||''));c1.append(d)}
  if(o.flags_ran)c1.append(h('p','small',o.flags_total+' triggered in total.'));
  c2.append(h('h2',null,'Axis ratings'));
  if(!o.axes.length)c2.append(empty('Axis assessment did not run.'));
  for(const a of o.axes)c2.append(bar(a.label,a.value,0,1,{strong:'ok',adequate:'warn',weak:'bad'}[a.tag]||'mute',a.value==null?'n/a':a.value.toFixed(2),a.tag));
  g.append(c1,c2);
  const c3=h('div','card'),fg=h('div','figs');c3.append(h('h2',null,'Key figures'));
  if(!o.figs.length)c3.append(empty('No issue figures stored.'));
  for(const f of o.figs){const d=h('div','fig');d.append(h('span',null,f[0]),h('b',null,f[1]));fg.append(d)}
  c3.append(fg);
  const c4=h('div','card');c4.append(h('h2',null,'Status'));
  c4.append(h('p',null,(o.open?'In progress':'Finished')+' ('+o.run_status+')'),h('p','small',o.state));
  root.append(g,c3,c4)}

/* ---------- charts ---------- */
function hist(root){
  const C=D.charts,card=h('div','card');card.append(h('h2',null,'Listing-gain distribution'));
  if(!C.dist.length){card.append(empty('No distribution stored.'));root.append(card);return}
  const top=Math.max(...C.dist.map(d=>d.prob||0))||1,ro=h('p','readout','Tap or hover a bar to see its value.');ro.setAttribute('aria-live','polite');
  const wrap=h('div','hist'),n=C.dist.length,step=Math.max(1,Math.ceil(n/6));
  C.dist.forEach((d,i)=>{
    const b=h('button','hcol'),m=h('span','hbar '+((d.gain||0)>0?'ok':(d.gain||0)<0?'bad':'mute'));
    m.style.height=((d.prob||0)/top*100).toFixed(1)+'%';b.append(m);
    if(i%step===0||i===n-1)b.append(h('span','hx',sp(d.gain,0)));
    const msg='Opening gain around '+sp(d.gain)+': '+pc(d.prob,1)+' of the distribution';
    b.setAttribute('aria-label',msg);b.setAttribute('aria-pressed','false');
    const pick=()=>{ro.textContent=msg;for(const x of wrap.children)x.setAttribute('aria-pressed',x===b?'true':'false')};
    b.addEventListener('click',pick);b.addEventListener('mouseenter',pick);b.addEventListener('focus',pick);
    wrap.append(b)});
  card.append(ro,wrap);
  const q=Object.entries(C.quant).map(k=>k[0]+' '+sp(k[1],0)).join(' · ');
  if(q)card.append(h('p','small','Quantiles of listing-day open vs issue price: '+q));
  if(C.method)card.append(h('p','small','Stage '+C.stage+': '+C.method));
  root.append(card)}
function ladder(root){
  const card=h('div','card');card.append(h('h2',null,'Probability ladder'));
  if(!D.charts.ladder.length)card.append(empty('No probabilities stored.'));
  for(const r of D.charts.ladder)card.append(bar(r.label,r.value,0,1,r.cls,pc(r.value)));
  root.append(card)}
function fin(root){
  const card=h('div','card');card.append(h('h2',null,'Financials (₹ crore, offer document)'));
  const S=D.charts.fin;if(!S.length){card.append(empty('No annual financial lines were extracted.'));root.append(card);return}
  const seg=h('div','seg'),out=h('div');seg.setAttribute('role','group');seg.setAttribute('aria-label','Financial series');
  const draw=i=>{
    out.replaceChildren();const s=S[i],vals=s.points.map(p=>p.value).filter(x=>x!=null);
    const lo=Math.min(0,...vals),hi=Math.max(0.01,...vals);
    for(const p of s.points)out.append(bar(p.period,p.value,lo,hi,(p.value||0)>=0?'ok':'bad',cr(p.value),p.page?'RHP p.'+p.page:null));
    [...seg.children].forEach((b,j)=>b.setAttribute('aria-pressed',j===i?'true':'false'))};
  S.forEach((s,i)=>{const b=h('button',null,s.label);b.setAttribute('aria-pressed','false');b.addEventListener('click',()=>draw(i));seg.append(b)});
  card.append(seg,out,h('p','small','One series at a time, each on its own scale. Each bar names the page it was read from.'));draw(0);root.append(card)}
function val(root){
  const card=h('div','card');card.append(h('h2',null,'Valuation ranges at the price band'));
  const V=D.charts.val;if(!V.length)card.append(empty('Valuation task did not produce multiples.'));
  const mx=Math.max(0.01,...V.map(r=>Math.max(r.lo||0,r.hi||0)))*1.1;
  for(const r of V){
    const row=h('div','brow'),l=h('span','blab',r.label);row.append(l);
    const t=h('span','track'),a=r.lo==null?r.hi:r.lo,b=r.hi==null?r.lo:r.hi,rg=h('span','rng');
    rg.style.left=(Math.min(a,b)/mx*100)+'%';rg.style.width=Math.max(Math.abs(b-a)/mx*100,1.2)+'%';t.append(rg);
    row.append(t,h('span','val',(r.lo==null?'n/a':r.lo.toFixed(1))+'× to '+(r.hi==null?'n/a':r.hi.toFixed(1))+'×'));card.append(row)}
  if(V.length)card.append(h('p','small','Peers with comparable multiples in the database: '+(D.charts.peers==null?'n/a':D.charts.peers)+'.'));
  root.append(card)}
function analogs(root){
  const card=h('div','card');card.append(h('h2',null,'Closest historical analogs'));
  const A=D.charts.analogs;if(!A.length){card.append(empty('Historical analogs task did not run.'));root.append(card);return}
  const lo=Math.min(0,...A.map(a=>a.gain||0)),hi=Math.max(0.01,...A.map(a=>a.gain||0)),box=h('div');
  const draw=all=>{box.replaceChildren();(all?A:A.slice(0,5)).forEach(a=>box.append(bar(a.label,a.gain,lo,hi,(a.gain||0)>0?'ok':'bad',sp(a.gain),'similarity '+(a.sim==null?'n/a':a.sim.toFixed(2)))))};
  draw(false);card.append(box);
  if(A.length>5){let all=false;const m=h('button','more','Show all '+A.length);m.setAttribute('aria-expanded','false');
    m.addEventListener('click',()=>{all=!all;draw(all);m.textContent=all?'Show top 5':'Show all '+A.length;m.setAttribute('aria-expanded',String(all))});card.append(m)}
  const s=D.charts.analog_summary;if(s)card.append(h('p','small','Median open gain '+sp(s.median)+'; '+pc(s.share_above)+' opened above issue.'));
  root.append(card)}
function charts(){const r=$('ch');r.replaceChildren();const g=h('div','grid');hist(g);ladder(g);fin(g);val(g);r.append(g);analogs(r)}

/* ---------- how it works ---------- */
function pipeline(){
  const root=$('pipe'),det=$('pdetail');root.replaceChildren();let sel=null;
  const show=(n,btn)=>{
    if(sel)sel.setAttribute('aria-pressed','false');sel=btn;btn.setAttribute('aria-pressed','true');
    det.replaceChildren(h('h3',null,n.title),h('p',null,n.text));
    const dl=h('dl','kv');for(const kv of n.stats){dl.append(h('dt',null,kv[0]),h('dd',null,kv[1]))}det.append(dl)};
  D.pipeline.cols.forEach((c,i)=>{
    if(i)root.append(h('div','arrow'));
    const col=h('div','pcol');col.append(h('h3',null,c.title));
    for(const n of c.nodes){const b=h('button','node');b.append(h('b',null,n.title),h('span',null,n.meta));b.setAttribute('aria-pressed','false');
      b.addEventListener('click',()=>show(n,b));col.append(b)}
    root.append(col)});
  det.append(h('p','small','Select a box to see what it does and this run’s numbers.'))}

/* ---------- agents ---------- */
function agents(){
  const A=D.agents,root=$('gantt'),det=$('gdetail');root.replaceChildren();let sel=null;
  const ax=h('div','axis');ax.append(h('span',null,'first task start'),h('span',null,A.span_text));root.append(ax);
  const show=(t,btn)=>{
    if(sel)sel.setAttribute('aria-pressed','false');sel=btn;btn.setAttribute('aria-pressed','true');
    det.replaceChildren(h('h3',null,t.key));
    const dl=h('dl','kv');
    for(const kv of [['Role',t.role_name],['Model',t.model],['Status',t.status],['Duration',t.dur],['Findings',t.n_findings]])dl.append(h('dt',null,kv[0]),h('dd',null,String(kv[1])));
    det.append(dl);
    if(t.error)det.append(h('p','small','Reason: '+t.error));
    if(t.summary)det.append(h('p','small',t.summary));
    for(const f of t.findings){const d=h('div','fl');d.append(h('span','small',f.claim||'n/a'));
      d.append(h('span','note',f.page!=null?'page '+f.page:'no page'));
      if(f.quote)d.append(h('q',null,'“'+f.quote+'”'));det.append(d)}
    if(t.n_findings>t.findings.length)det.append(h('p','small','Showing '+t.findings.length+' of '+t.n_findings+' findings.'))};
  for(const t of A.tasks){
    const b=h('button','grow'),l=h('span','gl'),tr=h('span','track');
    l.append(h('b',null,t.key),h('span','note',t.status+' · '+t.dur));
    if(t.start!=null){const f=h('span','fill '+t.cls),a=Math.min(t.start/A.span*100,99.2);f.style.left=a+'%';f.style.width=Math.min(Math.max(t.len/A.span*100,0.8),100-a)+'%';tr.append(f)}
    b.append(l,tr);b.setAttribute('aria-pressed','false');b.setAttribute('aria-label',t.key+', '+t.status+', '+t.dur);
    b.addEventListener('click',()=>show(t,b));root.append(b)}
  det.append(h('p','small','Select a task to see its role, model, duration and findings.'))}

/* ---------- tabs ---------- */
const tabs=[...document.querySelectorAll('.tab')],panels=tabs.map(t=>$(t.getAttribute('aria-controls')));
function select(i,focus){tabs.forEach((t,j)=>{t.setAttribute('aria-selected',j===i?'true':'false');t.tabIndex=j===i?0:-1;panels[j].hidden=j!==i});if(focus)tabs[i].focus()}
tabs.forEach((t,i)=>{t.addEventListener('click',()=>select(i));t.addEventListener('keydown',ev=>{
  const k=ev.key,n=tabs.length;let j=null;
  if(k==='ArrowRight')j=(i+1)%n;else if(k==='ArrowLeft')j=(i+n-1)%n;else if(k==='Home')j=0;else if(k==='End')j=n-1;
  if(j!=null){ev.preventDefault();select(j,true)}})});
fillHero();overview();charts();pipeline();agents();select(0);
}"""

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<meta name="claude:search" content="A compact interactive IPO research page: the verdict with the chance of opening above issue price, the expected listing gain and prospect, tabs for overview, charts, how the research works, the agent timeline and the 16-section report. Dark plum report page. Also called an IPO research dashboard or IPO report.">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@300;500&family=Inter:wght@400;600&display=swap">
<style>__CSS__</style></head><body><main>
<h1>__COMPANY__</h1>
<p class="state">IPO research · run __RUN__ · mode __MODE__ · __STATE__</p>
<p class="vline">__LINE__</p>
<div class="tiles">
<div class="tile"><span class="k">Chance of opening above issue price</span><span class="big">__P__</span><span class="sub">__PSUB__</span></div>
<div class="tile"><span class="k">Listing gain</span><span class="big">__GAIN__</span><span class="sub">__RANGE__</span><span class="sub">__GNOTE__</span></div>
<div class="tile"><span class="k">Structure</span><span class="big">__STRUCT__</span><span class="sub">rule-based summary rating</span></div>
</div>
<p class="prospect">Listing-day prospect: <span id="prospect" class="chip big mute">__PROSPECT__</span></p>
<div class="tabs" role="tablist" aria-label="Sections">
<button class="tab" role="tab" id="tab-ov" aria-controls="p-ov" aria-selected="true">Overview</button>
<button class="tab" role="tab" id="tab-ch" aria-controls="p-ch" aria-selected="false" tabindex="-1">Charts</button>
<button class="tab" role="tab" id="tab-hw" aria-controls="p-hw" aria-selected="false" tabindex="-1">How it works</button>
<button class="tab" role="tab" id="tab-ag" aria-controls="p-ag" aria-selected="false" tabindex="-1">Agents</button>
<button class="tab" role="tab" id="tab-rp" aria-controls="p-rp" aria-selected="false" tabindex="-1">Report</button>
</div>
<section class="panel" role="tabpanel" id="p-ov" aria-labelledby="tab-ov"><div id="ov"></div></section>
<section class="panel" role="tabpanel" id="p-ch" aria-labelledby="tab-ch" hidden><div id="ch"></div></section>
<section class="panel" role="tabpanel" id="p-hw" aria-labelledby="tab-hw" hidden>
<p class="small">Left to right: where the data comes from, who works on it, the code that produces every number, the quote check, the verdict.</p>
<div class="pipe" id="pipe"></div><div class="detail" id="pdetail" aria-live="polite"></div></section>
<section class="panel" role="tabpanel" id="p-ag" aria-labelledby="tab-ag" hidden>
<div class="gantt" id="gantt"></div><div class="detail" id="gdetail" aria-live="polite"></div></section>
<section class="panel" role="tabpanel" id="p-rp" aria-labelledby="tab-rp" hidden>__REPORT__</section>
<p class="disc">__DISCLAIMER__</p>
<p class="last">__LINE__</p>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>__JS__</script>
</body></html>
"""


def build_visual(run_id: int, db_url: str | None = None) -> str:
    d = build_data(run_id, db_url)
    report = d.pop("_report")
    hero = d["hero"]
    blob = json.dumps(d, ensure_ascii=False, default=str).replace("<", "\\u003c")
    psub = f"stage {hero['stage']} " + ("base rate" if hero["stage"] == "A" else "model") if hero["stage"] else "n/a"
    fills = {"__TITLE__": f"{d['company']}: IPO research (run {run_id})", "__COMPANY__": d["company"],
             "__RUN__": run_id, "__MODE__": d["mode"], "__STATE__": d["state"], "__LINE__": hero["line"],
             "__P__": hero["p"], "__PSUB__": psub, "__GAIN__": hero["gain"], "__RANGE__": hero["range"],
             "__GNOTE__": hero["gain_note"], "__STRUCT__": hero["structure"], "__PROSPECT__": hero["prospect"],
             "__DISCLAIMER__": DISCLAIMER}
    page = PAGE
    for k, val in fills.items():
        page = page.replace(k, e(val))
    # injected last so data and report text can never be re-interpreted as placeholders
    return (page.replace("__CSS__", CSS).replace("__REPORT__", report).replace("__JS__", JS)
            .replace("__DATA__", blob))


def write_visual(run_id: int, out: str | Path | None = None, db_url: str | None = None) -> Path:
    path = Path(out) if out else REPO_ROOT / ".run" / "visual" / f"run{run_id}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_visual(run_id, db_url), encoding="utf-8")
    return path
