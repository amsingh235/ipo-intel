"""Cross-run ranking: a code-based research score per IPO and one compact interactive comparison page.

Reads only stored task outputs (the same ones agents/visual.py and synthesis.verdict() use). Nothing is computed by
an LLM; stored text (axis rationales, flag titles, finding claims) is copied, never rewritten. A missing value is
None / "n/a".

Research score (transparent, rule-based; not a recommendation):
  base      = mean of the scored axes among business_quality, governance_forensics, valuation, listing_outlook.
              Axes marked insufficient (or with no score) are skipped. No scored axis -> base None -> "unranked".
  penalties = 0.05 per rule-engine red flag of severity "concern" or "critical"
            + 0.02 per verified high-materiality LLM red-flag finding (type == "red_flag", materiality == "high",
              at least one evidence item verified "quote_matched" or "recomputed"), this part capped at 0.20.
  score     = clamp(base - penalties, 0, 1)
  axes_scored = number of axes behind base (a score from 1 axis is weaker evidence than one from 3).
Like-for-like: common_axes = axes rated for EVERY ranked run (runs with at least one rated axis). score_common = mean of
the common axes minus the same penalties; the order uses score_common. score_all (the mean of whatever axes each run
has) is kept as a secondary figure. If no axis is common to all runs, score_common falls back to score_all.
Order: ranked IPOs by score_common descending (ties: higher P(open above issue), then lower P/E), then unranked IPOs.

CLI: python -m ipo_intel.agents.external rank <run_id> [<run_id> ...] [--link RUN=URL ...] [--compare RUN,RUN] [--out PATH]
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..contracts import DISCLAIMER
from ..db import session_scope
from ..db.models import IPO, AgentTask, Company, ResearchRun
from .synthesis import SME_NA, verdict
from .visual import REPO_ROOT, e

SCORED_AXES = (("business_quality", "Business quality"), ("governance_forensics", "Governance & forensics"),
               ("valuation", "Valuation"), ("listing_outlook", "Listing outlook"))
PENALTY_FLAG = 0.05
PENALTY_FINDING = 0.02
PENALTY_FINDING_CAP = 0.20
VERIFIED = ("quote_matched", "recomputed")
FORMULA = ("Base = mean of the areas rated for every IPO in this list, among business quality, governance & "
           "forensics, valuation and listing outlook (areas without enough evidence are skipped; with none rated the "
           "IPO is unranked and listed last). Each IPO's own all-areas score is shown as a secondary figure. "
           "Penalties: 0.05 per rule-engine red flag of severity concern or critical, plus 0.02 per verified "
           "high-materiality red-flag finding from the research agents (this part capped at 0.20). "
           "Score = base minus penalties, kept between 0 and 1. Ties go to the higher chance of opening above issue "
           "price, then the lower P/E.")


def _out(t: Any) -> dict:
    return ((t.envelope or {}).get("output") or {}) if t is not None and t.status == "succeeded" else {}


def _val(d: dict | None, k: str) -> float | None:
    x = (d or {}).get(k)
    return x.get("value") if isinstance(x, dict) else None


def _d(x: Any) -> str | None:
    return x.isoformat() if isinstance(x, (date, datetime)) else (str(x) if x else None)


def _verified_findings(tasks: dict[str, Any], all_tasks: list[Any] | None = None) -> list[dict]:
    out = []
    for t in (all_tasks if all_tasks is not None else tasks.values()):
        if t is None or t.status != "succeeded" or getattr(t, "executor", "llm") == "code":
            continue
        for f in (t.envelope or {}).get("findings") or []:
            if f.get("type") == "red_flag" and f.get("materiality") == "high" and any(
                    (ev or {}).get("verification") in VERIFIED for ev in f.get("evidence") or []):
                out.append(f)
    return out


def score_tasks(tasks: dict[str, Any], all_tasks: list[Any] | None = None) -> dict:
    """The research score and its inputs from one run's tasks (by task_type; `all_tasks` = every task, for findings)."""
    axes = {a.get("axis"): a for a in _out(tasks.get("axis_assessment")).get("axes") or []}
    scored = [(k, axes[k]) for k, _ in SCORED_AXES
              if k in axes and not axes[k].get("insufficient") and axes[k].get("score") is not None]
    base = sum(a["score"] for _, a in scored) / len(scored) if scored else None
    flags = _out(tasks.get("red_flags")).get("flags") or []
    sev: dict[str, int] = {}
    for f in flags:
        sev[f.get("severity") or "n/a"] = sev.get(f.get("severity") or "n/a", 0) + 1
    n_rule = sum(1 for f in flags if f.get("severity") in ("concern", "critical"))
    vf = _verified_findings(tasks, all_tasks)
    pen_rule = PENALTY_FLAG * n_rule
    pen_find = min(PENALTY_FINDING * len(vf), PENALTY_FINDING_CAP)
    score = None if base is None else max(0.0, min(1.0, base - pen_rule - pen_find))
    why_up = None
    if scored:
        k, a = max(scored, key=lambda x: x[1]["score"])
        why_up = {"axis": dict(SCORED_AXES)[k], "text": a.get("rationale")}
    why_down = None
    if flags:
        top = sorted(flags, key=lambda f: {"critical": 0, "concern": 1}.get(f.get("severity"), 2))[0]
        why_down = {"source": "rule-engine red flag", "text": top.get("title")}
    elif vf:
        why_down = {"source": "verified finding", "text": vf[0].get("claim")}
    return {"base": base, "score": score, "axes_scored": len(scored), "n_rule_flags": n_rule,
            "n_verified_findings": len(vf), "penalty_rules": round(pen_rule, 4), "penalty_findings": round(pen_find, 4),
            "flag_counts": sev, "why_up": why_up, "why_down": why_down,
            "top_finding": (vf[0].get("claim") if vf else None),
            "axes": [{"key": k, "label": lab, "score": (axes.get(k) or {}).get("score"),
                      "rated": k in dict(scored),
                      "tag": (axes.get(k) or {}).get("label") or "not rated"} for k, lab in SCORED_AXES]}


