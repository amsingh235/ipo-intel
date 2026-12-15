"use client";
import Link from "next/link";
import { Async, Card, Empty, PageHeader } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import type { ReportSummary } from "@/lib/types";
import { datetime } from "@/lib/format";

export default function Reports() {
  const st = useApi<ReportSummary[]>("/api/reports");
  return (
    <div>
      <PageHeader title="Research Reports" subtitle="Reports assembled by completed research runs." />
      <Card pad={false}><Async state={st} what="reports">{(rs) => rs.length === 0 ? <div className="p-3"><Empty title="No reports yet" why="A report is produced when a research run completes. Start one from Research New IPO." /></div> : (
        <table className="dense w-full text-xs"><thead><tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-muted"><th>Title</th><th>Company</th><th>Run</th><th>Version</th><th>Created</th></tr></thead>
          <tbody>{rs.map((r) => <tr key={r.id} className="border-b border-border/50 hover:bg-panel2"><td><Link className="text-info underline" href={`/reports/${r.id}`}>{r.title}</Link></td><td>{r.company_name ?? "—"}</td><td className="mono">{r.run_id ? <Link className="text-info underline" href={`/workspace/${r.run_id}`}>#{r.run_id}</Link> : "—"}</td><td className="mono">{r.version ?? "—"}</td><td className="mono">{datetime(r.created_at)}</td></tr>)}</tbody></table>)}</Async></Card>
    </div>
  );
}
