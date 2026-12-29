"""Report assembly (`assemble_report` task): 16 fixed sections built from persisted task results.

Rules:
- A section shows only what tasks actually produced. For every contributing task that did not succeed the
  section says "Not run: <task>: <status> - <reason>"; a task that was not planned says why. No filler text.
- Every value carries its data class / verification; LLM text is HTML-escaped (the html is rendered by the UI).
- Numbers in the Opus narratives that cannot be traced to any task output are flagged (`review.challenge`,
  heuristic number trace).
- Sections are streamed: the Report row is created first and each section emits `report.section_ready`.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable

import markdown as md_lib
from sqlalchemy import func, select

from ..analytics.assessments import score_label
from ..contracts import DISCLAIMER, AgentEnvelope, EventType
from ..db.models import AgentTask, IPO, Report, ResearchRun
from .catalogue import CATALOGUE, REPORT_SECTIONS, sections_fed_by
from .penalties import penalties
from .util import to_plain

log = logging.getLogger(__name__)

AXIS_ORDER = ["business_quality", "valuation", "governance_forensics", "listing_outlook", "post_listing_outlook"]
GAIN_KEYS = ("gain", "share", "probab", "fraction", "p_allot", "loss", "calibrated_median")


# ---------------------------------------------------------------------- formatting helpers
def esc(x: Any) -> str:
    """Escape HTML in any untrusted text (document quotes, LLM output, DB strings)."""
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def cell(x: Any) -> str:
    return esc(x).replace("|", "\\|").replace("\n", " ")


def fmt(v: Any, key: str = "") -> str:
    if v is None:
        return "not available"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        if any(k in key for k in GAIN_KEYS) and abs(v) <= 5:
            return f"{v * 100:.1f}%"
        return f"{v:,.4g}" if abs(v) < 1e6 else f"{v:,.0f}"
    if isinstance(v, (list, dict)):
        return cell(json.dumps(v, default=str)[:300])
    return cell(v)


def table(headers: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return ""
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(r if isinstance(r, str) else str(r) for r in row) + " |" for row in rows]
    return "\n".join(out)


def evidence_text(ev: dict) -> str:
    parts = []
    if ev.get("document_id") is not None:
        parts.append(f"doc {ev['document_id']}" + (f" p.{ev['page']}" if ev.get("page") is not None else ""))
    if ev.get("quote"):
        parts.append(f"“{esc(ev['quote'][:240])}”")
    if ev.get("url"):
        parts.append(f"<{esc(ev['url'])}>" if not ev.get("title") else f"{esc(ev['title'])} <{esc(ev['url'])}>")
    if ev.get("source_id") and not parts:
        parts.append(f"source {esc(ev['source_id'])}")
    if not parts and ev.get("title"):
        parts.append(esc(ev["title"]))
    return " ".join(parts) + f" _({ev.get('verification', 'unverified')})_"


def findings_md(env: dict, limit: int = 30) -> str:
    rows = []
    for f in (env.get("findings") or [])[:limit]:
        tag = f"**[{f.get('data_class')} · {f.get('type')} · {f.get('materiality')}]**"
        evs = "; ".join(evidence_text(e) for e in f.get("evidence") or []) or "_no evidence_"
        rows.append(f"- {tag} {esc(f.get('claim'))} — {evs} (confidence {f.get('confidence')})")
    extra = len(env.get("findings") or []) - limit
    if extra > 0:
        rows.append(f"- … {extra} more finding(s) in the task envelope")
    return "\n".join(rows)


def gaps_md(env: dict) -> str:
    miss = env.get("missing_information") or []
    con = env.get("contradictions") or []
    out = []
    if miss:
        out.append("Missing information: " + "; ".join(esc(m) for m in miss[:15]))
    for c in con[:10]:
        out.append(f"Contradiction ({esc(c.get('with_task') or 'n/a')}): {esc(c.get('detail'))}")
    return "\n\n".join(out)


# ---------------------------------------------------------------------- per-task renderers
def r_narrative(section: str) -> Callable[[dict], str]:
    def _r(env: dict) -> str:
        out = env.get("output") or {}
        text = (out.get("narratives") or {}).get(section) or out.get("summary_markdown") or ""
        parts = []
        if text.strip():
            parts.append("_AI interpretation (" + esc((env.get("executor") or {}).get("model") or "LLM")
                         + "); numbers are attributed to code tasks; verification status shown per finding._\n\n"
                         + esc(text.strip()))
        if section != "executive_summary" and section != "verdict":
            fm = findings_md(env)
            if fm:
                parts.append(fm)
        g = gaps_md(env)
        if g:
            parts.append(g)
        return "\n\n".join(parts) or "_Task ran and reported no material findings._"
    return _r


def r_resolve(env: dict) -> str:
    ipo = (env.get("output") or {}).get("ipo") or {}
    keys = ["company_name", "status", "board", "exchanges", "open_date", "close_date", "listing_date",
            "price_band_low", "price_band_high", "issue_price", "lot_size", "face_value", "issue_size_cr",
            "fresh_issue_cr", "ofs_cr", "ofs_fraction", "promoter_holding_pre", "promoter_holding_post",
            "lead_managers", "registrar", "sector"]
    src = ipo.get("source") or {}
    rows = [[cell(k), fmt(ipo.get(k), k if k == "ofs_fraction" else "")] for k in keys]
    head = (f"Source: {esc(src.get('name') or ipo.get('source_id'))} (data class **{esc(ipo.get('data_class'))}**, "
            f"reliability {esc(src.get('reliability') or 'n/a')}). Missing values are shown as not available.")
    return head + "\n\n" + table(["Field", "Value"], rows)


def r_offer_terms(env: dict) -> str:
    facts = (env.get("output") or {}).get("facts") or []
    rows = [[cell(f.get("field")), fmt(f.get("value")), fmt(f.get("page")), cell(f.get("verification")),
             cell(f.get("data_class"))] for f in facts[:40]]
    return ("Offer terms extracted deterministically from the offer document:\n\n"
            + table(["Field", "Value", "Page", "Verification", "Class"], rows) + "\n\n" + gaps_md(env)).strip()


def r_fin_extract(env: dict) -> str:
    out = env.get("output") or {}
    lines = out.get("lines") or []
    head = (f"{len(lines)} financial line(s); periods: {esc(', '.join(out.get('periods') or []) or 'n/a')}; "
            f"units: {esc(', '.join(out.get('units') or []) or 'n/a')}.")
    rows = [[cell(l.get("period_label")), cell(l.get("line_item")), fmt(l.get("value")), cell(l.get("unit")),
             cell(l.get("data_class"))] for l in lines[:30]]
    more = f"\n\n… {len(lines) - 30} more line(s) in the task output." if len(lines) > 30 else ""
    return head + "\n\n" + table(["Period", "Line item", "Value", "Unit", "Class"], rows) + more


def r_ratios(env: dict) -> str:
    rat = (env.get("output") or {}).get("ratios") or {}
    rows = [[cell(k), fmt(v.get("value"), v.get("unit") or ""), cell(v.get("unit") or ""), cell(v.get("formula")),
             cell(v.get("period") or ""), cell(", ".join(v.get("missing") or []))] for k, v in rat.items()]
    return "Ratios computed by `analytics.ratios` (data class derived):\n\n" + \
        table(["Ratio", "Value", "Unit", "Formula", "Period", "Missing inputs"], rows)


def r_valuation(env: dict) -> str:
    out = env.get("output") or {}
    val = out.get("valuation") or {}
    rows = [[cell(k), fmt(v.get("value")), cell(v.get("unit") or ""), cell(v.get("formula")),
             cell(", ".join(v.get("missing") or []))] for k, v in (val.get("metrics") or {}).items()]
    parts = [f"Valuation at the price band by `analytics.valuation` ({esc(val.get('version'))}); financial period "
             f"{esc(val.get('financial_period') or 'n/a')}.", table(["Metric", "Value", "Unit", "Formula", "Missing"], rows)]
    comp = out.get("peer_comparison") or {}
    if comp:
        crow = [[cell(m), fmt(c.get("target")), fmt(c.get("peer_median")), fmt(c.get("premium_pct")),
                 fmt(c.get("n_peers"))] for m, c in (comp.get("comparisons") or {}).items()]
        parts.append(table(["Metric", "Issuer", "Peer median", "Premium %", "Peers"], crow))
        parts += [f"Warning: {esc(w)}" for w in comp.get("warnings") or []]
    if val.get("reasons"):
        parts.append("Why some values are missing: " + "; ".join(esc(r) for r in val["reasons"]))
    return "\n\n".join(p for p in parts if p)


def r_analogs(env: dict) -> str:
    out = env.get("output") or {}
    rows = [[cell(a.get("company_name")), fmt(a.get("year")), fmt(a.get("listing_gain"), "gain"),
             fmt(a.get("similarity")), cell(a.get("sector") or ""), fmt(a.get("issue_size_cr")),
             cell(a.get("data_class"))] for a in out.get("analogs") or []]
    s = out.get("summary") or {}
    return (f"Top {s.get('n')} analogues: median listing gain {fmt(s.get('median_listing_gain'), 'gain')}, "
            f"share listed above issue {fmt(s.get('share_listed_above_issue'), 'share')}. "
            f"Method: {esc(out.get('method'))}. Descriptive only; not a forecast.\n\n"
            + table(["Company", "Year", "Listing gain", "Similarity", "Sector", "Issue ₹ cr", "Class"], rows))


def r_base_rates(env: dict) -> str:
    br = (env.get("output") or {}).get("base_rates") or {}
    rows = [[cell(k), fmt(v, k)] for k, v in br.items() if not isinstance(v, (dict, list))]
    return "Historical listing-day base rates (prediction service):\n\n" + table(["Statistic", "Value"], rows)


def r_subscription(env: dict) -> str:
    out = env.get("output") or {}
    rows = [[cell(c), fmt(r.get("times_subscribed")), fmt(r.get("applications")), cell(r.get("as_of") or ""),
             fmt(r.get("is_final")), cell(r.get("data_class"))] for c, r in (out.get("latest") or {}).items()]
    return (f"{out.get('n_snapshots')} subscription snapshot(s); final: {fmt(out.get('final'))}.\n\n"
            + table(["Category", "Times subscribed", "Applications", "As of", "Final", "Class"], rows)
            + "\n\nMarket regime classifier: not available in this build (no regime model is wired into the "
              "agent runtime).")


def r_gmp(env: dict) -> str:
    out = env.get("output") or {}
    parts = [f"**{esc(out.get('label'))}** — grade {esc(out.get('grade'))}, data class "
             f"{esc(out.get('data_class'))}. Not an exchange price; shown separately and never blended."]
    raw = out.get("raw_latest")
    if raw:
        parts.append(table(["Statistic", "Value"], [[cell(k), fmt(v, k if k != "gmp_mid_median" else "")]
                                                     for k, v in raw.items()]))
    cal = out.get("calibrated")
    if cal:
        rows = [[cell(k), fmt(v, k)] for k, v in cal.items() if not isinstance(v, (dict, list))]
        parts.append("Calibrated view from the prediction service:\n\n" + table(["Field", "Value"], rows))
        parts += [f"Warning: {esc(w)}" for w in cal.get("warnings") or []]
    return "\n\n".join(parts)


def r_prediction(env: dict) -> str:
    preds = (env.get("output") or {}).get("predictions") or {}
    parts = []
    for st in ("A", "B", "L"):
        p = preds.get(st)
        if not p:
            parts.append(f"**Stage {st}:** not produced for this IPO (inputs for this stage are not available).")
            continue
        lines = [f"**Stage {st}** — model `{esc(p.get('model_id'))}`; evidence status **{esc(p.get('evidence_status'))}**.",
                 f"Method: {esc(p.get('method'))}"]
        if p.get("point_forecast_shown"):
            iv = p.get("interval80") or {}
            lines.append(f"Median listing gain {fmt(p.get('median_gain'), 'gain')}; 80% interval "
                         f"{fmt(iv.get('lo'), 'gain')} to {fmt(iv.get('hi'), 'gain')}.")
        else:
            lines.append("No point forecast is shown at this stage (no out-of-sample skill); see base rates.")
        if p.get("probabilities"):
            lines.append("Probabilities: " + ", ".join(f"{esc(k)} {fmt(v, 'probab')}"
                                                       for k, v in p["probabilities"].items()))
        for r in p.get("insufficient_reasons") or []:
            lines.append(f"Insufficient: {esc(r)}")
        for w in p.get("warnings") or []:
            lines.append(f"Warning: {esc(w)}")
        parts.append("\n\n".join(lines))
    return "\n\n".join(parts)


def r_allotment(env: dict) -> str:
    out = env.get("output") or {}
    al, ev = out.get("allotment") or {}, out.get("expected_value") or {}
    rows = [[cell("p(allotment), retail, 1 lot"), fmt(al.get("probability"), "probab")],
            [cell("method"), cell(al.get("method"))]]
    rows += [[cell(k), fmt(v, k)] for k, v in ev.items() if not isinstance(v, (dict, list))]
    return f"Allotment-adjusted expected value (stage {esc(out.get('stage'))}, before costs and taxes):\n\n" + \
        table(["Quantity", "Value"], rows)


def r_red_flags(env: dict) -> str:
    out = env.get("output") or {}
    rows = [[cell(f.get("severity")), cell(f.get("title")), cell(f.get("detail")), fmt(f.get("value")),
             cell(f.get("threshold") or "")] for f in out.get("flags") or []]
    parts = [f"Rule set {esc(out.get('rule_version'))}: {len(out.get('flags') or [])} triggered, "
             f"{len(out.get('passed') or [])} passed, {len(out.get('not_evaluated') or [])} not evaluated."]
    if rows:
        parts.append(table(["Severity", "Rule", "Detail", "Value", "Threshold"], rows))
    ne = out.get("not_evaluated") or []
    if ne:
        parts.append("Not evaluated (inputs missing): " + "; ".join(
            f"{esc(n.get('title'))} ({esc(', '.join(n.get('missing') or []))})" for n in ne[:25]))
    return "\n\n".join(parts)


def r_verify(env: dict) -> str:
    out = env.get("output") or {}
    parts = [f"Code verification: {out.get('checked', 0)} finding(s) checked; {out.get('quote_matched', 0)} quote(s) "
             f"matched; {out.get('quote_mismatch', 0)} mismatched; {out.get('no_evidence', 0)} without evidence "
             f"({out.get('dropped', 0)} dropped); {len(out.get('recomputed') or [])} calculation(s) recomputed; "
             f"{len(out.get('number_conflicts') or [])} cross-task number conflict(s)."]
    un = [c for c in out.get("challenges") or [] if not c.get("resolved")]
    if un:
        parts.append("Unresolved challenges:\n\n" + "\n".join(
            f"- [{esc(c.get('severity'))}] {esc(c.get('kind'))} ({esc(c.get('task_key'))}): {esc(c.get('detail'))}"
            for c in un[:40]))
    return "\n\n".join(parts)


def r_review(env: dict) -> str:
    out = env.get("output") or {}
    parts = [r_narrative("review")(env)]
    ch = out.get("challenges") or []
    if ch:
        parts.insert(0, "Reviewer challenges (unresolved unless stated):\n\n" + "\n".join(
            f"- [{esc(c.get('severity'))}] ({esc(c.get('task_key') or 'general')}) {esc(c.get('detail'))}"
            for c in ch))
    return "\n\n".join(parts)


def r_axes(env: dict) -> str:
    axes = {a.get("axis"): a for a in (env.get("output") or {}).get("axes") or []}
    rows = [[cell(ax), cell(axes[ax].get("label")), fmt(axes[ax].get("score")), fmt(axes[ax].get("insufficient")),
             cell(axes[ax].get("rationale"))] for ax in AXIS_ORDER if ax in axes]
    return ("Axis ratings (rule table " + esc(next(iter(axes.values()), {}).get("rule_version") or "n/a") + "):\n\n"
            + table(["Axis", "Rating", "Score", "Insufficient", "Rationale"], rows))


def axes_summary_label(env: dict) -> str | None:
    for a in (env.get("output") or {}).get("axes") or []:
        if a.get("axis") == "summary":
            return (f"**Derived summary label (rule-based research label, not advice): {esc(a.get('label'))}** "
                    f"(score {fmt(a.get('score'))}). {esc(a.get('rationale'))}")
    return None


STRUCTURE_SENTENCE = {
    "strong": "This is a strong IPO with good structure",
    "adequate": "This is a moderate IPO with mixed structure",
    "weak": "This is a weak IPO with poor structure",
}


def _confidence(x: float) -> str:
    """A probability as a whole percentage, never shown as certainty: 99.5% and above read 'more than 99%'."""
    v = round(x * 100)
    return "more than 99%" if v >= 100 else f"{v}%"


def _pct(x: float) -> str:
    """A fractional gain as a signed whole percentage with a real minus sign; a gain that rounds to 0 prints '0%'."""
    v = round(x * 100)
    return "0%" if v == 0 else (f"+{v}%" if v > 0 else f"\u2212{abs(v)}%")


def _num(x) -> float | None:
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


SME_NA = "n/a (SME: out of model domain)"
SME_REASON = "this is an SME issue and the platform's models are calibrated on mainboard IPOs only"


def is_sme(tasks: dict[str, AgentTask]) -> bool:
    """True if the resolved IPO's board is SME, or any prediction stage carries the service's SME warning."""
    def out(key: str) -> dict:
        t = tasks.get(key)
        return (t.envelope.get("output") or {}) if t is not None and t.status == "succeeded" and t.envelope else {}

    if str((out("resolve_ipo").get("ipo") or {}).get("board") or "").lower() == "sme":
        return True
    return any(str(w).startswith("SME issue") for pr in (out("prediction").get("predictions") or {}).values()
               for w in (pr or {}).get("warnings") or [])


_LABEL_RANK = {"weak": 0, "adequate": 1, "strong": 2}
_LABEL_WORD = {"weak": "weak", "adequate": "moderate", "strong": "strong"}


def _penalised_summary(tasks: dict[str, AgentTask], all_tasks: list[AgentTask] | None) -> dict:
    """The summary axis label after red-flag penalties (same ones as the ranking). Never higher than the axis label."""
    axes: list[dict] = []
    ax = tasks.get("axis_assessment")
    if ax is not None and ax.status == "succeeded" and ax.envelope:
        axes = (ax.envelope.get("output") or {}).get("axes") or []
    summ = next((a for a in axes if a.get("axis") == "summary"), {})
    label, score = summ.get("label"), _num(summ.get("score"))
    pen = penalties(tasks, all_tasks)
    total = round(pen["total"], 4)
    adjusted, note = None, None
    if label in _LABEL_RANK and score is not None:
        adjusted = round(max(0.0, score - total), 4)
        lowered = score_label(adjusted)
        if total > 0 and _LABEL_RANK[lowered] < _LABEL_RANK[label]:
            areas = [a for a in axes if a.get("axis") != "summary"]
            rated = sum(a.get("score") is not None for a in areas if a.get("axis") != "post_listing_outlook")
            n, m = pen["n_rule_flags"], len(pen["findings"])
            note = (f"Summary rated {_LABEL_WORD[label]} ({score:.2f}) on {rated} of 4 areas; lowered to "
                    f"{_LABEL_WORD[lowered]} after {total:.2f} of red-flag penalties ({n} rule flag{'' if n == 1 else 's'}, "
                    f"{m} verified high-materiality finding{'' if m == 1 else 's'}).")
            label = lowered
    return {"label": label, "summary_score": score, "penalty": total, "adjusted_score": adjusted, "note": note}


def verdict(tasks: dict[str, AgentTask], all_tasks: list[AgentTask] | None = None) -> dict:
    """The report's closing line, in the user's fixed format, built only from code outputs:
    - structure: the rule-based summary axis label (analytics.assessments), never an LLM opinion, lowered when the
      summary score minus the red-flag penalties (agents.penalties; `all_tasks` = every task, for findings) falls
      into a lower band;
    - confidence: P(listing-day open > issue price) from the prediction service. The latest stage that passed its
      gate is used (L, then B). Otherwise the Stage A base rate is used, labelled as such: it is not an IPO-specific
      forecast. With no probability the line says so; nothing is filled in.
    - gain: the median listing gain and 80% range from the same stage as the probability. Stages B and L give a
      forecast; stage A gives what comparable IPOs typically did (base rate), never a forecast for this IPO.
    The direction follows the probability (positive if P >= 50%, else negative with 1 - P).
    SME issues are out of the models' domain: no probability, gain or prospect (`out_of_domain` = "sme")."""
    summ = _penalised_summary(tasks, all_tasks)
    label = summ["label"]
    structure = STRUCTURE_SENTENCE.get(label or "", "There is not enough verified evidence to rate this IPO's structure")
    stage = p = basis = None
    chosen: dict = {}
    reason = "the prediction task did not run"
    sme = is_sme(tasks)
    pt = tasks.get("prediction")
    if sme:
        reason = SME_REASON
        basis = (f"Basis: {SME_REASON}, so no probability or listing gain is given for this issue. Mainboard base "
                 f"rates do not describe SME listings.")
    elif pt is not None and pt.status == "succeeded" and pt.envelope:
        preds = (pt.envelope.get("output") or {}).get("predictions") or {}
        reason = "no prediction stage produced a probability"
        for st in ("L", "B"):
            pr = preds.get(st) or {}
            g = (pr.get("probabilities") or {}).get("gain_gt_0")
            if g is not None and pr.get("evidence_status") == "sufficient":
                stage, p, chosen = st, float(g), pr
                basis = (f"Basis: stage {st} calibrated model `{pr.get('model_id')}`: probability that the listing-day "
                         f"open is above the issue price.")
                break
        if stage is None:
            pr = preds.get("A") or {}
            g = (pr.get("probabilities") or {}).get("gain_gt_0")
            if g is not None:
                stage, p, chosen = "A", float(g), pr
                tr = pr.get("track_record") or {}
                basis = (f"Basis: stage A base rate: {_confidence(p)} of the {tr.get('n_history', 'n/a')} mainboard "
                         f"IPOs in the trailing window ({tr.get('period', 'n/a')}) opened above their issue price. "
                         f"This is not a forecast specific to this IPO. Before subscription closes the models show "
                         f"no out-of-sample skill, so a stage B forecast is possible only after the final "
                         f"subscription figures.")
    tag = {"A": "stage A base rate", "B": "stage B model", "L": "stage L model"}.get(stage or "", "")
    q = chosen.get("quantiles") or {}
    iv = chosen.get("interval80") or {}
    if stage == "A":
        median = _num(q.get("q50"))
    else:
        median = _num(chosen.get("median_gain"))
        if median is None:
            median = _num(q.get("q50"))
    lo, hi = _num(iv.get("lo")), _num(iv.get("hi"))
    have_gain = stage is not None and None not in (median, lo, hi)
    if not have_gain:
        median = lo = hi = None
    gain_kind = None if not have_gain else ("base_rate" if stage == "A" else "forecast")
    if not have_gain:
        gain_clause = "."
    elif gain_kind == "base_rate":
        gain_clause = (f", and comparable IPOs typically gained about {_pct(median)} on listing "
                       f"(80% range {_pct(lo)} to {_pct(hi)}).")
    else:
        gain_clause = (f", and the expected listing gain is about {_pct(median)} "
                       f"(80% range {_pct(lo)} to {_pct(hi)}).")
    if p is None:
        line = f"Verdict: {structure}; my confidence of it opening positive cannot be stated, because {reason}."
    elif p >= 0.5:
        line = f"Verdict: {structure}; my confidence of it opening positive is {_confidence(p)} ({tag}){gain_clause}"
    else:
        line = (f"Verdict: {structure}; my confidence of it opening negative is {_confidence(1 - p)} "
                f"({tag}){gain_clause}")
    prospect = (None if p is None else "positive" if p >= 0.6 else "mixed" if p >= 0.4 else "negative")
    if summ["note"]:
        basis = f"{basis} {summ['note']}" if basis else summ["note"]
    return {"line": line, "basis": basis, "summary_score": summ["summary_score"], "penalty": summ["penalty"],
            "adjusted_score": summ["adjusted_score"], "structure_label": label, "stage": stage,
            "p_open_above_issue": None if p is None else round(p, 4),
            "gain_median": median, "gain_lo": lo, "gain_hi": hi, "gain_kind": gain_kind, "prospect": prospect,
            "out_of_domain": "sme" if sme else None}