def _s(x: dict) -> float | None:
    return x["score_common"] if "score_common" in x else x.get("score")


def order(items: list[dict]) -> list[dict]:
    """Ranked by score_common (else score) desc (ties: higher p_open_above_issue, lower P/E), unranked last; sets `rank`."""
    ranked = [x for x in items if _s(x) is not None]
    unranked = [x for x in items if _s(x) is None]
    ranked.sort(key=lambda x: (-round(_s(x), 6), -(x.get("p_open_above_issue") if x.get("p_open_above_issue")
                                                           is not None else -1.0),
                               x["pe_high"] if x.get("pe_high") is not None else float("inf")))
    for i, x in enumerate(ranked, 1):
        x["rank"] = i
    for x in unranked:
        x["rank"] = None
    return ranked + unranked


def apply_common(items: list[dict]) -> list[str]:
    """Set score_all (the old score), score_common, common_axes on every item; `score` becomes score_common."""
    rated = [x for x in items if any(a.get("rated") for a in x.get("axes") or [])]
    common = [k for k, _ in SCORED_AXES if rated and all(
        any(a["key"] == k and a.get("rated") for a in x["axes"]) for x in rated)]
    for x in items:
        x["score_all"] = x.get("score")
        x["common_fallback"] = bool(rated) and not common
        if x.get("score") is None:
            x["score_common"] = None
        elif not common:
            x["score_common"] = x["score_all"]
        else:
            vals = [a["score"] for a in x["axes"] if a["key"] in common]
            x["score_common"] = max(0.0, min(1.0, sum(vals) / len(vals) - x["penalty_rules"] - x["penalty_findings"]))
        x["common_axes"] = list(common)
        x["score"] = x["score_common"]
    return common


