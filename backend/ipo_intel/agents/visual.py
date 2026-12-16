"""Visual run page: one self-contained HTML file showing everything a research run built, for people who cannot
open the platform's web terminal (e.g. the run happened in a cloud session).

What it shows, all read from the database (nothing is computed by an LLM here):
- the code-built verdict line (synthesis.verdict) with a probability meter and its basis;
- key issue figures; base-rate / forecast distribution and probability ladder; closest historical analogs;
- annual financials from the RHP (canonical line items, Rs crore); valuation ranges; axis ratings; red flags;
  subscription and GMP views when present;
- the agent workspace: every task with its role, model label, status, timing (a timeline) and findings count;
- the full 16-section report once it exists; the verdict line again as the page's last line.

It can be regenerated at any point of a run (a snapshot); a run that is still open says so at the top.
Charts are HTML rows with % widths (readable on phones, no scripts, no external assets except a web font).
Every value from the database or from worker output is HTML-escaped; report links keep only http(s) URLs.

CLI: python -m ipo_intel.agents.external visual <run_id> [--out PATH]
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from ..analytics.taxonomy import canonical_line_item, to_crore
from ..contracts import DISCLAIMER
from ..db import session_scope
from ..db.models import IPO, AgentEvent, AgentTask, Company, Report, ResearchRun
from .synthesis import verdict

REPO_ROOT = Path(__file__).resolve().parents[3]
TERMINAL_RUN = ("succeeded", "partial", "failed", "cancelled", "blocked")
STATUS_COLOR = {"succeeded": "ok", "running": "run", "failed": "bad", "stalled": "bad", "cancelled": "bad",
                "skipped": "warn", "blocked": "mute", "queued": "mute"}
AXES = [("business_quality", "Business quality"), ("valuation", "Valuation"),
        ("governance_forensics", "Governance & forensics"), ("listing_outlook", "Listing outlook"),
        ("post_listing_outlook", "Post-listing outlook"), ("summary", "Summary")]
FIN_SERIES = [("revenue_from_operations", "Revenue from operations"), ("pbt", "Profit before tax"),
              ("pat", "Profit after tax"), ("cfo", "Cash from operations")]


def e(x: Any) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def pct(x: float | None, digits: int = 0) -> str:
    return "n/a" if x is None else f"{x * 100:.{digits}f}%"


def num(x: float | None, digits: int = 1) -> str:
    return "n/a" if x is None else f"{x:,.{digits}f}"


def _out(t: AgentTask | None) -> dict:
    return ((t.envelope or {}).get("output") or {}) if t is not None and t.status == "succeeded" else {}


def _bar_rows(rows: list[dict], lo: float, hi: float, fmt) -> str:
    """rows: {label, value, cls, note}. Bars grow from zero (lo may be negative)."""
    span = (hi - lo) or 1.0
    zero = (0 - lo) / span * 100 if lo < 0 < hi else (0 if lo >= 0 else 100)
    out = []
    for r in rows:
        v = r.get("value")
        if v is None:
            bar = '<span class="na">not available</span>'
        else:
            a, b = sorted([(0 - lo) / span * 100 if lo < 0 else 0, (v - lo) / span * 100])
            a, b = max(0.0, min(100.0, a)), max(0.0, min(100.0, b))
            bar = (f'<span class="track"><span class="zero" style="left:{zero:.2f}%"></span>'
                   f'<span class="fill {e(r.get("cls", "mute"))}" style="left:{a:.2f}%;width:{max(b - a, 0.6):.2f}%">'
                   f'</span></span><span class="val">{e(fmt(v))}</span>')
        note = f'<span class="note">{e(r["note"])}</span>' if r.get("note") else ""
        out.append(f'<div class="brow"><span class="blab">{e(r["label"])}{note}</span>{bar}</div>')
    return "".join(out)


def _histogram(dist: list[dict], quant: dict) -> str:
    if not dist:
        return '<p class="na">No distribution stored.</p>'
    top = max((d.get("prob") or 0) for d in dist) or 1.0
    cols = []
    for d in dist:
        g, p = d.get("gain"), d.get("prob") or 0
        cls = "ok" if (g or 0) > 0 else "bad" if (g or 0) < 0 else "mute"
        cols.append(f'<div class="hcol" title="{e(pct(g))}: {e(pct(p, 1))}"><span class="hbar {cls}" '
                    f'style="height:{p / top * 100:.1f}%"></span><span class="hx">{e(pct(g))}</span></div>')
    q = " · ".join(f"{k} {pct(v)}" for k, v in (quant or {}).items() if v is not None)
    return f'<div class="hist">{"".join(cols)}</div><p class="small">Quantiles of listing-day open vs issue price: {e(q)}</p>'


def _fin_rows(lines: list[dict]) -> tuple[list[str], dict]:
    by: dict[str, dict[str, tuple[float, Any]]] = {}
    periods: list[str] = []
    for ln in lines:
        lab = ln.get("period_label") or ""
        if not lab.lower().startswith("fiscal"):
            continue
        key = canonical_line_item(ln.get("line_item"))
        if key not in dict(FIN_SERIES):
            continue
        v = to_crore(ln.get("value"), ln.get("unit"))
        if v is None:
            continue
        by.setdefault(key, {})[lab] = (v, ln.get("page"))
        if lab not in periods:
            periods.append(lab)
    periods.sort(key=lambda p: re.findall(r"\d{4}", p)[-1] if re.findall(r"\d{4}", p) else p)
    return periods, by


def _timeline(tasks: list[AgentTask], t0: datetime, now: datetime, events: dict[int, int]) -> str:
    ends = [t.finished_at or (now if t.status == "running" else t.started_at) for t in tasks if t.started_at]
    t_end = max([x for x in ends if x] + [t0])
    span = max((t_end - t0).total_seconds(), 1.0)
    rows = []
    for t in tasks:
        cls = STATUS_COLOR.get(t.status, "mute")
        model = t.model or ("code engine" if t.executor == "code" else "no worker yet")
        if t.started_at:
            a = (t.started_at - t0).total_seconds() / span * 100
            end = t.finished_at or (now if t.status == "running" else t.started_at)
            w = max((end - t.started_at).total_seconds() / span * 100, 0.8)
            dur = (end - t.started_at).total_seconds()
            bar = (f'<span class="track"><span class="fill {cls}" style="left:{min(a, 99.2):.2f}%;'
                   f'width:{min(w, 100 - min(a, 99.2)):.2f}%"></span></span>')
            when = f"{dur / 60:.1f} min" if dur >= 60 else f"{dur:.0f} s"
        else:
            bar = '<span class="track"></span>'
            when = "not started"
        why = f' · {e(t.error)}' if t.error and t.status != "succeeded" else ""
        nf = events.get(t.id, 0)
        rows.append(
            f'<div class="trow"><span class="tlab"><b>{e(t.key)}</b><span class="note">{e(t.role)} · {e(model)}</span>'
            f'</span>{bar}<span class="tmeta"><span class="chip {cls}">{e(t.status)}</span> {e(when)}'
            f'{f" · {nf} finding(s)" if nf else ""}{why}</span></div>')
    return (f'<div class="trow axisrow"><span></span><span class="axis"><span>run start</span>'
            f'<span>{e(f"{span / 60:.1f} min")}</span></span><span></span></div>' + "".join(rows))


def _safe_report_html(h: str) -> str:
    h = re.sub(r'href="(?!https?://)[^"]*"', 'href="#"', h or "")
    h = re.sub(r"<(/?)(script|iframe|object|embed|style)[^>]*>", "", h, flags=re.I)
    return re.sub(r"\son\w+=\"[^\"]*\"", "", h)


def build_visual(run_id: int, db_url: str | None = None) -> str:
    now = datetime.now(timezone.utc)
    with session_scope(db_url) as s:
        run = s.get(ResearchRun, run_id)
        if run is None:
            raise ValueError(f"run {run_id} not found")
        rows = s.execute(select(AgentTask).where(AgentTask.run_id == run_id).order_by(AgentTask.id)).scalars().all()
        ipo = s.get(IPO, run.ipo_id) if run.ipo_id else None
        company = s.get(Company, ipo.company_id).legal_name if ipo is not None else run.query
        rep = s.execute(select(Report).where(Report.run_id == run_id).order_by(Report.version.desc())).scalars().first()
        fcount = dict(s.execute(select(AgentEvent.task_id, func.count()).where(
            AgentEvent.run_id == run_id, AgentEvent.type == "finding.emitted").group_by(AgentEvent.task_id)).all())
        for x in rows:
            s.expunge(x)
        ipo_d = {c: getattr(ipo, c) for c in ("board", "status", "exchanges", "open_date", "close_date",
                                               "listing_date", "price_band_low", "price_band_high", "issue_price",
                                               "lot_size", "issue_size_cr", "fresh_issue_cr", "ofs_cr",
                                               "promoter_holding_pre", "promoter_holding_post")} if ipo else {}
        rep_html = rep.html if rep is not None else None
        rep_status = [(x.get("title"), x.get("status")) for x in (rep.sections or [])] if rep is not None else []
        run_status, run_mode, t0 = run.status, run.mode, run.created_at

    by_type = {t.task_type: t for t in rows}
    v = verdict(by_type)
    open_run = run_status not in TERMINAL_RUN
    counts: dict[str, int] = {}
    for t in rows:
        counts[t.status] = counts.get(t.status, 0) + 1

    # ---------------------------------------------------------------- hero
    p = v["p_open_above_issue"]
    meter = (f'<div class="meter"><span class="mfill" style="width:{p * 100:.1f}%"></span>'
             f'<span class="mmark" style="left:50%"></span></div>'
             f'<div class="mscale"><span>0%</span><span>50%</span><span>100%: chance the listing-day open is above '
             f'the issue price</span></div>') if p is not None else ""
    label = v["structure_label"] or "not rated"
    hero = (f'<section class="hero"><p class="kicker">Verdict{" so far (run still in progress)" if open_run else ""}'
            f'</p><p class="vline">{e(v["line"])}</p>{meter}'
            f'<p class="small">Structure rating: <span class="chip {"ok" if label == "strong" else "warn" if label == "adequate" else "bad" if label == "weak" else "mute"}">{e(label)}</span> '
            f'(rule-based summary of the axis ratings below). {e(v["basis"] or "")}</p></section>')

    # ---------------------------------------------------------------- key figures
    vo = _out(by_type.get("valuation")).get("valuation") or {}
    met = vo.get("metrics") or {}
    ra = (_out(by_type.get("ratios")).get("ratios") or {})
    figs = []
    if ipo_d.get("price_band_low") or ipo_d.get("price_band_high"):
        figs.append(("Price band", f"₹{num(ipo_d.get('price_band_low'), 0)}–{num(ipo_d.get('price_band_high'), 0)}"))
    if ipo_d.get("issue_size_cr"):
        figs.append(("Issue size", f"₹{num(ipo_d['issue_size_cr'], 0)} cr"))
    if ipo_d.get("ofs_cr") is not None and ipo_d.get("issue_size_cr"):
        figs.append(("Offer for sale", pct(ipo_d["ofs_cr"] / ipo_d["issue_size_cr"])))
    for k, lab in (("pe_low", "P/E (low)"), ("pe_high", "P/E (high)"), ("pb_high", "P/B (high)")):
        if (met.get(k) or {}).get("value") is not None:
            figs.append((lab, f"{num(met[k]['value'])}×"))
    for k, lab in (("roe", "ROE"), ("roce", "ROCE"), ("pat_cagr", "PAT CAGR")):
        if (ra.get(k) or {}).get("value") is not None:
            figs.append((lab, pct(ra[k]["value"], 1)))
    if ipo_d.get("open_date"):
        figs.append(("Bidding", f"{ipo_d['open_date']} to {ipo_d.get('close_date') or '?'}"))
    keyfig = "".join(f'<div class="fig"><span>{e(a)}</span><b>{e(b)}</b></div>' for a, b in figs)

    # ---------------------------------------------------------------- prediction
    preds = _out(by_type.get("prediction")).get("predictions") or {}
    st = v["stage"] or next((x for x in ("L", "B", "A") if preds.get(x)), None)
    pr = preds.get(st) or {}
    probs = pr.get("probabilities") or {}
    ladder = _bar_rows([{"label": lab, "value": probs.get(k), "cls": "bad" if k == "loss" else "ok"}
                        for k, lab in (("gain_gt_0", "Opens above issue"), ("gain_gt_10", "Gain > 10%"),
                                       ("gain_gt_20", "Gain > 20%"), ("gain_gt_30", "Gain > 30%"),
                                       ("loss", "Opens below issue"))], 0, 1, lambda x: pct(x)) if probs else \
        '<p class="na">No probabilities stored.</p>'
    pred_html = (f'<p class="small">Stage {e(st or "none")} · {e(pr.get("method") or "prediction task not run")}</p>'
                 + _histogram(pr.get("distribution") or [], pr.get("quantiles") or {}) + ladder
                 + "".join(f'<p class="warn-t">{e(w)}</p>' for w in (pr.get("warnings") or [])[:4]))

    an = _out(by_type.get("historical_analogs"))
    arows = [{"label": f'{a.get("company_name")} ({a.get("year")})', "value": a.get("listing_gain"),
              "cls": "ok" if (a.get("listing_gain") or 0) > 0 else "bad", "note": f'similarity {num(a.get("similarity"), 2)}'}
             for a in (an.get("analogs") or [])[:10]]
    if arows:
        lo = min(0.0, *(r["value"] or 0 for r in arows)); hi = max(0.01, *(r["value"] or 0 for r in arows))
        summ = an.get("summary") or {}
        analog_html = (f'<p class="small">{e(an.get("method") or "")}. Median open gain {e(pct(summ.get("median_listing_gain"), 1))}; '
                       f'{e(pct(summ.get("share_listed_above_issue")))} opened above issue.</p>'
                       + _bar_rows(arows, lo, hi, lambda x: pct(x, 1)))
    else:
        analog_html = '<p class="na">Historical analogs task did not run.</p>'

    # ---------------------------------------------------------------- financials
    periods, fin = _fin_rows(_out(by_type.get("financial_extract")).get("lines") or [])
    if periods and fin:
        blocks = []
        for key, lab in FIN_SERIES:
            ser = fin.get(key)
            if not ser:
                continue
            vals = [val for val, _ in ser.values()]
            lo, hi = min(0.0, *vals), max(0.01, *vals)          # each series on its own scale
            blocks.append(f'<h4>{e(lab)}</h4>' + _bar_rows(
                [{"label": pl.replace("Fiscal ended ", "FY "), "value": ser.get(pl, (None, None))[0],
                  "cls": "ok" if (ser.get(pl, (0, 0))[0] or 0) >= 0 else "bad",
                  "note": f'RHP p.{ser[pl][1]}' if pl in ser and ser[pl][1] else None} for pl in periods],
                lo, hi, lambda x: f"₹{x:,.0f} cr"))
        fin_html = '<p class="small">Annual figures extracted from the offer document (₹ crore), page-cited. Each line item has its own scale.</p>' + "".join(blocks)
    else:
        fin_html = '<p class="na">No annual financial lines were extracted.</p>'

    # ---------------------------------------------------------------- valuation
    vrows = []
    for base, lab in (("pe", "P/E"), ("pb", "P/B"), ("ev_ebitda", "EV/EBITDA"), ("ev_sales", "EV/Sales"), ("peg", "PEG")):
        lo_v, hi_v = (met.get(f"{base}_low") or {}).get("value"), (met.get(f"{base}_high") or {}).get("value")
        if lo_v is not None or hi_v is not None:
            vrows.append({"label": f"{lab} at price band", "value": hi_v if hi_v is not None else lo_v, "cls": "run",
                          "note": f"{num(lo_v)}× to {num(hi_v)}×"})
    peers = _out(by_type.get("valuation")).get("n_peers")
    if vrows:
        val_html = (_bar_rows(vrows, 0, max(r["value"] for r in vrows) * 1.1, lambda x: f"{x:,.1f}×")
                    + f'<p class="small">Peers with comparable multiples in the database: {e(peers if peers is not None else "n/a")}.</p>')
    else:
        val_html = '<p class="na">Valuation task did not produce multiples.</p>'

    # ---------------------------------------------------------------- axes and red flags
    axes = {a.get("axis"): a for a in _out(by_type.get("axis_assessment")).get("axes") or []}
    axis_rows = [{"label": lab, "value": (axes.get(k) or {}).get("score"),
                  "cls": {"strong": "ok", "adequate": "warn", "weak": "bad"}.get((axes.get(k) or {}).get("label"), "mute"),
                  "note": (axes.get(k) or {}).get("label") or "not rated"} for k, lab in AXES if k in axes]
    axes_html = (_bar_rows(axis_rows, 0, 1, lambda x: f"{x:.2f}") + '<p class="small">Scores are rule outputs '
                 '(strong ≥ 0.67, adequate ≥ 0.40), not probabilities. "not available" means too few checks could be '
                 'computed.</p>') if axis_rows else '<p class="na">Axis assessment did not run.</p>'
    rf = _out(by_type.get("red_flags"))
    flags = rf.get("flags") or []
    rf_html = ("".join(f'<div class="flag"><span class="chip {"bad" if f.get("severity") in ("critical", "concern") else "warn"}">'
                       f'{e(f.get("severity"))}</span> <b>{e(f.get("title"))}</b><br><span class="small">{e(f.get("detail"))}</span></div>'
                       for f in flags)
               + f'<p class="small">{len(flags)} triggered · {len(rf.get("passed") or [])} passed · '
                 f'{len(rf.get("not_evaluated") or [])} not evaluated (inputs missing).</p>') if rf else \
        '<p class="na">Red-flag rules did not run.</p>'

    # ---------------------------------------------------------------- demand and GMP
    sub = _out(by_type.get("subscription_demand"))
    latest = sub.get("latest") or {}
    if latest:
        srows = [{"label": c, "value": r.get("times_subscribed"), "cls": "ok", "note": "final" if r.get("is_final") else r.get("as_of")}
                 for c, r in latest.items()]
        sub_html = _bar_rows(srows, 0, max((r["value"] or 0) for r in srows) or 1, lambda x: f"{x:,.2f}×")
    else:
        t = by_type.get("subscription_demand")
        sub_html = f'<p class="na">Not available: {e(t.error if t is not None and t.error else "no subscription data recorded")}.</p>'
    g = _out(by_type.get("gmp_view"))
    if g:
        gmp_html = (f'<p><b>{e(g.get("label"))}</b>: grade {e(g.get("grade"))}, unofficial. Shown separately and '
                    f'never blended into the forecast.</p>')
    else:
        t = by_type.get("gmp_view")
        gmp_html = f'<p class="na">Not available: {e(t.error if t is not None and t.error else "no GMP quotes recorded")}.</p>'

    # ---------------------------------------------------------------- workspace
    vf = _out(by_type.get("verify"))
    ver = (f'{vf.get("quote_matched", 0)} quote(s) matched the RHP text · {vf.get("quote_mismatch", 0)} mismatched · '
           f'{len(vf.get("recomputed") or [])} calculation(s) recomputed · {len(vf.get("number_conflicts") or [])} '
           f'number conflict(s)') if vf else "verification has not run yet"
    status_chips = " ".join(f'<span class="chip {STATUS_COLOR.get(k, "mute")}">{e(k)} {n}</span>'
                            for k, n in sorted(counts.items()))
    work_html = (f'<p>{status_chips}</p><p class="small">Code tasks run instantly; tasks marked <i>claude-code-session</i> '
                 f'were worked by a Claude Code session, and the model label after the slash is reported by that '
                 f'worker. {e(ver)}.</p>' + _timeline(rows, t0, now, fcount))

    # ---------------------------------------------------------------- report
    if rep_html:
        sec = " ".join(f'<span class="chip {"ok" if s_ == "complete" else "warn" if s_ == "partial" else "mute"}">'
                       f'{e(ti)}</span>' for ti, s_ in rep_status)
        report_html = f'<p>{sec}</p><article class="report">{_safe_report_html(rep_html)}</article>'
    else:
        report_html = '<p class="na">The 16-section report is assembled when the run finishes.</p>'

    snap = now.strftime("%Y-%m-%d %H:%M UTC")
    state = (f"In progress: snapshot at {snap}. This page is republished as tasks finish."
             if open_run else f"Finished ({run_status}). Generated {snap}.")
    title = f"{company}: IPO research (run {run_id})"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="claude:search" content="An IPO research run page: the verdict with a probability meter, listing-day base rates and analogs, financials from the offer document, valuation, axis ratings, red flags, the agent workspace timeline and the full report. Dark plum report page with bar charts. Also called an IPO research dashboard or IPO report.">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@300;500&family=Inter:wght@400;600&display=swap">
<style>
:root{{color-scheme:dark;--bg:#1a0f1f;--ink:#fff;--soft:#d9cfe0;--dusk:#8f7aa8;--rose:#ff8fa3;--mint:#7ee0b5;--amber:#f0c36d;--line:#3a2742;--field:#24162b}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,system-ui,sans-serif;overflow-x:clip}}
main{{max-width:1240px;margin:0 auto;padding:clamp(18px,4vw,48px) clamp(16px,4vw,40px) 64px}}
h1{{font:300 clamp(30px,6vw,52px)/1.05 "Inter Tight",Inter,sans-serif;margin:0 0 8px}}
h2{{font:500 22px/1.2 "Inter Tight",Inter,sans-serif;margin:0 0 12px}}
h4{{margin:14px 0 6px;font-size:15px;color:var(--soft)}}
a{{color:var(--rose)}}
.state{{color:var(--soft);margin:0 0 22px}}
.hero{{background:var(--field);border:1px solid var(--line);border-radius:16px;padding:clamp(18px,3vw,32px);margin-bottom:22px}}
.kicker{{margin:0 0 6px;color:var(--dusk);font-size:14px}}
.vline{{font:300 clamp(22px,3.4vw,34px)/1.25 "Inter Tight",Inter,sans-serif;margin:0 0 18px}}
.meter{{position:relative;height:18px;border-radius:999px;background:#2f1f38;overflow:hidden}}
.mfill{{position:absolute;inset:0 auto 0 0;background:linear-gradient(90deg,var(--rose),var(--mint))}}
.mmark{{position:absolute;top:0;bottom:0;width:2px;background:var(--bg)}}
.mscale{{display:flex;justify-content:space-between;gap:8px;font-size:13px;color:var(--dusk);margin:6px 0 12px}}
.figs{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,150px),1fr));gap:10px;margin:0 0 26px}}
.fig{{background:var(--field);border:1px solid var(--line);border-radius:12px;padding:10px 14px}}
.fig span{{display:block;font-size:13px;color:var(--dusk)}}.fig b{{font-size:19px;font-weight:600}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,520px),1fr));gap:clamp(16px,3vw,28px)}}
section.card{{border-top:1px solid var(--line);padding-top:18px;margin-top:10px}}
.brow,.trow{{display:grid;grid-template-columns:minmax(0,38%) minmax(0,1fr) auto;gap:10px;align-items:center;margin:6px 0}}
.trow{{grid-template-columns:minmax(0,30%) minmax(0,1fr) minmax(0,32%)}}
.blab,.tlab{{font-size:14px;overflow-wrap:anywhere}}
.note{{display:block;font-size:12.5px;color:var(--dusk)}}
.track{{position:relative;height:14px;background:#2a1b31;border-radius:7px}}
.zero{{position:absolute;top:-3px;bottom:-3px;width:1px;background:var(--dusk)}}
.fill{{position:absolute;top:0;bottom:0;border-radius:7px}}
.ok{{background:var(--mint);color:#0d2a1f}}.bad{{background:var(--rose);color:#2a0d16}}.warn{{background:var(--amber);color:#2a1d05}}
.run{{background:#9fb4ff;color:#101a3a}}.mute{{background:var(--dusk);color:#1a0f1f}}
.val{{font-size:13.5px;font-variant-numeric:tabular-nums;white-space:nowrap}}
.tmeta{{font-size:13px;color:var(--soft);overflow-wrap:anywhere}}
.chip{{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12.5px;font-weight:600;margin:2px 2px 2px 0}}
.axis{{display:flex;justify-content:space-between;font-size:12.5px;color:var(--dusk)}}
.hist{{display:flex;align-items:flex-end;gap:3px;height:150px;margin:10px 0 4px;padding-bottom:22px;position:relative}}
.hcol{{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;position:relative}}
.hbar{{width:100%;border-radius:4px 4px 0 0;display:block}}
.hx{{position:absolute;bottom:-20px;font-size:10.5px;color:var(--dusk);white-space:nowrap}}
.hcol:nth-child(even) .hx{{visibility:hidden}}
.flag{{margin:8px 0}}
.small{{font-size:13.5px;color:var(--soft)}}.na{{color:var(--dusk);font-size:14px}}.warn-t{{color:var(--amber);font-size:13.5px;margin:4px 0}}
.report{{background:var(--field);border:1px solid var(--line);border-radius:14px;padding:clamp(14px,3vw,28px);overflow-wrap:break-word}}
.report table{{border-collapse:collapse;font-size:13.5px;display:block;overflow-x:auto;max-width:100%}}
.report td,.report th{{border:1px solid var(--line);padding:4px 8px;vertical-align:top}}
.report h1{{font-size:28px}}.report h2{{margin-top:28px}}
.last{{margin-top:28px;font:500 clamp(18px,2.6vw,24px)/1.35 "Inter Tight",Inter,sans-serif}}
@media(max-width:600px){{.brow{{grid-template-columns:1fr auto}}.brow .track{{grid-column:1/-1;grid-row:2}}
.trow{{grid-template-columns:1fr}}.axisrow{{display:none}}}}
</style></head><body><main>
<h1>{e(company)}</h1>
<p class="state">IPO research · run {run_id} · mode {e(run_mode)} · {e(state)}</p>
{hero}
<div class="figs">{keyfig}</div>
<div class="grid">
<section class="card"><h2>How IPOs like this opened</h2>{pred_html}</section>
<section class="card"><h2>Closest historical analogs</h2>{analog_html}</section>
<section class="card"><h2>Financials from the offer document</h2>{fin_html}</section>
<section class="card"><h2>Valuation at the price band</h2>{val_html}</section>
<section class="card"><h2>Axis ratings</h2>{axes_html}</section>
<section class="card"><h2>Red flags (rule engine)</h2>{rf_html}</section>
<section class="card"><h2>Subscription demand</h2>{sub_html}</section>
<section class="card"><h2>Grey-market view (unofficial)</h2>{gmp_html}</section>
</div>
<section class="card"><h2>Agent workspace: every task in this run</h2>{work_html}</section>
<section class="card"><h2>Full report</h2>{report_html}</section>
<p class="small">{e(DISCLAIMER)}</p>
<p class="last">{e(v["line"])}</p>
</main></body></html>
"""


def write_visual(run_id: int, out: str | Path | None = None, db_url: str | None = None) -> Path:
    path = Path(out) if out else REPO_ROOT / ".run" / "visual" / f"run{run_id}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_visual(run_id, db_url), encoding="utf-8")
    return path
