"use client";
import type { DataClass, Evidence } from "@/lib/types";
import { ProvenanceChip } from "./provenance";
import { DASH, isNum } from "@/lib/format";
import { Empty } from "./ui";

const HIDE = new Set(["data_class", "source_id", "evidence", "id"]);

function cell(v: unknown): string {
  if (v === null || v === undefined) return DASH;
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString("en-IN") : v.toLocaleString("en-IN", { maximumFractionDigits: 4 });
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** Renders API rows whose columns the contract does not fix. Nulls render as — (never 0); rows carrying data_class get a chip. */
export function DynTable({ rows, title, emptyWhy }: { rows: Record<string, unknown>[]; title: string; emptyWhy: string }) {
  if (!rows.length) return <Empty title={`No ${title}`} why={emptyWhy} />;
  const cols: string[] = [];
  for (const r of rows) for (const k of Object.keys(r)) if (!HIDE.has(k) && !cols.includes(k)) cols.push(k);
  return (
    <div className="overflow-x-auto">
      <table className="dense w-full border-collapse text-xs">
        <thead><tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-muted">{cols.map((c) => <th key={c} className="font-medium">{c.replace(/_/g, " ")}</th>)}<th /></tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i} className="border-b border-border/50 hover:bg-panel2">
            {cols.map((c) => { const v = r[c]; return <td key={c} className={isNum(v as number) ? "mono text-right" : ""} title={v === null || v === undefined ? "Not available from the API" : undefined}>{cell(v)}</td>; })}
            <td>{(Boolean(r.data_class || r.source_id || r.evidence)) && <ProvenanceChip dataClass={(r.data_class as DataClass) ?? null} sourceId={(r.source_id as string) ?? null} evidence={r.evidence as Evidence[] | undefined} title={title} />}</td>
          </tr>))}</tbody>
      </table>
    </div>
  );
}
