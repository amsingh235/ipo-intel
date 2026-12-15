"use client";
import { useState } from "react";
import Link from "next/link";
import { Async, Badge, Card, Empty, KV, Maybe } from "../ui";
import { DynTable } from "../DynTable";
import { PredictionView, flatten } from "../prediction/PredictionView";
import { ProvenanceChip } from "../provenance";
import { FinalVerdict } from "./FinalVerdict";
import { DataEntry } from "./DataEntry";
import { useApi } from "@/lib/hooks";
import type { Analog, AxisAssessment, DocumentOut, FinancialsOut, Finding, IPODetail, PredictionsByStage, RedFlag, RiskOut, RunDetail, ValuationOut } from "@/lib/types";
import { crore, date, DASH, gainClass, inr, int, isNum, pct, times, num } from "@/lib/format";
import { cn } from "@/lib/cn";

export function FindingList({ findings, empty }: { findings: Finding[]; empty: string }) {
  if (!findings.length) return <Empty title="No findings" why={empty} />;
  return (
    <ul className="space-y-2">{findings.map((f, i) => (
      <li key={i} className="rounded border border-border p-2">
        <div>{f.claim}<ProvenanceChip dataClass={f.data_class} evidence={f.evidence} title={f.claim.slice(0, 80)} /></div>
        <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-muted"><span>{f.type}</span><span>materiality {f.materiality}</span><span>confidence {f.confidence.toFixed(2)}</span><span>{f.axis}</span></div>
      </li>))}</ul>
  );
}

export function FlagList({ flags }: { flags: RedFlag[] }) {
  const tone = { info: "neutral", watch: "info", concern: "warn", severe: "neg" } as const;
  if (!flags.length) return <Empty title="No red flags raised" why="The rule set (rf:v1) raised none for the data available. This is not proof of absence: rules that lack inputs cannot fire." />;
  return (
    <ul className="space-y-2">{flags.map((f) => (
      <li key={f.rule_id + f.title} className={cn("rounded border p-2", f.severity === "severe" ? "border-neg" : "border-border")}>
        <div className="flex items-center gap-2"><Badge tone={tone[f.severity]}>{f.severity}</Badge><strong>{f.title}</strong><span className="mono text-muted">{f.rule_id}</span><ProvenanceChip dataClass={f.data_class ?? "derived"} evidence={f.evidence} title={f.title} /></div>
        <p className="mt-1 text-muted">{f.detail}</p>
      </li>))}</ul>
  );
}

function runFindings(run: RunDetail | null, pred: (f: Finding, role: string) => boolean): Finding[] {
  if (!run) return [];
  return run.tasks.flatMap((t) => (t.envelope?.findings ?? []).filter((f) => pred(f, t.role)));
}

function RunDerived({ ipo, title, pred, why }: { ipo: IPODetail; title: string; pred: (f: Finding, role: string) => boolean; why: string }) {
  const rid = ipo.latest_run?.id ?? null;
  const run = useApi<RunDetail>(rid ? `/api/runs/${rid}` : null);
  if (!rid) return <Empty title={`No ${title} yet`} why={`No research run exists for this IPO. ${why}`}><Link className="mt-1 text-info underline" href="/research/new">Start a research run</Link></Empty>;
  return <Async state={run} what="latest run">{(r) => <FindingList findings={runFindings(r, pred)} empty={`Run #${r.id} produced no ${title} findings. ${why}`} />}</Async>;
}

