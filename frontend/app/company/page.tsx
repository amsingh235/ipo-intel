"use client";
import { useState } from "react";
import { Async, Card, Empty, Input, PageHeader } from "@/components/ui";
import { useApi, useDebounced } from "@/lib/hooks";
import { qs } from "@/lib/api";
import type { IPOSummary, Paged } from "@/lib/types";
import { IpoSimpleTable } from "@/components/ipo/IpoTable";

export default function CompanyIndex() {
  const [q, setQ] = useState("");
  const dq = useDebounced(q, 300);
  const st = useApi<Paged<IPOSummary>>(`/api/ipos${qs({ q: dq, page_size: 30, sort: "listing_date", order: "desc" })}`);
  return (
    <div className="space-y-3">
      <PageHeader title="Company Intelligence" subtitle="Search an IPO to open its research workspace." />
      <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search company name…" className="max-w-md" aria-label="Search companies" />
      <Card><Async state={st} what="IPOs">{(d) => d.items.length ? <IpoSimpleTable rows={d.items} /> : <Empty title="No IPO found" why={q ? `Nothing matches “${q}”.` : "The IPO table is empty."} />}</Async></Card>
    </div>
  );
}
