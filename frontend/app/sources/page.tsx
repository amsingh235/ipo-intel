"use client";
import { Async, Badge, Card, Empty, PageHeader } from "@/components/ui";
import { ProvenanceChip } from "@/components/provenance";
import { useApi } from "@/lib/hooks";
import type { SourceOut } from "@/lib/types";
import { datetime, int } from "@/lib/format";

export default function Sources() {
  const st = useApi<SourceOut[]>("/api/sources");
  return (
    <div>
      <PageHeader title="Data Sources" subtitle="Registry of every source behind the numbers: class, licence, freshness." />
      <Card pad={false}><Async state={st} what="sources">{(rows) => rows.length === 0 ? <div className="p-3"><Empty title="No sources registered" why="The source registry is empty; load data to register its sources." /></div> : (
        <div className="overflow-x-auto"><table className="dense w-full text-xs"><thead><tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-muted"><th>Source</th><th>Publisher</th><th>Class</th><th>Reliability</th><th>License</th><th>Retrieved</th><th className="text-right">Records</th><th>Notes</th></tr></thead>
          <tbody>{rows.map((s) => (
            <tr key={s.source_id} className="border-b border-border/50 align-top hover:bg-panel2">
              <td><div className="font-medium">{s.name}</div><div className="mono text-muted">{s.source_id}</div>{s.url && <a className="text-info underline" href={s.url} target="_blank" rel="noreferrer noopener">link</a>}</td>
              <td>{s.publisher ?? "—"}</td><td><ProvenanceChip dataClass={s.data_class} sourceId={s.source_id} title={s.name} className="ml-0" /></td>
              <td>{s.reliability != null ? <Badge>{String(s.reliability)}</Badge> : "—"}</td><td>{s.license ?? "—"}</td><td className="mono">{datetime(s.retrieved_at)}</td><td className="mono text-right">{int(s.record_count)}</td><td className="max-w-sm text-muted">{s.notes ?? ""}</td>
            </tr>))}</tbody></table></div>)}</Async></Card>
    </div>
  );
}