function Overview({ d }: { d: IPODetail }) {
  const lm = Array.isArray(d.lead_managers) ? d.lead_managers.join(", ") : d.lead_managers;
  const P = (label: string, text: string, v: number | null | undefined) => [label, isNum(v) ? <span key={label}>{text}<ProvenanceChip dataClass={d.data_class} sourceId={d.source_id} title={`${d.company_name} ${label}`} /></span> : <Maybe key={label} value={null} fmt={String} />] as [string, React.ReactNode];
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      <Card title="Issue"><KV rows={[
        ["Status", d.status ? <Badge key="s">{d.status}</Badge> : DASH], ["Board", d.board ?? DASH], ["Sector", d.sector ?? DASH], ["Industry", d.industry ?? DASH],
        ["Open", date(d.open_date)], ["Close", date(d.close_date)], ["Listing", date(d.listing_date)],
        P("Issue price", inr(d.issue_price), d.issue_price), P("Price band", `${inr(d.price_band_low)} – ${inr(d.price_band_high)}`, d.price_band_high),
        P("Issue size", crore(d.issue_size_cr), d.issue_size_cr), P("Fresh issue", crore(d.fresh_issue_cr), d.fresh_issue_cr), P("Offer for sale", crore(d.ofs_cr), d.ofs_cr),
        P("OFS share", pct(d.ofs_fraction, 1, false), d.ofs_fraction), P("Lot size", int(d.lot_size), d.lot_size), P("Face value", inr(d.face_value), d.face_value),
        ["Lead managers", lm || DASH], ["Registrar", d.registrar ?? DASH],
      ]} /></Card>
      <Card title="Outcome and demand"><KV rows={[
        P("Total subscription", times(d.subscription_total, 1), d.subscription_total), P("Listing gain", pct(d.listing_gain), d.listing_gain), P("Day-1 return", pct(d.day1_return), d.day1_return),
      ]} />
        <div className="mt-2 text-[11px] uppercase tracking-wider text-muted">GMP observations (unofficial, grade D)</div>
        <DynTable rows={(d.gmp_observations ?? []) as Record<string, unknown>[]} title="GMP observations" emptyWhy="No grey-market observations recorded." />
        <div className="mt-2 text-[11px] uppercase tracking-wider text-muted">Subscription</div>
        <DynTable rows={(d.subscription ?? []) as Record<string, unknown>[]} title="subscription snapshots" emptyWhy="No subscription snapshots recorded." />
      </Card>
      <Card title="Company" className="lg:col-span-2"><KV rows={[
        ["Legal name", d.company?.legal_name ?? DASH], ["CIN", d.company?.cin ?? DASH], ["ISIN", d.company?.isin ?? DASH],
        ["Website", d.company?.website ? <a key="w" className="text-info underline" href={d.company.website} target="_blank" rel="noreferrer noopener">{d.company.website}</a> : DASH],
        ["Quality flags", d.quality_flags?.length ? d.quality_flags.join(", ") : "none recorded"],
      ]} /></Card>
    </div>
  );
}

function Business({ d }: { d: IPODetail }) {
  return (
    <div className="space-y-3">
      <Card title="Business description">
        {d.company?.description ? <p>{d.company.description}<ProvenanceChip dataClass={d.data_class} sourceId={d.source_id} title="Company description" /></p> : <Empty title="No business description stored" why="Neither the company record nor a document extraction supplied one." />}
      </Card>
      <Card title="Business-quality findings from research runs"><RunDerived ipo={d} title="business" pred={(f, role) => f.axis === "business_quality" || role === "drhp_forensic_analyst"} why="Findings come from agent tasks; code-only runs do not produce business narrative." /></Card>
    </div>
  );
}

function Financials({ id }: { id: number }) {
  const st = useApi<FinancialsOut>(`/api/ipos/${id}/financials`);
  return (
    <Async state={st} what="financials">{(f) => (
      <div className="space-y-3">
        <Card title="Ratios (computed by code, never by an LLM)">
          {Object.keys(f.ratios ?? {}).length ? <table className="dense w-full text-xs"><thead><tr className="text-left text-[11px] uppercase text-muted"><th>Ratio</th><th className="text-right">Value</th><th>Period</th><th>Formula</th></tr></thead>
            <tbody>{Object.entries(f.ratios).map(([k, r]) => <tr key={k} className="border-t border-border/50"><td>{k}</td><td className="mono text-right">{isNum(r.value) ? num(r.value, 3) : <span className="text-muted" title="Inputs missing; not computed.">—</span>}{isNum(r.value) && <ProvenanceChip dataClass="derived" title={k} note={r.formula_ref} />}</td><td>{r.period ?? DASH}</td><td className="mono text-muted">{r.formula_ref ?? DASH}</td></tr>)}</tbody></table>
            : <Empty title="No ratios" why="No restated financial lines are stored for this IPO, so nothing could be computed." />}
        </Card>
        <Card title="Financial lines"><DynTable rows={f.lines ?? []} title="financial lines" emptyWhy="No financial lines have been extracted. Upload and ingest the DRHP/RHP." /></Card>
        <Card title="Anomalies"><FlagList flags={f.anomalies ?? []} /></Card>
      </div>)}
    </Async>
  );
}