def _analogs(tasks: dict[str, Any]) -> dict:
    t = tasks.get("historical_analogs")
    if t is not None and t.status == "succeeded":
        sm = _out(t).get("summary") or {}
        return {"available": True, "n": sm.get("n"), "share_above": sm.get("share_listed_above_issue"),
                "median_gain": sm.get("median_listing_gain"), "reason": None}
    reason = None
    if t is not None:
        reason = getattr(t, "error", None) or (t.envelope or {}).get("skip_reason") or f"task {t.status}"
    return {"available": False, "n": None, "share_above": None, "median_gain": None,
            "reason": reason or "analog task not run"}


def _track(tasks: dict[str, Any]) -> dict | None:
    a = ((_out(tasks.get("prediction")).get("predictions") or {}).get("A") or {}).get("track_record")
    if not a:
        return None
    g = a.get("model_gate") or {}
    return {"period": a.get("period"), "n_history": a.get("n_history"), "gate_rule": g.get("rule"),
            "gate_passed": g.get("passed")}


def summarise(run_id: int, company: str, ipo_d: dict, tasks: dict[str, Any], all_tasks: list[Any] | None = None) -> dict:
    v = verdict(tasks)
    sc = score_tasks(tasks, all_tasks)
    met = _out(tasks.get("valuation")).get("valuation", {}).get("metrics") or {}
    ra = _out(tasks.get("ratios")).get("ratios") or {}
    axes = {a.get("axis"): a for a in _out(tasks.get("axis_assessment")).get("axes") or []}
    return {
        "run_id": run_id, "company": company, "open_date": _d(ipo_d.get("open_date")),
        "close_date": _d(ipo_d.get("close_date")), "listing_date": _d(ipo_d.get("listing_date")),
        "price_band_low": ipo_d.get("price_band_low"), "price_band_high": ipo_d.get("price_band_high"),
        "line": v["line"], "p_open_above_issue": v["p_open_above_issue"], "gain_median": v["gain_median"],
        "gain_lo": v["gain_lo"], "gain_hi": v["gain_hi"], "gain_kind": v["gain_kind"], "prospect": v["prospect"],
        "structure_label": v["structure_label"], "stage": v["stage"], "out_of_domain": v["out_of_domain"],
        **sc,
        "business_quality_label": (axes.get("business_quality") or {}).get("label"),
        "summary_label": (axes.get("summary") or {}).get("label"),
        "analogs": _analogs(tasks), "track": None if v["out_of_domain"] else _track(tasks),
        "issue_size_cr": ipo_d.get("issue_size_cr"), "ofs_fraction": ipo_d.get("ofs_fraction"),
        "roe": _val(ra, "roe"), "roce": _val(ra, "roce"),
        "governance_label": (axes.get("governance_forensics") or {}).get("label"),
        "pe_high": _val(met, "pe_high"), "market_cap_high_cr": _val(met, "market_cap_high_cr"),
        "revenue_cagr": _val(ra, "revenue_cagr"), "pat_margin": _val(ra, "pat_margin"),
        "cfo_to_ebitda_3y": _val(ra, "cfo_to_ebitda_3y"), "link": None}


def rank_runs(run_ids: list[int], db_url: str | None = None) -> dict:
    items = []
    for rid in run_ids:
        with session_scope(db_url) as s:
            run = s.get(ResearchRun, rid)
            if run is None:
                raise ValueError(f"run {rid} not found")
            rows = s.execute(select(AgentTask).where(AgentTask.run_id == rid).order_by(AgentTask.id)).scalars().all()
            ipo = s.get(IPO, run.ipo_id) if run.ipo_id else None
            company = s.get(Company, ipo.company_id).legal_name if ipo is not None else run.query
            for x in rows:
                s.expunge(x)
            ipo_d = {c: getattr(ipo, c, None) for c in ("open_date", "close_date", "listing_date", "price_band_low",
                                                        "price_band_high", "issue_size_cr", "ofs_fraction")} if ipo else {}
        items.append(summarise(rid, company, ipo_d, {t.task_type: t for t in rows}, list(rows)))
    common = apply_common(items)
    return {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "formula": FORMULA,
            "common_axes": common, "common_labels": [dict(SCORED_AXES)[k].lower() for k in common],
            "items": order(items)}


def _f(x: Any, fmt: str) -> str:
    return "n/a" if x is None else fmt.format(x)