RENDER: dict[tuple[str, str], Callable[[dict], str]] = {
    ("issue_snapshot", "resolve_ipo"): r_resolve, ("issue_snapshot", "offer_terms"): r_offer_terms,
    ("objects", "offer_terms"): r_offer_terms, ("financials", "financial_extract"): r_fin_extract,
    ("financials", "ratios"): r_ratios, ("valuation", "valuation"): r_valuation,
    ("historical", "historical_analogs"): r_analogs, ("historical", "base_rates"): r_base_rates,
    ("market_demand", "subscription_demand"): r_subscription, ("gmp", "gmp_view"): r_gmp,
    ("prediction", "prediction"): r_prediction, ("prediction", "allotment_ev"): r_allotment,
    ("risks", "red_flags"): r_red_flags, ("review", "verify"): r_verify, ("review", "independent_review"): r_review,
    ("verdict", "axis_assessment"): r_axes,
}


# ---------------------------------------------------------------------- number trace (heuristic)
_NUM_RE = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> list[tuple[float, int]]:
    out = []
    for m in _NUM_RE.finditer(text or ""):
        raw = m.group(0).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        dec = len(raw.split(".")[1]) if "." in raw else 0
        out.append((v, dec))
    return out


def corpus_numbers(texts: list[str]) -> set[tuple[int, float]]:
    vals: set[tuple[int, float]] = set()
    for t in texts:
        for v, _ in _numbers(t):
            for x in (v, v * 100, v / 100):
                for d in (0, 1, 2):
                    vals.add((d, round(x, d)))
    return vals


