"use client";
import { PageHeader, Async } from "@/components/ui";
import { WithIpo } from "@/components/ipo/IpoPicker";
import { ValuationBody } from "@/components/company/Tabs";
import { useApi } from "@/lib/hooks";
import type { ValuationOut } from "@/lib/types";

function V({ id }: { id: number }) { const st = useApi<ValuationOut>(`/api/ipos/${id}/valuation`); return <Async state={st} what="valuation">{(v) => <ValuationBody v={v} />}</Async>; }
export default function ValuationLab() {
  return (<div><PageHeader title="Valuation Lab" subtitle="Multiples at the price band, formula and inputs shown, null when inputs are missing." /><WithIpo>{(id) => <V id={id} />}</WithIpo></div>);
}
