"use client";
import { Suspense, useState, type ReactNode } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { useApi, useDebounced } from "@/lib/hooks";
import { qs } from "@/lib/api";
import type { IPOSummary, Paged } from "@/lib/types";
import { Input, Loading, ErrorBox, Empty } from "../ui";
import { cn } from "@/lib/cn";
import { date } from "@/lib/format";

/** Search box + result list; selecting sets ?ipo=<id> in the URL. */
export function IpoPicker({ selected, onSelect }: { selected: number | null; onSelect?: (i: IPOSummary) => void }) {
  const router = useRouter();
  const path = usePathname();
  const [q, setQ] = useState("");
  const dq = useDebounced(q, 300);
  const st = useApi<Paged<IPOSummary>>(`/api/ipos${qs({ q: dq, page_size: 12, sort: "listing_date", order: "desc" })}`);
  return (
    <div className="rounded border border-border bg-panel p-3">
      <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Select an IPO</div>
      <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search company name…" aria-label="Search IPOs" />
      <div className="mt-2 max-h-48 overflow-y-auto">
        {st.loading && !st.data && <Loading what="IPOs" />}
        {st.error && <ErrorBox error={st.error} what="IPO list" retry={st.reload} />}
        {st.data && st.data.items.length === 0 && <Empty title="No IPOs match" why={q ? `No IPO name contains “${q}”.` : "The IPO table is empty. Load the historical dataset into the database (scripts/load_db.py)."} />}
        {st.data?.items.map((i) => (
          <button key={i.id} onClick={() => (onSelect ? onSelect(i) : router.replace(`${path}?ipo=${i.id}`))}
            className={cn("flex w-full items-center justify-between rounded px-2 py-1 text-left hover:bg-panel2", selected === i.id && "bg-panel2 text-accent")}>
            <span>{i.company_name}</span><span className="mono text-muted">{i.status ?? ""} {date(i.listing_date ?? i.open_date)}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** Page scaffold for "pick an IPO then show X". */
function Inner({ children }: { children: (id: number) => ReactNode }) {
  const sp = useSearchParams();
  const raw = sp.get("ipo");
  const id = raw && /^\d+$/.test(raw) ? Number(raw) : null;
  return (
    <div className="space-y-3">
      <IpoPicker selected={id} />
      {id === null ? <Empty title="No IPO selected" why="Pick an IPO above (or press Ctrl+K and search). Nothing is shown until one is selected." /> : <>
        <div className="text-muted">IPO #{id} · <Link className="text-info underline" href={`/company/${id}`}>open Company Intelligence</Link></div>
        {children(id)}
      </>}
    </div>
  );
}
export function WithIpo({ children }: { children: (id: number) => ReactNode }) {
  return <Suspense fallback={<Loading what="page" />}><Inner>{children}</Inner></Suspense>;
}