function Docs({ d }: { d: IPODetail }) {
  const [sel, setSel] = useState<{ doc: DocumentOut; page: number } | null>(null);
  const docs = d.documents ?? [];
  const page = useApi<{ page_no: number; text: string }>(sel ? `/api/documents/${sel.doc.id}/pages/${sel.page}` : null);
  if (!docs.length) return <Empty title="No documents ingested" why="No DRHP/RHP is stored for this IPO. Upload one via POST /api/ipos/{id}/documents; nothing is inferred without a document." />;
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      <div className="space-y-3">{docs.map((x) => (
        <Card key={x.id} title={`${x.doc_type.toUpperCase()} · ${x.title ?? `document ${x.id}`}`}>
          <KV rows={[["Pages", x.n_pages != null ? String(x.n_pages) : DASH], ["Retrieved", date(x.retrieved_at)], ["sha256", x.sha256 ? x.sha256.slice(0, 16) + "…" : DASH]]} />
          <div className="mt-2 flex flex-wrap gap-1">
            {(x.sections ?? []).map((s) => <button key={s.key} onClick={() => setSel({ doc: x, page: s.page_start })} className="rounded border border-border px-1.5 py-0.5 hover:border-accent">{s.title} <span className="mono text-muted">p{s.page_start}-{s.page_end}</span></button>)}
            {(x.sections ?? []).length === 0 && <span className="text-muted">No sections segmented.</span>}
          </div>
        </Card>))}</div>
      <Card title={sel ? `${sel.doc.title ?? "Document"} · page ${sel.page}` : "Page viewer"} actions={sel && <span className="flex gap-2"><button disabled={sel.page <= 1} onClick={() => setSel({ ...sel, page: sel.page - 1 })} className="text-info disabled:opacity-40">prev</button><button onClick={() => setSel({ ...sel, page: sel.page + 1 })} className="text-info">next</button></span>}>
        {!sel ? <p className="text-muted">Pick a section to read the extracted page text.</p> : <Async state={page} what="page text">{(p) => <pre className="mono max-h-[560px] overflow-auto whitespace-pre-wrap text-[11px]">{p.text || "(page has no extractable text)"}</pre>}</Async>}
      </Card>
    </div>
  );
}

function Valuation({ id }: { id: number }) {
  const st = useApi<ValuationOut>(`/api/ipos/${id}/valuation`);
  return <Async state={st} what="valuation">{(v) => <ValuationBody v={v} />}</Async>;
}
export function ValuationBody({ v }: { v: ValuationOut }) {
  const metrics = Object.entries(v.metrics ?? {});
  return (
    <div className="space-y-3">
      {v.missing && v.missing.length > 0 && <div className="rounded border border-warn/50 bg-warn/10 p-2"><div className="font-medium text-warn">Inputs missing, so these metrics are not computed</div><ul className="list-disc pl-5">{v.missing.map((m, i) => <li key={i}>{m}</li>)}</ul></div>}
      <Card title="Valuation at price band">
        {metrics.length ? <table className="dense w-full text-xs"><thead><tr className="text-left text-[11px] uppercase text-muted"><th>Metric</th><th>Value</th></tr></thead>
          <tbody>{metrics.map(([k, m]) => { const o = (m && typeof m === "object" ? m : { value: m }) as Record<string, unknown>; return (
            <tr key={k} className="border-t border-border/50 align-top"><td>{k}</td><td className="mono">{flatten(o).filter(([kk]) => !/formula|inputs/.test(kk)).map(([kk, vv]) => <span key={kk} className="mr-3">{kk === "value" ? "" : kk + ": "}{vv}</span>)}<ProvenanceChip dataClass="derived" title={k} note={typeof o.formula === "string" ? `Formula: ${o.formula}` : undefined} /></td></tr>); })}</tbody></table>
          : <Empty title="No valuation metrics" why="Needs restated financials and the price band; see the missing-inputs list." />}
      </Card>
      <Card title="Peers"><DynTable rows={(v.peers ?? []) as Record<string, unknown>[]} title="peers" emptyWhy="No peer set recorded for this IPO. Peer multiples are never invented." /></Card>
      {v.comparison && <Card title="Premium / discount vs peer median"><KV rows={flatten(v.comparison)} /></Card>}
      {v.assessment && <Card title="Valuation axis"><p><strong>{v.assessment.label}</strong> <span className="text-muted">{v.assessment.rationale}</span></p></Card>}
    </div>
  );
}

