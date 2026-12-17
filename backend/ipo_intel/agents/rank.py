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
Order: ranked IPOs by score descending (ties: higher P(open above issue), then lower P/E), then unranked IPOs.

CLI: python -m ipo_intel.agents.external rank <run_id> [<run_id> ...] [--link RUN=URL ...] [--out PATH]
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
from .synthesis import verdict
from .visual import REPO_ROOT, e

SCORED_AXES = (("business_quality", "Business quality"), ("governance_forensics", "Governance & forensics"),
               ("valuation", "Valuation"), ("listing_outlook", "Listing outlook"))
PENALTY_FLAG = 0.05
PENALTY_FINDING = 0.02
PENALTY_FINDING_CAP = 0.20
VERIFIED = ("quote_matched", "recomputed")
FORMULA = ("Base = mean of the scored axes among business quality, governance & forensics, valuation and listing "
           "outlook (axes without enough evidence are skipped; with none scored the IPO is unranked and listed last). "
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
            "axes": [{"key": k, "label": lab, "score": (axes.get(k) or {}).get("score"),
                      "tag": (axes.get(k) or {}).get("label") or "not rated"} for k, lab in SCORED_AXES]}


def order(items: list[dict]) -> list[dict]:
    """Ranked by score desc (ties: higher p_open_above_issue, lower P/E), unranked last; assigns `rank`."""
    ranked = [x for x in items if x.get("score") is not None]
    unranked = [x for x in items if x.get("score") is None]
    ranked.sort(key=lambda x: (-round(x["score"], 6), -(x.get("p_open_above_issue") if x.get("p_open_above_issue")
                                                           is not None else -1.0),
                               x["pe_high"] if x.get("pe_high") is not None else float("inf")))
    for i, x in enumerate(ranked, 1):
        x["rank"] = i
    for x in unranked:
        x["rank"] = None
    return ranked + unranked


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
        "structure_label": v["structure_label"], "stage": v["stage"],
        **sc,
        "business_quality_label": (axes.get("business_quality") or {}).get("label"),
        "summary_label": (axes.get("summary") or {}).get("label"),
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
                                                        "price_band_high")} if ipo else {}
        items.append(summarise(rid, company, ipo_d, {t.task_type: t for t in rows}, list(rows)))
    return {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "formula": FORMULA,
            "items": order(items)}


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
  head.append(sb,h('div','note',x.score==null?'No rated area has enough evidence yet.':'based on '+x.axes_scored+' of 4 rated areas'+(x.axes_scored<2?' (thin evidence)':'')));
  const t=h('div','tiles');
  t.append(tile('Opens above issue',pc(x.p_open_above_issue),x.stage?'stage '+x.stage+(x.stage==='A'?' base rate':' model'):''),
    tile('Listing gain',sp(x.gain_median),x.gain_kind==='base_rate'?'typical for comparable IPOs':x.gain_kind==='forecast'?'expected':''),
    tile('Business quality',x.business_quality_label||'n/a',''));
  head.append(t,h('div','vl',x.line));
  if(x.why_up)head.append(h('div','why',''));
  if(x.why_up){const w=head.lastChild;w.append(h('b',null,'Strongest area ('+x.why_up.axis+'): '),document.createTextNode(cut(x.why_up.text,170)||'n/a'))}
  if(x.why_down){const w=h('div','why');w.append(h('b',null,'Main concern ('+x.why_down.source+'): '),document.createTextNode(cut(x.why_down.text,170)||'n/a'));head.append(w)}
  head.append(h('span','more','Tap for axis scores and red flags'));
  body.append(h('p','note','Rated areas (0 to 1):'));
  for(const a of x.axes){const r=h('div','brow');r.append(h('span','blab',a.label));
    if(a.score==null){r.append(h('span','note','not rated: '+a.tag))}else{r.append(bar(a.score),h('span','val',sc(a.score)+' · '+a.tag))}body.append(r)}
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
const ch=$('chart');
for(const x of D.items){
  const g=h('div');g.append(h('div','blab',x.company));
  const r1=h('div','brow');r1.append(h('span','note','Research score'),bar(x.score||0,x.score==null?'bad':''),h('span','val',x.score==null?'unranked':sc(x.score)+' ('+x.axes_scored+'/4)'));
  const r2=h('div','brow');r2.append(h('span','note','Opens above issue'),bar(x.p_open_above_issue||0,'p'),h('span','val',pc(x.p_open_above_issue)));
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
<div id="list"></div>
<h2>Comparison</h2>
<div id="chart"></div>
<details class="how"><summary>How the ranking works</summary><p>__FORMULA__</p>
<p class="note">Research score is shown with "based on N of 4 rated areas": a score from 1 area is weaker evidence than one from 3 or 4. Chance of opening above issue price comes from the prediction service (stage A is a base rate, not a forecast for the IPO).</p></details>
<p class="disc">__DISCLAIMER__</p>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>__JS__</script>
</body></html>
"""


def _clean_link(u: str | None) -> str | None:
    return u if isinstance(u, str) and u.startswith("https://") else None


def build_rank_page(run_ids: list[int], links: dict[int, str] | None = None, db_url: str | None = None) -> str:
    res = rank_runs(run_ids, db_url)
    for x in res["items"]:
        x["link"] = _clean_link((links or {}).get(x["run_id"]))
        cd = x.get("close_date")
        x["close_date_text"] = datetime.strptime(cd, "%Y-%m-%d").strftime("%d %b %Y") if cd else None
    blob = json.dumps({"items": res["items"]}, ensure_ascii=False, default=str).replace("<", "\\u003c")
    page = PAGE
    for k, v in {"__GEN__": res["generated"], "__FORMULA__": res["formula"], "__DISCLAIMER__": DISCLAIMER}.items():
        page = page.replace(k, e(v))
    return page.replace("__CSS__", CSS).replace("__JS__", JS).replace("__DATA__", blob)


def write_rank(run_ids: list[int], out: str | Path | None = None, links: dict[int, str] | None = None,
               db_url: str | None = None) -> Path:
    path = Path(out) if out else REPO_ROOT / ".run" / "visual" / ("rank-" + "-".join(map(str, run_ids)) + ".html")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_rank_page(run_ids, links, db_url), encoding="utf-8")
    return path


def table(res: dict) -> str:
    rows = [("rank", "company", "score", "axes", "P(open+)", "gain", "apply by")]
    for x in res["items"]:
        g = x["gain_median"]
        rows.append((str(x["rank"] or "-"), x["company"], "unranked" if x["score"] is None else f"{x['score']:.2f}",
                     f"{x['axes_scored']}/4", "n/a" if x["p_open_above_issue"] is None else f"{x['p_open_above_issue']:.0%}",
                     "n/a" if g is None else f"{g:+.0%}", x["close_date"] or "n/a"))
    w = [max(len(r[i]) for r in rows) for i in range(7)]
    return "\n".join("  ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in rows)
