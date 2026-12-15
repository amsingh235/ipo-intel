"use client";
import { useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { Async, Button, Card, Empty, ErrorBox, Input, Loading, PageHeader, Select } from "@/components/ui";
import { useApi, useDebounced } from "@/lib/hooks";
import { qs } from "@/lib/api";
import type { HistoryStat, IPOSummary, Paged } from "@/lib/types";
import { IPO_HEAD, IpoRowCells } from "@/components/ipo/IpoTable";
import { GroupStatChart } from "@/components/charts/StatsCharts";
import { cn } from "@/lib/cn";
import { int } from "@/lib/format";

const SORTABLE: Record<string, string> = { Date: "listing_date", Size: "issue_size", "Listing gain": "listing_gain" };
const PAGE_SIZES = [25, 50, 100];

export default function History() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [year, setYear] = useState("");
  const [sector, setSector] = useState("");
  const [board, setBoard] = useState("");
  const [sort, setSort] = useState("listing_date");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const dq = useDebounced(q, 350);
  const dsector = useDebounced(sector, 350);
  const dyear = useDebounced(year, 350);

  const list = useApi<Paged<IPOSummary>>(`/api/ipos${qs({ q: dq, status, year: dyear, sector: dsector, board, sort, order, page, page_size: pageSize })}`);
  const byYear = useApi<HistoryStat[]>("/api/history/stats?group_by=year");
  const bySector = useApi<HistoryStat[]>("/api/history/stats?group_by=sector");
  const reset = <T,>(set: (v: T) => void) => (v: T) => { set(v); setPage(1); };
  const toggleSort = (key: string) => { if (sort === key) setOrder(order === "asc" ? "desc" : "asc"); else { setSort(key); setOrder("desc"); } setPage(1); };
  const total = list.data?.total ?? null;
  const pages = total !== null ? Math.max(1, Math.ceil(total / pageSize)) : null;

  return (
    <div className="space-y-3">
      <PageHeader title="Historical IPO Database" subtitle="Server-side filtering, sorting and pagination over /api/ipos." />
      <div className="grid gap-3 lg:grid-cols-2">
        <Card title="Median listing gain and share opening above issue, by year"><Async state={byYear} what="year statistics">{(rows) => <GroupStatChart rows={rows.map((r) => ({ label: String(r.group), n: r.n, median: r.median_gain, share: r.share_open_above_issue }))} />}</Async></Card>
        <Card title="By sector"><Async state={bySector} what="sector statistics">{(rows) => <GroupStatChart rotate={35} rows={rows.map((r) => ({ label: String(r.group), n: r.n, median: r.median_gain, share: r.share_open_above_issue }))} />}</Async></Card>
      </div>
      <Card pad={false}>
        <div className="flex flex-wrap items-end gap-2 border-b border-border p-3">
          <label className="w-56"><span className="block text-[11px] uppercase text-muted">Company</span><Input value={q} onChange={(e) => reset(setQ)(e.target.value)} placeholder="name contains…" /></label>
          <label><span className="block text-[11px] uppercase text-muted">Status</span>
            <Select value={status} onChange={(e) => reset(setStatus)(e.target.value)}><option value="">any</option>{["listed", "open", "closed", "upcoming", "rhp_filed", "drhp_filed", "withdrawn"].map((s) => <option key={s}>{s}</option>)}</Select></label>
          <label className="w-24"><span className="block text-[11px] uppercase text-muted">Year</span><Input inputMode="numeric" value={year} onChange={(e) => reset(setYear)(e.target.value.replace(/\D/g, "").slice(0, 4))} placeholder="year" /></label>
          <label className="w-44"><span className="block text-[11px] uppercase text-muted">Sector</span><Input value={sector} onChange={(e) => reset(setSector)(e.target.value)} placeholder="sector…" /></label>
          <label><span className="block text-[11px] uppercase text-muted">Board</span>
            <Select value={board} onChange={(e) => reset(setBoard)(e.target.value)}><option value="">any</option><option>mainboard</option><option>sme</option></Select></label>
          <div className="ml-auto text-muted">{total !== null ? `${int(total)} IPOs` : ""}</div>
        </div>
        {list.loading && !list.data && <div className="p-3"><Loading what="IPOs" /></div>}
        {list.error && <div className="p-3"><ErrorBox error={list.error} what="the IPO table" retry={list.reload} /></div>}
        {list.data && list.data.items.length === 0 && <div className="p-3"><Empty title="No IPOs match these filters" why={total === 0 && !q && !status && !year && !sector && !board ? "The IPO table is empty. Run scripts/load_db.py to load the historical dataset." : "Loosen the filters."} /></div>}
        {list.data && list.data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="dense w-full border-collapse text-xs">
              <thead><tr className="border-b border-border text-left text-[11px] uppercase tracking-wider text-muted">
                {IPO_HEAD.map((h, i) => {
                  const key = SORTABLE[h];
                  return <th key={h} className={cn("font-medium", i >= 4 && "text-right")}>
                    {key ? <button onClick={() => toggleSort(key)} className="inline-flex items-center gap-1 uppercase hover:text-fg">{h}{sort === key && (order === "asc" ? <ArrowUp size={11} /> : <ArrowDown size={11} />)}</button> : h}</th>;
                })}</tr></thead>
              <tbody>{list.data.items.map((r) => <tr key={r.id} className="border-b border-border/50 hover:bg-panel2"><IpoRowCells r={r} /></tr>)}</tbody>
            </table>
          </div>
        )}
        <div className="flex items-center justify-between gap-2 border-t border-border p-2">
          <div className="flex items-center gap-2 text-muted">Rows <Select value={pageSize} onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1); }}>{PAGE_SIZES.map((s) => <option key={s}>{s}</option>)}</Select></div>
          <div className="flex items-center gap-2">
            <Button disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev</Button>
            <span className="mono">{page}{pages !== null ? ` / ${pages}` : ""}</span>
            <Button disabled={pages === null || page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
