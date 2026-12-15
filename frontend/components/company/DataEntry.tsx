"use client";
import { useState } from "react";
import { Badge, Button, Card, Field, Input, Select } from "../ui";
import { api, API_BASE, ApiError } from "@/lib/api";
import type { IPODetail } from "@/lib/types";

/** Manual data entry for an IPO being studied. Every value is stored as 'unverified' with source
 *  'manual_entry' (GMP is always grade D). Nothing is defaulted: blank fields are not sent. */

function Result({ ok, err }: { ok: string | null; err: string | null }) {
  if (err) return <p role="alert" className="mt-2 rounded border border-neg/50 bg-neg/10 p-2 text-neg">{err}</p>;
  if (ok) return <p className="mt-2 rounded border border-pos/50 bg-pos/10 p-2 text-pos">{ok}</p>;
  return null;
}

const msg = (e: unknown) => (e instanceof ApiError ? `HTTP ${e.status || "—"}: ${e.message}` : e instanceof Error ? e.message : String(e));

function Subscription({ d, onSaved }: { d: IPODetail; onSaved: () => void }) {
  const [f, setF] = useState({ category: "total", times_subscribed: "", applications: "", is_final: "false", issue_day: "", as_of: "" });
  const [ok, setOk] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const final = f.is_final === "true";
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setOk(null); setErr(null);
    const body: Record<string, unknown> = { category: f.category, times_subscribed: Number(f.times_subscribed), is_final: final };
    if (f.applications !== "") body.applications = Number(f.applications);
    if (!final && f.issue_day !== "") body.issue_day = Number(f.issue_day);
    if (f.as_of !== "") body.as_of = new Date(f.as_of).toISOString();
    try { await api(`/api/ipos/${d.id}/subscription`, { method: "POST", json: body }); setOk("Saved as unverified manual entry."); onSaved(); }
    catch (e2) { setErr(msg(e2)); } finally { setBusy(false); }
  };
  return (
    <Card title="Subscription snapshot" actions={<Badge tone="warn">stored as unverified</Badge>}>
      <form onSubmit={submit} className="grid grid-cols-2 gap-2 md:grid-cols-3">
        <Field label="Category"><Select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
          {["total", "qib", "nii", "bnii", "snii", "retail", "employee", "shareholder"].map((c) => <option key={c}>{c}</option>)}</Select></Field>
        <Field label="Times subscribed *"><Input required inputMode="decimal" value={f.times_subscribed} onChange={(e) => setF({ ...f, times_subscribed: e.target.value })} /></Field>
        <Field label="Applications" hint="optional"><Input inputMode="numeric" value={f.applications} onChange={(e) => setF({ ...f, applications: e.target.value })} /></Field>
        <Field label="Final reading?" hint="Final = exchange's end-of-issue figure (no day number)"><Select value={f.is_final} onChange={(e) => setF({ ...f, is_final: e.target.value })}>
          <option value="false">no (day-wise)</option><option value="true">yes (final)</option></Select></Field>
        {!final && <Field label="Issue day" hint="1, 2, 3…"><Input inputMode="numeric" value={f.issue_day} onChange={(e) => setF({ ...f, issue_day: e.target.value })} /></Field>}
        <Field label="As of *" hint="when the exchange published it (your local time)"><Input required type="datetime-local" value={f.as_of} onChange={(e) => setF({ ...f, as_of: e.target.value })} /></Field>
        <div className="col-span-full"><Button variant="primary" disabled={busy || f.times_subscribed === "" || f.as_of === ""}>Save snapshot</Button>
          <span className="ml-2 text-[11px] text-muted">Stage B needs a final <span className="mono">total</span> reading.</span></div>
      </form>
      <Result ok={ok} err={err} />
    </Card>
  );
}

