"use client";
import { useState } from "react";
import Link from "next/link";
import { Radar } from "lucide-react";
import { Async, Badge, Button, Card, Empty, Field, Input, PageHeader, Select } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import { api, ApiError } from "@/lib/api";
import type { Dashboard, Health, IPODetail } from "@/lib/types";
import { IpoSimpleTable } from "@/components/ipo/IpoTable";

function Discover() {
  const health = useApi<Health>("/api/health");
  const [busy, setBusy] = useState(false);
  const [runId, setRunId] = useState<number | null>(null);
  const [err, setErr] = useState<ApiError | null>(null);
  const go = async () => {
    setBusy(true); setErr(null); setRunId(null);
    try { const r = await api<{ run_id: number }>("/api/discover/upcoming", { method: "POST" }); setRunId(r.run_id); }
    catch (e) { setErr(e instanceof ApiError ? e : new ApiError(String(e), 0)); }
    finally { setBusy(false); }
  };
  return (
    <Card title="Discover upcoming IPOs (web research agent)">
      <p className="mb-2 text-muted">Starts a research run that uses Claude&apos;s server-side web search to find current and upcoming mainboard IPOs. Results are tagged AI / unverified until checked against filings.</p>
      {health.data && !health.data.llm_configured && <p className="mb-2 rounded border border-warn/50 bg-warn/10 p-2 text-warn">The Claude API is not configured on the backend, so discovery will be refused (HTTP 409). You can still add an IPO manually below.</p>}
      <div className="flex items-center gap-3">
        <Button variant="primary" onClick={go} disabled={busy}><Radar size={13} /> {busy ? "Starting…" : "Discover upcoming IPOs"}</Button>
        {runId !== null && <span>Started run <Link className="text-info underline" href={`/workspace/${runId}`}>#{runId}</Link></span>}
      </div>
      {err && <div role="alert" className="mt-2 rounded border border-neg/50 bg-neg/10 p-2 text-neg" data-testid="discover-error">{err.status === 409 ? "Discovery refused (409): " : err.status === 0 ? "Backend unreachable: " : `Failed (HTTP ${err.status}): `}{err.message}</div>}
    </Card>
  );
}

const EMPTY = { company_name: "", board: "mainboard", sector: "", status: "upcoming", open_date: "", close_date: "", listing_date: "", price_band_low: "", price_band_high: "", issue_size_cr: "", lot_size: "", fresh_issue_cr: "", ofs_cr: "" };

function Manual({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState<IPODetail | null>(null);
  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null); setOk(null);
    // Only send what the user typed. Blank fields are omitted (null), never defaulted to 0.
    const body: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(f)) {
      if (v === "") continue;
      body[k] = ["price_band_low", "price_band_high", "issue_size_cr", "lot_size", "fresh_issue_cr", "ofs_cr"].includes(k) ? Number(v) : v;
    }
    try { setOk(await api<IPODetail>("/api/ipos", { method: "POST", json: body })); setF(EMPTY); onDone(); }
    catch (e2) { setErr(e2 instanceof Error ? e2.message : String(e2)); }
    finally { setBusy(false); }
  };
  return (
    <Card title="Add an upcoming IPO manually">
      <p className="mb-2 text-muted">Stored as <Badge tone="neutral">Unverified</Badge> from source <span className="mono">manual_entry</span>. Leave unknown fields blank; they stay null.</p>
      <form onSubmit={submit} className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <div className="col-span-2"><Field label="Company name *"><Input required value={f.company_name} onChange={set("company_name")} /></Field></div>
        <Field label="Board"><Select value={f.board} onChange={set("board")} className="w-full"><option>mainboard</option><option>sme</option></Select></Field>
        <Field label="Status"><Select value={f.status} onChange={set("status")} className="w-full">{["drhp_filed", "rhp_filed", "upcoming", "open", "closed"].map((s) => <option key={s}>{s}</option>)}</Select></Field>
        <Field label="Sector"><Input value={f.sector} onChange={set("sector")} /></Field>
        <Field label="Open date"><Input type="date" value={f.open_date} onChange={set("open_date")} /></Field>
        <Field label="Close date"><Input type="date" value={f.close_date} onChange={set("close_date")} /></Field>
        <Field label="Listing date"><Input type="date" value={f.listing_date} onChange={set("listing_date")} /></Field>
        <Field label="Price band low (₹)"><Input type="number" step="any" min="0" value={f.price_band_low} onChange={set("price_band_low")} /></Field>
        <Field label="Price band high (₹)"><Input type="number" step="any" min="0" value={f.price_band_high} onChange={set("price_band_high")} /></Field>
        <Field label="Issue size (₹ cr)"><Input type="number" step="any" min="0" value={f.issue_size_cr} onChange={set("issue_size_cr")} /></Field>
        <Field label="Lot size"><Input type="number" step="1" min="0" value={f.lot_size} onChange={set("lot_size")} /></Field>
        <Field label="Fresh issue (₹ cr)"><Input type="number" step="any" min="0" value={f.fresh_issue_cr} onChange={set("fresh_issue_cr")} /></Field>
        <Field label="Offer for sale (₹ cr)"><Input type="number" step="any" min="0" value={f.ofs_cr} onChange={set("ofs_cr")} /></Field>
        <div className="col-span-2 flex items-end md:col-span-4"><Button type="submit" variant="primary" disabled={busy || !f.company_name.trim()}>{busy ? "Saving…" : "Add IPO"}</Button></div>
      </form>
      {err && <div role="alert" className="mt-2 rounded border border-neg/50 bg-neg/10 p-2 text-neg">Could not save: {err}</div>}
      {ok && <div className="mt-2 rounded border border-pos/50 bg-pos/10 p-2 text-pos">Saved <Link className="underline" href={`/company/${ok.id}`}>{ok.company_name}</Link> (id {ok.id}).</div>}
    </Card>
  );
}

export default function Pipeline() {
  const st = useApi<Dashboard>("/api/dashboard");
  return (
    <div className="space-y-3">
      <PageHeader title="IPO Pipeline" subtitle="Upcoming and current issues (DRHP filed, RHP filed, upcoming, open, closed)." />
      <Card title="Pipeline">
        <Async state={st} what="pipeline">{(d) => d.pipeline?.length ? <IpoSimpleTable rows={d.pipeline} /> : <Empty title="No upcoming or current IPOs recorded" why="Nothing is shown rather than guessed. Use the discovery agent (requires the Claude API) or add one manually below." />}</Async>
      </Card>
      <Discover />
      <Manual onDone={st.reload} />
    </div>
  );
}
