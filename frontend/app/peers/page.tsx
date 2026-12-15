"use client";
import { PageHeader, Async, Card, KV } from "@/components/ui";
import { WithIpo } from "@/components/ipo/IpoPicker";
import { DynTable } from "@/components/DynTable";
import { flatten } from "@/components/prediction/PredictionView";
import { useApi } from "@/lib/hooks";
import type { ValuationOut } from "@/lib/types";

function P({ id }: { id: number }) {
  const st = useApi<ValuationOut>(`/api/ipos/${id}/valuation`);
  return <Async state={st} what="peers">{(v) => (
    <div className="space-y-3">
      <Card title="Peer set"><DynTable rows={(v.peers ?? []) as Record<string, unknown>[]} title="peers" emptyWhy="No peer set is recorded for this IPO. Peers must be sourced from filings or research; none are invented." /></Card>
      {v.comparison && <Card title="Target vs peer median (premium / discount)"><KV rows={flatten(v.comparison)} /></Card>}
    </div>)}</Async>;
}
export default function Peers() {
  return (<div><PageHeader title="Peer Comparison" subtitle="Listed peers and the target's premium or discount to their median." /><WithIpo>{(id) => <P id={id} />}</WithIpo></div>);
}