def untraced_numbers(text: str, corpus: set[tuple[int, float]]) -> list[str]:
    bad = []
    for v, dec in _numbers(text):
        if dec == 0 and (abs(v) <= 10 or 1990 <= v <= 2100):
            continue   # small counts, ordinals and years are not checked
        if (min(dec, 2), round(v, min(dec, 2))) not in corpus:
            bad.append(f"{v:g}")
    return sorted(set(bad))


# ---------------------------------------------------------------------- assembly
def _plan_info(run: ResearchRun) -> tuple[dict[str, str], str]:
    plan = run.plan or {}
    rejected = {r.get("task_type"): r.get("reason") for r in plan.get("rejected") or [] if r.get("task_type")}
    return rejected, plan.get("planner") or "unknown"


def _not_planned_reason(task_type: str, mode: str, rejected: dict[str, str]) -> str:
    sp = CATALOGUE[task_type]
    if task_type in rejected:
        return f"plan node rejected: {rejected[task_type]}"
    if mode == "code_only" and sp.executor == "llm":
        return "not planned: run mode code_only excludes LLM tasks"
    return "not planned for this run"


def _section(key: str, tasks: dict[str, AgentTask], mode: str, rejected: dict[str, str],
             all_tasks: list[AgentTask] | None = None) -> tuple[str, str]:
    feeders = sections_fed_by(key)
    parts, not_run, ok = [], [], 0
    for ttype in feeders:
        t = tasks.get(ttype)
        sp = CATALOGUE[ttype]
        if t is None:
            not_run.append(f"> **Not run:** {esc(sp.title)} (`{ttype}`) — {esc(_not_planned_reason(ttype, mode, rejected))}")
            continue
        if t.status != "succeeded" or not t.envelope:
            not_run.append(f"> **Not run:** {esc(t.title)} (`{t.key}`) — {esc(t.status)}: {esc(t.error or 'no reason recorded')}")
            continue
        env = t.envelope
        render = RENDER.get((key, ttype)) or r_narrative(key)
        try:
            body = render(env)
        except Exception as e:  # noqa: BLE001 - a rendering bug must not hide the data or fake a result
            log.exception("render %s/%s failed", key, ttype)
            body = f"_Rendering of `{t.key}` failed ({type(e).__name__}); see the task envelope._"
        ok += 1
        parts.append(f"**{esc(t.title)}** (`{t.key}`, {CATALOGUE[ttype].executor})\n\n{body}")
    status = "complete" if ok and not not_run else ("partial" if ok else "not_run")
    if key == "verdict":
        ax = tasks.get("axis_assessment")
        lab = axes_summary_label(ax.envelope) if ax is not None and ax.status == "succeeded" and ax.envelope else None
        if lab:
            note = _penalised_summary(tasks, all_tasks)["note"]
            parts.append(lab + (f" **After red-flag penalties:** {esc(note)}" if note else ""))
        parts.append(f"---\n\n**Disclaimer.** {esc(DISCLAIMER)}")
        v = verdict(tasks, all_tasks)
        tail = ([esc(v["basis"])] if v["basis"] else []) + [f"**{esc(v['line'])}**"]
        return status, "\n\n".join(parts + not_run + tail)
    return status, "\n\n".join(parts + not_run)