def compare_table(items: list[dict], ids: list[int]) -> dict:
    """Side-by-side rows for the given run ids, every value formatted from stored outputs ("n/a" when missing)."""
    by = {x["run_id"]: x for x in items}
    miss = [i for i in ids if i not in by]
    if miss:
        raise ValueError(f"--compare runs not in the ranked list: {miss}")
    xs = [by[i] for i in ids]

    def row(label, fn):
        return {"label": label, "values": [fn(x) for x in xs]}

    def band(x):
        lo, hi = x.get("price_band_low"), x.get("price_band_high")
        return "n/a" if lo is None and hi is None else f"₹{_f(lo, '{:.0f}').replace('n/a', '?')}–₹{_f(hi, '{:.0f}').replace('n/a', '?')}"

    def finding(x):
        t = x.get("top_finding")
        return t if t else "n/a"

    def pr(x):
        if x.get("out_of_domain") == "sme":
            return SME_NA
        return "n/a" if x.get("p_open_above_issue") is None else f"{x['p_open_above_issue']:.0%} (stage {x.get('stage') or '?'}" + (
            ", base rate)" if x.get("stage") == "A" else ")")

    a = lambda x: x.get("analogs") or {}  # noqa: E731
    rows = [
        row("Apply by", lambda x: x.get("close_date") or "n/a"),
        row("Price band", band),
        row("Issue size", lambda x: _f(x.get("issue_size_cr"), "₹{:,.0f} cr")),
        row("OFS share of issue", lambda x: _f(x.get("ofs_fraction"), "{:.0%}")),
        row("Revenue CAGR", lambda x: _f(x.get("revenue_cagr"), "{:.1%}")),
        row("PAT margin", lambda x: _f(x.get("pat_margin"), "{:.1%}")),
        row("ROE", lambda x: _f(x.get("roe"), "{:.1%}")),
        row("ROCE", lambda x: _f(x.get("roce"), "{:.1%}")),
        row("CFO/EBITDA (3y)", lambda x: _f(x.get("cfo_to_ebitda_3y"), "{:.2f}")),
        row("P/E at upper band", lambda x: _f(x.get("pe_high"), "{:.1f}×")),
        row("Business quality", lambda x: x.get("business_quality_label") or "n/a"),
        row("Governance", lambda x: x.get("governance_label") or "n/a"),
        row("Rule-engine flags (concern/critical)", lambda x: str(x.get("n_rule_flags", "n/a"))),
        row("Verified high-materiality findings", lambda x: str(x.get("n_verified_findings", "n/a"))),
        row("Top verified finding", finding),
        row("P(opens above issue)", pr),
        row("Analogs: share above issue", lambda x: _f(a(x).get("share_above"), "{:.0%}")),
        row("Analogs: median gain", lambda x: _f(a(x).get("median_gain"), "{:+.1%}")),
        row("Score (like-for-like)", lambda x: _f(x.get("score_common"), "{:.2f}")),
    ]
    return {"columns": [{"run_id": x["run_id"], "company": x["company"]} for x in xs], "rows": rows,
            "note": "Analog figures describe the 10 closest past IPOs; P(open above issue) at stage A is a base rate."}


