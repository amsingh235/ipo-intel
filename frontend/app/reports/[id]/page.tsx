"use client";
import { useParams } from "next/navigation";
import { Async, Badge, Card, Empty, PageHeader } from "@/components/ui";
import { Markdown } from "@/components/Markdown";
import { useApi } from "@/lib/hooks";
import type { ReportDetail } from "@/lib/types";
import { datetime } from "@/lib/format";
import { DISCLAIMER } from "@/lib/disclaimer";

export default function Report() {
  const { id } = useParams<{ id: string }>();
  const st = useApi<ReportDetail>(`/api/reports/${id}`);
  return (
    <Async state={st} what="report">{(r) => (
      <div className="max-w-5xl space-y-3">
        <PageHeader title={r.title} subtitle={`${r.company_name ?? "—"} · ${datetime(r.created_at)} · v${r.version ?? "—"}`} />
        {r.sections?.length ? r.sections.map((s) => (
          <Card key={s.key} title={s.title} actions={s.status && s.status !== "ready" && s.status !== "completed" ? <Badge tone="warn">{s.status}</Badge> : null}>
            {s.markdown ? <Markdown>{s.markdown}</Markdown> : <Empty title="Section is empty" why={`Status: ${s.status ?? "unknown"}. The backend supplied no text for this section.`} />}
          </Card>)) : r.markdown ? <Card><Markdown>{r.markdown}</Markdown></Card> : <Empty title="Report has no content" why="The API returned neither sections nor markdown." />}
        <p className="rounded border border-border bg-panel2 p-2 text-[11px] text-muted">{DISCLAIMER}</p>
      </div>)}</Async>
  );
}