def build_report(ctx) -> AgentEnvelope:
    with ctx.session() as s:
        run = s.get(ResearchRun, ctx.run_id)
        rows = s.execute(select(AgentTask).where(AgentTask.run_id == ctx.run_id)).scalars().all()
        tasks = {t.task_type: t for t in rows if t.id != ctx.task_id}
        ipo = s.get(IPO, ctx.state.ipo_id) if ctx.state.ipo_id else None
        company = ipo.company.legal_name if ipo is not None else ctx.state.query
        rejected, planner = _plan_info(run)
        version = (s.execute(select(func.max(Report.version)).where(Report.run_id == ctx.run_id)).scalar() or 0) + 1
        title = f"{company}: IPO research report (run {ctx.run_id})"
        rep = Report(run_id=ctx.run_id, ipo_id=ctx.state.ipo_id, version=version, title=title, sections=[])
        s.add(rep)
        s.flush()
        report_id = rep.id
        for t in rows:
            s.expunge(t)
    # untraced numbers in Opus narratives
    corpus = corpus_numbers([json.dumps(t.envelope, default=str) for tt, t in tasks.items()
                             if t.envelope and tt not in ("synthesis", "independent_review")])
    untraced: list[dict] = []
    for tt in ("synthesis", "independent_review"):
        t = tasks.get(tt)
        if t is not None and t.status == "succeeded" and t.envelope:
            out = t.envelope.get("output") or {}
            txt = " ".join([out.get("summary_markdown") or "", out.get("verdict_markdown") or ""])
            bad = untraced_numbers(txt, corpus)
            if bad:
                ch = {"challenge_id": f"report-trace-{tt}", "kind": "untraced_number", "task_key": t.key,
                      "detail": f"numbers not found in any task output: {', '.join(bad[:20])}",
                      "severity": "medium", "source": "assemble_report", "resolved": False}
                untraced.append(ch)
                ctx.emit(EventType.REVIEW_CHALLENGE, ch)
    sections = []
    full = [f"# {esc(title)}", f"_Run {ctx.run_id} · mode {esc(run.mode)} · planner {esc(planner)}. "
                               f"Research and education only._"]
    for i, (key, stitle) in enumerate(REPORT_SECTIONS, 1):
        ctx.check_stop()
        status, body = _section(key, tasks, run.mode, rejected, rows)
        if key == "review" and untraced:
            body = "Number trace (heuristic): " + "; ".join(
                f"{esc(c['task_key'])}: {esc(c['detail'])}" for c in untraced) + "\n\n" + body
        sections.append({"key": key, "title": stitle, "markdown": body, "status": status})
        full.append(f"## {i}. {stitle}\n\n{body}")
        with ctx.session() as s:
            rep = s.get(Report, report_id)
            rep.sections = list(sections)
            ctx.emit(EventType.REPORT_SECTION_READY, {"report_id": report_id, "key": key, "title": stitle,
                                                      "status": status, "index": i})
        ctx.progress(i, len(REPORT_SECTIONS), "sections")
    markdown_text = "\n\n".join(full) + "\n"
    html = md_lib.markdown(markdown_text, extensions=["tables", "sane_lists"])
    with ctx.session() as s:
        rep = s.get(Report, report_id)
        rep.sections, rep.markdown, rep.html = sections, markdown_text, html
    counts = {st: sum(1 for x in sections if x["status"] == st) for st in ("complete", "partial", "not_run")}
    return ctx.envelope(inputs={"tasks": sorted(tasks)}, data_collected=[f"report #{report_id} v{version}"],
                        confidence=1.0, missing=[f"{counts['not_run']} section(s) not run"] if counts["not_run"] else [],
                        output={"report_id": report_id, "version": version, "section_status": counts,
                                "sections": [{"key": x["key"], "status": x["status"]} for x in sections],
                                "untraced_numbers": untraced, "verdict": verdict(tasks, rows)})


def section_payload(report: Report) -> list[dict]:
    return to_plain(report.sections or [])