# ---------------------------------------------------------------------------------------------- page
CSS = """
:root{color-scheme:dark;--bg:#1a0f1f;--ink:#fff;--soft:#d9cfe0;--dusk:#8f7aa8;--rose:#ff8fa3;--mint:#7ee0b5;--amber:#f0c36d;--line:#3a2742;--field:#24162b}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Inter,system-ui,sans-serif;overflow-x:clip}
main{max-width:980px;margin:0 auto;padding:clamp(14px,3vw,32px) clamp(14px,4vw,32px) 48px}
h1{font:300 clamp(28px,6vw,44px)/1.05 "Inter Tight",Inter,sans-serif;margin:0 0 4px}
h2{font:500 20px/1.2 "Inter Tight",Inter,sans-serif;margin:26px 0 10px}
a{color:var(--rose)}button{font:inherit;color:inherit}
:focus-visible{outline:3px solid var(--rose);outline-offset:2px}
.sub{color:var(--dusk);font-size:13.5px;margin:0 0 4px}.lede{color:var(--soft);margin:6px 0 16px}
.card{background:var(--field);border:1px solid var(--line);border-radius:16px;margin:0 0 12px;overflow:hidden}
.head{display:block;width:100%;text-align:left;background:none;border:0;padding:14px 16px;cursor:pointer}
.top{display:flex;gap:12px;align-items:baseline}
.rk{font:300 34px/1 "Inter Tight",Inter,sans-serif;color:var(--rose);flex:0 0 auto}
.nm{font:500 19px/1.25 "Inter Tight",Inter,sans-serif;overflow-wrap:anywhere}
.meta{color:var(--soft);font-size:13.5px;margin:2px 0 8px}
.sbar{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px;align-items:center}
.track{position:relative;height:14px;background:#2a1b31;border-radius:7px}
.fill{position:absolute;left:0;top:0;bottom:0;border-radius:7px;background:var(--mint)}
.fill.p{background:#9fb4ff}.fill.warn{background:var(--amber)}.fill.bad{background:var(--rose)}
.val{font-size:14px;font-variant-numeric:tabular-nums;white-space:nowrap}
.note{font-size:12.5px;color:var(--dusk);margin:3px 0 0}
.tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin:10px 0}
.tile{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:8px 10px}
.tile .k{display:block;font-size:12px;color:var(--dusk)}.tile .b{display:block;font-size:19px;font-weight:600;overflow-wrap:anywhere}
.tile .s{display:block;font-size:12px;color:var(--soft)}
.vl{font-size:12.5px;color:var(--dusk);margin:6px 0}
.why{font-size:13.5px;margin:6px 0;color:var(--soft)}.why b{color:var(--ink)}
.more{display:block;font-size:12.5px;color:var(--rose);margin-top:6px}
.body{padding:0 16px 14px;border-top:1px solid var(--line)}
.body[hidden]{display:none}
.brow{display:grid;grid-template-columns:minmax(0,34%) minmax(0,1fr) auto;gap:10px;align-items:center;margin:7px 0}
.blab{font-size:14px}.chip{display:inline-block;border-radius:999px;padding:1px 10px;font-size:13px;font-weight:600;margin:2px 4px 2px 0;background:var(--dusk);color:#1a0f1f}
.chip.bad{background:var(--rose);color:#2a0d16}.chip.warn{background:var(--amber);color:#2a1d05}
.open{display:inline-block;margin:6px 16px 14px;font-weight:600}
details.how{border:1px solid var(--line);border-radius:14px;padding:10px 16px;margin:20px 0 0;background:var(--field)}
details.how summary{cursor:pointer;font-weight:600}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid var(--line);border-radius:14px;background:var(--field)}
table.cmp{border-collapse:collapse;min-width:640px;width:100%;font-size:13.5px}
.cmp th,.cmp td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.cmp th{color:var(--soft);font-weight:600}.cmp thead th{position:sticky;top:0}.cmp tbody th{color:var(--dusk);font-weight:400;min-width:150px}
.cmp td{min-width:150px;font-variant-numeric:tabular-nums}
.why2{border:1px solid var(--line);border-radius:14px;padding:12px 16px;margin:0 0 16px;background:var(--field)}
.why2 h3{font:500 16px/1.3 "Inter Tight",Inter,sans-serif;margin:0 0 6px}.why2 p{margin:6px 0;font-size:14px;color:var(--soft)}
.disc{font-size:12px;color:var(--dusk);margin:28px 0 0}
@media(max-width:520px){.tiles{grid-template-columns:1fr 1fr}.brow{grid-template-columns:1fr auto}.brow .track{grid-column:1/-1;grid-row:2}}
@media(prefers-reduced-motion:no-preference){.fill{transition:width .25s}}
"""