export function RiskBody({ r }: { r: RiskOut }) {
  return (
    <div className="space-y-3">
      <Card title={`Red flags (${r.flags.length})`}><FlagList flags={r.flags} /></Card>
      <Card title={`Research findings (${r.findings.length})`} actions={r.run_id ? <Link className="text-info underline" href={`/workspace/${r.run_id}`}>run #{r.run_id}</Link> : null}><FindingList findings={r.findings} empty="No agent findings; risk analysis tasks need a research run with the Claude API." /></Card>
    </div>
  );
}

function Comparables({ id }: { id: number }) {
  const st = useApi<Analog[]>(`/api/ipos/${id}/analogs`);
  return <Async state={st} what="analogs">{(a) => a.length === 0 ? <Empty title="No historical analogs" why="The similarity search returned none (insufficient features or an empty history)." /> : (
    <Card pad={false}><table className="dense w-full text-xs"><thead><tr className="border-b border-border text-left text-[11px] uppercase text-muted"><th>Company</th><th>Year</th><th className="text-right">Listing gain</th><th className="text-right">Similarity</th></tr></thead>
      <tbody>{a.map((x, i) => <tr key={i} className="border-b border-border/50"><td>{x.ipo_id ? <Link className="hover:text-accent hover:underline" href={`/company/${x.ipo_id}`}>{x.company_name}</Link> : x.company_name}</td><td className="mono">{x.year ?? DASH}</td><td className={cn("mono text-right", gainClass(x.listing_gain))}>{pct(x.listing_gain)}</td><td className="mono text-right">{isNum(x.similarity) ? num(x.similarity, 3) : DASH}</td></tr>)}</tbody></table></Card>)}</Async>;
}

export function Predictions({ id }: { id: number }) {
  const st = useApi<PredictionsByStage>(`/api/ipos/${id}/predictions`);
  return <Async state={st} what="predictions">{(p) => <PredictionView data={p} />}</Async>;
}
function RiskTab({ id }: { id: number }) {
  const st = useApi<RiskOut>(`/api/ipos/${id}/risk`);
  return <Async state={st} what="risk">{(r) => <RiskBody r={r} />}</Async>;
}

export const COMPANY_TABS = [
  ["overview", "Overview"], ["business", "Business"], ["financials", "Financials"], ["docs", "DRHP/RHP"], ["valuation", "Valuation"], ["industry", "Industry"],
  ["news", "News"], ["comparables", "Historical Comparables"], ["predictions", "Predictions"], ["risk", "Risk"], ["verdict", "Final Verdict"],
  ["data", "Add data"],
] as const;
export type CompanyTab = (typeof COMPANY_TABS)[number][0];

export function TabBody({ tab, d, onSaved }: { tab: CompanyTab; d: IPODetail; onSaved: () => void }) {
  const id = d.id;
  switch (tab) {
    case "overview": return <Overview d={d} />;
    case "business": return <Business d={d} />;
    case "financials": return <Financials id={id} />;
    case "docs": return <Docs d={d} />;
    case "valuation": return <Valuation id={id} />;
    case "industry": return <RunDerived ipo={d} title="industry" pred={(_, role) => role === "industry_analyst"} why="Industry analysis requires the industry analyst agent (needs the Claude API)." />;
    case "news": return <RunDerived ipo={d} title="news" pred={(_, role) => role === "news_analyst"} why="News analysis uses server-side web search and needs the Claude API." />;
    case "comparables": return <Comparables id={id} />;
    case "predictions": return <Predictions id={id} />;
    case "risk": return <RiskTab id={id} />;
    case "verdict": return <FinalVerdict assessments={d.assessments as AxisAssessment[] | undefined} />;
    case "data": return <DataEntry d={d} onSaved={onSaved} />;
  }
}