function GMP({ d, onSaved }: { d: IPODetail; onSaved: () => void }) {
  const [f, setF] = useState({ observed_on: "", gmp_low: "", gmp_high: "", tracker: "", timing: "post_close", issue_price_ref: "" });
  const [ok, setOk] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setOk(null); setErr(null);
    const body: Record<string, unknown> = { observed_on: f.observed_on, tracker: f.tracker, timing: f.timing };
    if (f.gmp_low !== "") body.gmp_low = Number(f.gmp_low);
    if (f.gmp_high !== "") body.gmp_high = Number(f.gmp_high);
    if (f.issue_price_ref !== "") body.issue_price_ref = Number(f.issue_price_ref);
    try { await api(`/api/ipos/${d.id}/gmp`, { method: "POST", json: body }); setOk("Saved as an unofficial grade-D quote."); onSaved(); }
    catch (e2) { setErr(msg(e2)); } finally { setBusy(false); }
  };
  return (
    <Card title="Grey-market premium quote" actions={<Badge tone="warn">unofficial · grade D</Badge>}>
      <p className="mb-2 text-[11px] text-muted">Record one row per tracker per day. GMP is an unregulated quote; it is shown beside the model, never blended silently.</p>
      <form onSubmit={submit} className="grid grid-cols-2 gap-2 md:grid-cols-3">
        <Field label="Observed on *"><Input required type="date" value={f.observed_on} onChange={(e) => setF({ ...f, observed_on: e.target.value })} /></Field>
        <Field label="Tracker *" hint="where the quote came from"><Input required value={f.tracker} onChange={(e) => setF({ ...f, tracker: e.target.value })} /></Field>
        <Field label="Timing"><Select value={f.timing} onChange={(e) => setF({ ...f, timing: e.target.value })}>
          {["pre_open", "bidding", "post_close", "listing_eve", "unknown"].map((t) => <option key={t}>{t}</option>)}</Select></Field>
        <Field label="GMP low (₹) *" hint="or the single quoted number"><Input required inputMode="decimal" value={f.gmp_low} onChange={(e) => setF({ ...f, gmp_low: e.target.value })} /></Field>
        <Field label="GMP high (₹)" hint="blank if a single number"><Input inputMode="decimal" value={f.gmp_high} onChange={(e) => setF({ ...f, gmp_high: e.target.value })} /></Field>
        <Field label="Reference price (₹)" hint={`blank = issue price / upper band (${d.issue_price ?? d.price_band_high ?? "not set"})`}><Input inputMode="decimal" value={f.issue_price_ref} onChange={(e) => setF({ ...f, issue_price_ref: e.target.value })} /></Field>
        <div className="col-span-full"><Button variant="primary" disabled={busy || f.gmp_low === ""}>Save quote</Button></div>
      </form>
      <Result ok={ok} err={err} />
    </Card>
  );
}

function Upload({ d, onSaved }: { d: IPODetail; onSaved: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [docType, setDocType] = useState("RHP");
  const [ok, setOk] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); if (!file) return;
    setBusy(true); setOk(null); setErr(null);
    const fd = new FormData(); fd.append("file", file); fd.append("doc_type", docType);
    try {
      const r = await fetch(`${API_BASE}/api/ipos/${d.id}/documents`, { method: "POST", body: fd });
      const j = await r.json().catch(() => null);
      if (!r.ok) throw new ApiError((j && typeof j.detail === "string" ? j.detail : `${r.status} ${r.statusText}`), r.status);
      setOk(`Ingested document ${j.document_id}: ${j.n_pages} pages, ${(j.sections ?? []).length} sections detected.`); onSaved();
    } catch (e2) { setErr(e2 instanceof TypeError ? `Cannot reach the API at ${API_BASE}.` : msg(e2)); } finally { setBusy(false); }
  };
  return (
    <Card title="Offer document (DRHP / RHP PDF)">
      <p className="mb-2 text-[11px] text-muted">Download the document yourself from SEBI, the exchange or the lead manager. The platform does not scrape those sites. Pages are stored for citation and quote verification.</p>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
        <Field label="Type"><Select value={docType} onChange={(e) => setDocType(e.target.value)}>
          {["RHP", "DRHP", "prospectus", "addendum", "anchor", "basis_of_allotment", "annual_report", "presentation", "other"].map((t) => <option key={t}>{t}</option>)}</Select></Field>
        <Field label="PDF *"><Input type="file" accept="application/pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
        <Button variant="primary" disabled={busy || !file}>{busy ? "Ingesting…" : "Upload and ingest"}</Button>
      </form>
      <Result ok={ok} err={err} />
    </Card>
  );
}

export function DataEntry({ d, onSaved }: { d: IPODetail; onSaved: () => void }) {
  return (
    <div className="space-y-3">
      <Upload d={d} onSaved={onSaved} />
      <Subscription d={d} onSaved={onSaved} />
      <GMP d={d} onSaved={onSaved} />
    </div>
  );
}
