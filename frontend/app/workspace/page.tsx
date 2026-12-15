"use client";
import Link from "next/link";
import { Async, Badge, Card, Empty, PageHeader } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { RunSummary } from "@/lib/types";
import { datetime, int, usd } from "@/lib/format";

export default function Workspace() {
  const st = useApi<RunSummary[]>("/api/runs", { refreshMs: 10000 });
  return (
    <div>
      <PageHeader title="Live Agent Workspace" subtitle="Research runs. Open one to watch its task graph and event stream." actions={<Link href="/research/new" className="rounded border border-accent bg-accent/15 px-2.5 py-1 text-xs text-accent">New research run</Link>} />
      <Card pad={false}>
        <Async state={st} what="runs">
          {(runs) => runs.length === 0 ? <div className="p-3"><Empty title="No research runs yet" why="Runs are created from Research New IPO. Nothing is shown until one exists." /></div> : (
            <table className="dense w-full text-xs">
              <thead><tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-muted"><th>Run</th><th>Query</th><th>Company</th><th>Mode</th><th>Status</th><th className="text-right">Tasks</th><th className="text-right">Cost</th><th className="text-right">Tokens in/out</th><th>Created</th></tr></thead>
              <tbody>{runs.map((r) => (
                <tr key={r.id} className="border-b border-border/50 hover:bg-panel2">
                  <td className="mono"><Link className="text-info underline" href={`/workspace/${r.id}`}>#{r.id}</Link></td>
                  <td className="max-w-xs truncate" title={r.query}>{r.query}</td><td>{r.company_name ?? "—"}</td><td>{r.mode}</td>
                  <td><Badge tone={r.status === "completed" ? "pos" : r.status === "failed" ? "neg" : r.status === "running" ? "info" : "neutral"}>{r.status}</Badge></td>
                  <td className="mono text-right">{r.tasks_done ?? "—"}/{r.tasks_total ?? "—"}{r.tasks_failed ? <span className="text-neg"> ({r.tasks_failed} failed)</span> : null}</td>
                  <td className="mono text-right">{usd(r.cost_usd)}</td><td className="mono text-right">{int(r.input_tokens)} / {int(r.output_tokens)}</td><td className="mono">{datetime(r.created_at)}</td>
                </tr>))}</tbody>
            </table>)}
        </Async>
      </Card>
    </div>
  );
}
