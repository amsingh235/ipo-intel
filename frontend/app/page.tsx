"use client";
import Link from "next/link";
import { Async, Badge, Card, Empty, PageHeader, Stat } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { Dashboard } from "@/lib/types";
import { int, pct, date, usd, isNum, gainClass, DASH } from "@/lib/format";
import { IpoSimpleTable } from "@/components/ipo/IpoTable";
import { GroupStatChart } from "@/components/charts/StatsCharts";
import { ProvenanceChip } from "@/components/provenance";
import { cn } from "@/lib/cn";

const COUNT_LABELS: [string, string][] = [["historical_ipos", "Historical IPOs"], ["with_listing_outcome", "With listing outcome"], ["upcoming", "Upcoming / open"], ["documents", "Documents"], ["research_runs", "Research runs"], ["reports", "Reports"]];

export default function Home() {
  const st = useApi<Dashboard>("/api/dashboard", { refreshMs: 30000 });
  return (
    <div>
      <PageHeader title="Overview Dashboard" subtitle="Everything below is read from the API. Missing values show as — with the reason." />
      <Async state={st} what="dashboard">
        {(d) => (
          <div className="space-y-3">
            {d.data_warnings && d.data_warnings.length > 0 && (
              <div className="rounded border border-warn/50 bg-warn/10 p-3"><div className="font-medium text-warn">Data warnings</div><ul className="list-disc pl-5">{d.data_warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></div>
            )}
            <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
              {COUNT_LABELS.map(([k, l]) => <Stat key={k} label={l} value={isNum(d.counts?.[k]) ? int(d.counts![k]) : <span className="text-muted" title="Count not supplied by the API.">{DASH}</span>} />)}
            </div>
            <div className="grid gap-3 lg:grid-cols-3">
              <Card title="Historical base rates">
                {d.base_rates ? (
                  <div className="space-y-1">
                    <Row l="Sample (n)" v={int(d.base_rates.n)} />
                    <Row l="Opened above issue" v={isNum(d.base_rates.share_open_above_issue) ? pct(d.base_rates.share_open_above_issue, 1, false) : DASH} />
                    <Row l="Median listing gain" v={pct(d.base_rates.median_listing_gain)} cls={gainClass(d.base_rates.median_listing_gain)} />
                    <Row l="Mean listing gain" v={pct(d.base_rates.mean_listing_gain)} cls={gainClass(d.base_rates.mean_listing_gain)} />
                    <Row l="Closed below issue (day 1)" v={isNum(d.base_rates.share_close_below_issue) ? pct(d.base_rates.share_close_below_issue, 1, false) : DASH} />
                    <div className="pt-1 text-muted">Period: {d.base_rates.period ?? DASH} <ProvenanceChip dataClass="derived" title="Historical base rates" note="Computed from the historical IPO table in the database." /></div>
                  </div>
                ) : <Empty title="No base rates" why="The API supplied no base-rate block (likely no historical IPOs loaded)." />}
              </Card>
              <Card title="Model gates" className="lg:col-span-2">
                {d.model_summary && d.model_summary.length ? (
                  <table className="dense w-full text-xs"><thead><tr className="text-left text-[11px] uppercase text-muted"><th>Model</th><th>Stage</th><th>Metric</th><th className="text-right">Value</th><th className="text-right">Baseline</th><th>Gate</th></tr></thead>
                    <tbody>{d.model_summary.map((m) => (
                      <tr key={m.model_id} className="border-t border-border/50"><td className="mono">{m.model_id}</td><td>{m.stage ?? DASH}</td><td>{m.headline_metric ?? DASH}</td>
                        <td className="mono text-right">{isNum(m.value) ? m.value.toFixed(3) : DASH}</td><td className="mono text-right">{isNum(m.baseline_value) ? m.baseline_value.toFixed(3) : DASH}</td>
                        <td>{m.gate_passed === true ? <Badge tone="pos">passed</Badge> : m.gate_passed === false ? <Badge tone="neg">not passed</Badge> : <Badge>unknown</Badge>}</td></tr>))}</tbody></table>
                ) : <Empty title="No trained models reported" why="The API lists no model artifacts. Train models via the ML module, then see Model Performance." />}
              </Card>
            </div>
            <Card title="IPO pipeline (drhp_filed · rhp_filed · upcoming · open · closed)" actions={<Link className="text-info underline" href="/pipeline">open pipeline</Link>}>
              {d.pipeline && d.pipeline.length ? <IpoSimpleTable rows={d.pipeline} /> : <Empty title="Pipeline is empty" why="No upcoming or current IPOs are recorded. Use Discover on the Pipeline page (needs the Claude API) or add one manually; nothing is guessed." />}
            </Card>
            <div className="grid gap-3 lg:grid-cols-2">
              <Card title="Listing outcomes by year">
                <GroupStatChart rows={(d.by_year ?? []).map((y) => ({ label: String(y.year), n: y.n, median: y.median_gain, share: y.share_open_above_issue }))} />
              </Card>
              <Card title="Listing outcomes by sector">
                <GroupStatChart rotate={35} rows={(d.by_sector ?? []).map((y) => ({ label: y.sector, n: y.n, median: y.median_gain, share: y.share_open_above_issue }))} />
              </Card>
            </div>
            <div className="grid gap-3 lg:grid-cols-2">
              <Card title="Recent runs" actions={<Link className="text-info underline" href="/workspace">all</Link>}>
                {d.recent_runs?.length ? (
                  <ul className="space-y-1">{d.recent_runs.map((r) => (
                    <li key={r.id} className="flex items-center justify-between gap-2"><Link className="truncate hover:text-accent hover:underline" href={`/workspace/${r.id}`}>#{r.id} {r.query}</Link>
                      <span className="flex items-center gap-2"><span className="mono text-muted">{usd(r.cost_usd)}</span><Badge tone={r.status === "completed" || r.status === "succeeded" ? "pos" : r.status === "failed" ? "neg" : r.status === "running" ? "info" : "neutral"}>{r.status}</Badge></span></li>))}</ul>
                ) : <Empty title="No research runs yet" why="Start one from Research New IPO." />}
              </Card>
              <Card title="Recent reports" actions={<Link className="text-info underline" href="/reports">all</Link>}>
                {d.recent_reports?.length ? (
                  <ul className="space-y-1">{d.recent_reports.map((r) => (
                    <li key={r.id} className="flex justify-between gap-2"><Link className="truncate hover:text-accent hover:underline" href={`/reports/${r.id}`}>{r.title}</Link><span className="mono text-muted">{date(r.created_at)}</span></li>))}</ul>
                ) : <Empty title="No reports yet" why="Reports are generated by completed research runs." />}
              </Card>
            </div>
          </div>
        )}
      </Async>
    </div>
  );
}

function Row({ l, v, cls }: { l: string; v: string; cls?: string }) {
  return <div className="flex justify-between border-b border-border/50 py-0.5"><span className="text-muted">{l}</span><span className={cn("mono", cls)}>{v}</span></div>;
}
