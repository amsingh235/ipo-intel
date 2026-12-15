"use client";
import type { RunEvent } from "@/lib/types";
import { datetime, isNum, usd } from "@/lib/format";

const toneOf = (t: string) =>
  /failed|stalled|rejected|challenge/.test(t) ? "var(--neg)" : /blocked|warning/.test(t) ? "var(--warn)" : /completed|resolved/.test(t) ? "var(--pos)" : /started|progress|llm\.call/.test(t) ? "var(--info)" : "var(--muted)";

export function summarize(e: RunEvent): string {
  const p = e.payload as Record<string, unknown>;
  const s = (k: string) => (typeof p[k] === "string" ? (p[k] as string) : null);
  switch (e.type) {
    case "task.progress": return isNum(p.done as number) && isNum(p.total as number) ? `${p.done}/${p.total} ${s("unit") ?? ""} ${s("note") ?? ""}` : (s("note") ?? JSON.stringify(p));
    case "llm.call": return `${s("model") ?? "?"} · in ${p.input_tokens ?? "—"} / out ${p.output_tokens ?? "—"} tok · ${isNum(p.cost_usd as number) ? usd(p.cost_usd as number) : "—"}`;
    case "finding.emitted": return s("claim") ?? JSON.stringify(p);
    case "warning": return s("message") ?? s("detail") ?? JSON.stringify(p);
    case "source.fetched": return s("title") ?? s("url") ?? JSON.stringify(p);
    case "fact.extracted": return `${s("field") ?? "?"} = ${String(p.value ?? "—")}${p.page ? ` (p.${p.page})` : ""}`;
    case "task.failed": case "task.blocked": case "task.stalled": case "task.skipped": return s("reason") ?? s("error") ?? s("message") ?? JSON.stringify(p);
    default: { const j = JSON.stringify(p); return j === "{}" ? "" : j.length > 160 ? j.slice(0, 160) + "…" : j; }
  }
}

export function Timeline({ events, onSelectTask }: { events: RunEvent[]; onSelectTask: (k: string) => void }) {
  if (!events.length) return <p className="text-muted">No events received yet. Events appear here only as the backend emits them.</p>;
  return (
    <ol className="max-h-[360px] space-y-px overflow-y-auto font-mono text-[11px]" data-testid="timeline">
      {[...events].reverse().map((e) => (
        <li key={e.id} className="flex gap-2 border-b border-border/40 py-0.5">
          <span className="shrink-0 text-muted">{datetime(e.ts).slice(11, 19)}</span>
          <span className="w-36 shrink-0 font-semibold" style={{ color: toneOf(e.type) }}>{e.type}</span>
          {e.task_key ? <button className="w-28 shrink-0 truncate text-left text-info hover:underline" onClick={() => onSelectTask(e.task_key!)}>{e.task_key}</button> : <span className="w-28 shrink-0 text-muted">run</span>}
          <span className="min-w-0 break-words">{summarize(e)}</span>
        </li>
      ))}
    </ol>
  );
}
