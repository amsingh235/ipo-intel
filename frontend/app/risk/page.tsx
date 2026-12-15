"use client";
import { PageHeader, Async } from "@/components/ui";
import { WithIpo } from "@/components/ipo/IpoPicker";
import { RiskBody } from "@/components/company/Tabs";
import { useApi } from "@/lib/hooks";
import type { RiskOut } from "@/lib/types";

function R({ id }: { id: number }) { const st = useApi<RiskOut>(`/api/ipos/${id}/risk`); return <Async state={st} what="risk">{(r) => <RiskBody r={r} />}</Async>; }
export default function Risk() {
  return (<div><PageHeader title="Risk Intelligence" subtitle="Rule-based red flags (rf:v1) and agent risk findings, each with evidence." /><WithIpo>{(id) => <R id={id} />}</WithIpo></div>);
}
