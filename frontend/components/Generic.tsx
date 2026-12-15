"use client";
import { DynTable } from "./DynTable";
import { DASH } from "@/lib/format";

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

/** Renders arbitrary JSON from the API honestly: tables for row arrays, nested sections for objects, null as —. */
export function Generic({ value, depth = 0, name = "value" }: { value: unknown; depth?: number; name?: string }) {
  if (value === null || value === undefined) return <span className="text-muted" title="Not provided by the API">{DASH}</span>;
  if (typeof value === "number") return <span className="mono">{Number.isInteger(value) ? value : value.toFixed(4)}</span>;
  if (typeof value === "string" || typeof value === "boolean") return <span>{String(value)}</span>;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-muted">empty</span>;
    if (value.every(isObj)) return <DynTable rows={value as Record<string, unknown>[]} title={name} emptyWhy="" />;
    return <span className="mono">{value.map((v) => (typeof v === "number" ? v.toFixed(4) : String(v))).join(", ")}</span>;
  }
  const entries = Object.entries(value as Record<string, unknown>);
  if (!entries.length) return <span className="text-muted">empty</span>;
  return (
    <div className={depth ? "ml-3 border-l border-border pl-3" : ""}>
      {entries.map(([k, v]) => {
        const complex = isObj(v) || (Array.isArray(v) && v.length > 0 && v.every(isObj));
        return (
          <div key={k} className={complex ? "my-2" : "flex gap-3 py-0.5"}>
            <div className={complex ? "text-[11px] font-semibold uppercase tracking-wider text-muted" : "w-56 shrink-0 text-muted"}>{k.replace(/_/g, " ")}</div>
            <div className="min-w-0"><Generic value={v} depth={depth + 1} name={k} /></div>
          </div>
        );
      })}
    </div>
  );
}
