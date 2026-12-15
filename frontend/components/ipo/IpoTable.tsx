"use client";
import Link from "next/link";
import type { IPOSummary } from "@/lib/types";
import { Badge } from "../ui";
import { ProvenanceChip } from "../provenance";
import { crore, date, gainClass, inr, isNum, pct, times } from "@/lib/format";
import { cn } from "@/lib/cn";

const dash = (why: string) => <span className="text-muted" title={why}>—</span>;

export const statusTone = (s?: string | null) => (s === "open" ? "pos" : s === "upcoming" || s === "rhp_filed" ? "info" : s === "drhp_filed" ? "warn" : "neutral") as "pos" | "info" | "warn" | "neutral";

export function IpoRowCells({ r }: { r: IPOSummary }) {
  return (
    <>
      <td><Link href={`/company/${r.id}`} className="font-medium text-fg hover:text-accent hover:underline">{r.company_name}</Link>{r.nse_symbol && <span className="mono ml-1 text-muted">{r.nse_symbol}</span>}
        {r.quality_flags && r.quality_flags.length > 0 && <Badge tone="warn" className="ml-1" title={r.quality_flags.join(", ")}>{r.quality_flags.length} flag{r.quality_flags.length > 1 ? "s" : ""}</Badge>}</td>
      <td>{r.status ? <Badge tone={statusTone(r.status)}>{r.status}</Badge> : dash("Status not supplied")}</td>
      <td>{r.sector ?? dash("Sector not classified")}</td>
      <td className="mono">{date(r.listing_date ?? r.open_date)}</td>
      <td className="mono text-right">{isNum(r.issue_price) ? inr(r.issue_price) : isNum(r.price_band_high) ? `${inr(r.price_band_low)}–${inr(r.price_band_high)}` : dash("Price / band not announced or not recorded")}</td>
      <td className="mono text-right">{crore(r.issue_size_cr)}</td>
      <td className="mono text-right">{isNum(r.subscription_total) ? times(r.subscription_total, 1) : dash("No subscription data")}</td>
      <td className={cn("mono text-right", gainClass(r.listing_gain))}>{isNum(r.listing_gain) ? <>{pct(r.listing_gain)}<ProvenanceChip dataClass={r.data_class} sourceId={r.source_id} title={`${r.company_name} listing gain`} /></> : dash("Not listed yet or listing outcome not recorded")}</td>
    </>
  );
}

export const IPO_HEAD = ["Company", "Status", "Sector", "Date", "Price", "Size", "Subs.", "Listing gain"];

export function IpoSimpleTable({ rows }: { rows: IPOSummary[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="dense w-full border-collapse text-xs">
        <thead><tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-muted">
          {IPO_HEAD.map((h, i) => <th key={h} className={cn("px-2 py-1 font-medium", i >= 4 && "text-right")}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((r) => <tr key={r.id} className="border-b border-border/50 hover:bg-panel2"><IpoRowCells r={r} /></tr>)}</tbody>
      </table>
    </div>
  );
}
