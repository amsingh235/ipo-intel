"use client";
import { useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { Async, Badge, PageHeader, Tabs } from "@/components/ui";
import { COMPANY_TABS, TabBody, type CompanyTab } from "@/components/company/Tabs";
import { useApi } from "@/lib/hooks";
import type { IPODetail } from "@/lib/types";

export default function Company() {
  const { id } = useParams<{ id: string }>();
  const nid = Number(id);
  const st = useApi<IPODetail>(Number.isInteger(nid) ? `/api/ipos/${nid}` : null);
  const [tab, setTab] = useState<CompanyTab>("overview");
  return (
    <Async state={st} what="company">
      {(d) => (
        <div className="space-y-3">
          <PageHeader title={<>{d.company_name} {d.nse_symbol && <span className="mono text-muted">{d.nse_symbol}</span>}</>}
            subtitle={<span className="flex items-center gap-2">{d.status && <Badge>{d.status}</Badge>}{d.sector ?? "sector unclassified"} · <Link className="text-info underline" href={`/research/new?ipo=${d.id}`}>research this IPO</Link></span>} />
          <Tabs tabs={COMPANY_TABS.map(([i, l]) => ({ id: i, label: l }))} value={tab} onChange={setTab} />
          <TabBody tab={tab} d={d} onSaved={st.reload} />
        </div>
      )}
    </Async>
  );
}