JS = r"""{
const D=JSON.parse(document.getElementById('data').textContent);
const $=id=>document.getElementById(id);
const h=(t,c,x)=>{const n=document.createElement(t);if(c)n.className=c;if(x!=null)n.textContent=x;return n};
const pc=x=>x==null?'n/a':(x*100).toFixed(0)+'%';
const sp=x=>x==null?'n/a':(x>=0?'+':'−')+Math.abs(x*100).toFixed(0)+'%';
const sc=x=>x==null?'n/a':x.toFixed(2);
const na=(x,v)=>x.out_of_domain==='sme'?'n/a (SME: out of model domain)':v;
const bar=(w,cls)=>{const t=h('span','track'),f=h('span','fill '+(cls||''));f.style.width=Math.max(0,Math.min(100,w*100)).toFixed(1)+'%';t.append(f);return t};
const tile=(k,b,s)=>{const d=h('div','tile');d.append(h('span','k',k),h('span','b',b),h('span','s',s||''));return d};
const band=x=>(x.price_band_low==null&&x.price_band_high==null)?'price band n/a':'₹'+(x.price_band_low==null?'?':Math.round(x.price_band_low))+'–'+(x.price_band_high==null?'?':Math.round(x.price_band_high));
const cut=(s,n)=>s&&s.length>n?s.slice(0,n-1).trimEnd()+'…':s;
const list=$('list');
D.items.forEach((x,i)=>{
  const card=h('article','card'),head=h('button','head'),body=h('div','body');body.hidden=true;body.id='b'+i;
  head.setAttribute('aria-expanded','false');head.setAttribute('aria-controls',body.id);
  const top=h('div','top');top.append(h('span','rk',x.rank==null?'–':String(x.rank)),h('span','nm',x.company));
  head.append(top,h('div','meta','Apply by '+(x.close_date_text||'n/a')+' · '+band(x)));
  const sb=h('div','sbar');
  sb.append(bar(x.score||0,x.score==null?'bad':''),h('span','val',x.score==null?'unranked':'score '+sc(x.score)));
  head.append(sb,h('div','note',x.score==null?'No rated area has enough evidence yet.':'compared on '+(D.common_labels.length?D.common_labels.join(', '):'all rated areas')+(x.score_all!=null?' · all-areas score '+sc(x.score_all)+' from '+x.axes_scored+' of 4 areas':'')));
  const t=h('div','tiles');
  t.append(tile('Opens above issue',na(x,pc(x.p_open_above_issue)),x.stage?'stage '+x.stage+(x.stage==='A'?' base rate':' model'):''),
    tile('Listing gain',na(x,sp(x.gain_median)),x.gain_kind==='base_rate'?'typical for comparable IPOs':x.gain_kind==='forecast'?'expected':''),
    tile('Business quality',x.business_quality_label||'n/a',''));
  const an=x.analogs||{};
  t.append(tile('10 closest past IPOs',an.available?pc(an.share_above)+' above issue':'not available',an.available?'median gain '+sp(an.median_gain)+' · n='+an.n:(an.reason||'')));
  head.append(t,h('div','vl',x.line),h('div','note','Closest-past-IPO figures are descriptive, not a calibrated forecast.'));
  if(x.why_up)head.append(h('div','why',''));
  if(x.why_up){const w=head.lastChild;w.append(h('b',null,'Strongest area ('+x.why_up.axis+'): '),document.createTextNode(cut(x.why_up.text,170)||'n/a'))}
  if(x.why_down){const w=h('div','why');w.append(h('b',null,'Main concern ('+x.why_down.source+'): '),document.createTextNode(cut(x.why_down.text,170)||'n/a'));head.append(w)}
  head.append(h('span','more','Tap for axis scores and red flags'));
  body.append(h('p','note','Rated areas (0 to 1):'));
  for(const a of x.axes){const r=h('div','brow');r.append(h('span','blab',a.label));
    if(a.score==null){r.append(h('span','note','not rated: '+a.tag))}else{r.append(bar(a.score),h('span','val',sc(a.score)+' · '+a.tag+(D.common_axes.includes(a.key)?'':' (shown, not used for order)')))}body.append(r)}
  const fc=h('p','why');fc.append(h('b',null,'Red flags: '));
  const keys=Object.keys(x.flag_counts);if(!keys.length)fc.append(document.createTextNode('none triggered'));
  for(const k of keys)fc.append(h('span','chip '+(k==='critical'||k==='concern'?'bad':'warn'),x.flag_counts[k]+' '+k));
  body.append(fc,h('p','note','Verified high-materiality findings from the research agents: '+x.n_verified_findings+'. Penalty applied: '+(x.penalty_rules+x.penalty_findings).toFixed(2)+' (rules '+x.penalty_rules.toFixed(2)+', findings '+x.penalty_findings.toFixed(2)+').'));
  const fig=[];if(x.pe_high!=null)fig.push('P/E (high) '+x.pe_high.toFixed(1)+'×');if(x.market_cap_high_cr!=null)fig.push('market cap (high) ₹'+Math.round(x.market_cap_high_cr).toLocaleString('en-IN')+' cr');
  if(x.revenue_cagr!=null)fig.push('revenue CAGR '+(x.revenue_cagr*100).toFixed(1)+'%');if(x.pat_margin!=null)fig.push('PAT margin '+(x.pat_margin*100).toFixed(1)+'%');if(x.cfo_to_ebitda_3y!=null)fig.push('CFO/EBITDA 3y '+x.cfo_to_ebitda_3y.toFixed(2));
  body.append(h('p','note',fig.length?fig.join(' · '):'No valuation or ratio figures computed.'));
  head.addEventListener('click',()=>{const o=head.getAttribute('aria-expanded')==='true';head.setAttribute('aria-expanded',String(!o));body.hidden=o});
  card.append(head,body);
  if(typeof x.link==='string'&&x.link.startsWith('https://')){const a=h('a','open','Open full research');a.href=x.link;a.rel='noopener noreferrer';card.append(a)}
  list.append(card)});
const tr=(D.items.find(x=>x.track&&x.track.gate_rule)||{}).track;
if(tr){const w=$('why');w.hidden=false;
  w.append(h('h3',null,'Why is it the same % for every IPO?'),
    h('p',null,'Before final subscription the chance shown is the base rate of the last '+tr.n_history+' mainboard IPOs ('+tr.period+'), so every IPO gets the same figure.'),
    h('p',null,'The IPO-specific model is withheld because it failed its gate (passed = '+String(tr.gate_passed)+'): '+tr.gate_rule),
    h('p',null,'This becomes IPO-specific (stage B) once final subscription figures are recorded after bidding closes.'))}
const cp=D.compare;
if(cp){const w=$('cmp');w.hidden=false;w.append(h('h2',null,'Head-to-head'));
  const sc2=h('div','scroll');sc2.tabIndex=0;sc2.setAttribute('role','region');sc2.setAttribute('aria-label','Head-to-head comparison table');
  const tb=h('table','cmp'),th=h('thead'),hr=h('tr');hr.append(h('th',null,''));for(const c of cp.columns)hr.append(h('th',null,c.company));th.append(hr);
  const bd=h('tbody');for(const r of cp.rows){const tr2=h('tr');tr2.append(h('th',null,r.label));for(const v of r.values)tr2.append(h('td',null,v));bd.append(tr2)}
  tb.append(th,bd);sc2.append(tb);w.append(sc2,h('p','note',cp.note))}
const ch=$('chart');
for(const x of D.items){
  const g=h('div');g.append(h('div','blab',x.company));
  const r1=h('div','brow');r1.append(h('span','note','Research score'),bar(x.score||0,x.score==null?'bad':''),h('span','val',x.score==null?'unranked':sc(x.score)+(x.score_all!=null&&x.score_all!==x.score?' (all-areas '+sc(x.score_all)+')':'')));
  const r2=h('div','brow');r2.append(h('span','note','Opens above issue'),bar(x.p_open_above_issue||0,'p'),h('span','val',na(x,pc(x.p_open_above_issue))));
  g.append(r1,r2);ch.append(g)}
}"""

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Upcoming IPOs: research ranking</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@300;500&family=Inter:wght@400;600&display=swap">
<style>__CSS__</style></head><body><main>
<h1>Upcoming IPOs: research ranking</h1>
<p class="sub">Generated __GEN__</p>
<p class="lede">A research ranking from the platform's rule scores, not a recommendation.</p>
<p class="lede">__COMMON__</p>
<div id="why" class="why2" hidden></div>
<div id="list"></div>
<section id="cmp" hidden></section>
<h2>Comparison</h2>
<div id="chart"></div>
<details class="how"><summary>How the ranking works</summary><p>__FORMULA__</p>
<p class="note">The all-areas score (each IPO's own rated areas) is shown as a secondary figure; a score from 1 area is weaker evidence than one from 3 or 4. Chance of opening above issue price comes from the prediction service (stage A is a base rate, not a forecast for the IPO).</p></details>
<p class="disc">__DISCLAIMER__</p>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>__JS__</script>
</body></html>
"""


def _clean_link(u: str | None) -> str | None:
    return u if isinstance(u, str) and u.startswith("https://") else None


def build_rank_page(run_ids: list[int], links: dict[int, str] | None = None, db_url: str | None = None,
                    compare: list[int] | None = None) -> str:
    res = rank_runs(run_ids, db_url)
    for x in res["items"]:
        x["link"] = _clean_link((links or {}).get(x["run_id"]))
        cd = x.get("close_date")
        x["close_date_text"] = datetime.strptime(cd, "%Y-%m-%d").strftime("%d %b %Y") if cd else None
    cmp = compare_table(res["items"], compare) if compare else None
    blob = json.dumps({"items": res["items"], "common_axes": res.get("common_axes", []),
                       "common_labels": res.get("common_labels", []), "compare": cmp},
                      ensure_ascii=False, default=str).replace("<", "\\u003c")
    labs = res.get("common_labels") or []
    common_txt = ("Scores compare only the areas rated for every IPO here (" + (", ".join(labs) if labs else "none in common; "
                  "each IPO's own rated areas are used") + "); other rated areas are shown but not used for the order.")
    page = PAGE
    for k, v in {"__GEN__": res["generated"], "__COMMON__": common_txt, "__FORMULA__": res["formula"], "__DISCLAIMER__": DISCLAIMER}.items():
        page = page.replace(k, e(v))
    return page.replace("__CSS__", CSS).replace("__JS__", JS).replace("__DATA__", blob)


def write_rank(run_ids: list[int], out: str | Path | None = None, links: dict[int, str] | None = None,
               db_url: str | None = None, compare: list[int] | None = None) -> Path:
    path = Path(out) if out else REPO_ROOT / ".run" / "visual" / ("rank-" + "-".join(map(str, run_ids)) + ".html")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_rank_page(run_ids, links, db_url, compare), encoding="utf-8")
    return path


def table(res: dict) -> str:
    rows = [("rank", "company", "score_common", "score_all", "axes", "P(open+)", "gain", "apply by")]
    for x in res["items"]:
        g = x["gain_median"]
        na = SME_NA if x.get("out_of_domain") == "sme" else "n/a"
        sa = x.get("score_all")
        rows.append((str(x["rank"] or "-"), x["company"], "unranked" if x["score"] is None else f"{x['score']:.2f}",
                     "n/a" if sa is None else f"{sa:.2f}", f"{x['axes_scored']}/4",
                     na if x["p_open_above_issue"] is None else f"{x['p_open_above_issue']:.0%}",
                     na if g is None else f"{g:+.0%}", x["close_date"] or "n/a"))
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    out = "\n".join("  ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in rows)
    return out + "\ncommon areas used for the order: " + (", ".join(res.get("common_labels") or []) or "none")


def compare_text(cmp: dict) -> str:
    rows = [("",) + tuple(c["company"] for c in cmp["columns"])] + [(r["label"],) + tuple(r["values"]) for r in cmp["rows"]]
    rows = [tuple(c if len(c) <= 48 else c[:47] + "…" for c in r) for r in rows]
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in rows) + "\n" + cmp["note"]
