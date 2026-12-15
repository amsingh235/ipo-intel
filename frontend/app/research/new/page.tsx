"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Play } from "lucide-react";
import { Button, Card, Field, Input, PageHeader, Select, Badge } from "@/components/ui";
import { IpoPicker } from "@/components/ipo/IpoPicker";
import { useApi } from "@/lib/hooks";
import { api } from "@/lib/api";
import type { Health, IPOSummary } from "@/lib/types";

export default function NewResearch() {
  const router = useRouter();
  const health = useApi<Health>("/api/health");
  const [query, setQuery] = useState("");
  const [ipo, setIpo] = useState<IPOSummary | null>(null);
  const [mode, setMode] = useState<"full" | "code_only" | "external">("full");
  const [budget, setBudget] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const llm = health.data?.llm_configured;

  // "research this IPO" links pass ?ipo=<id>; load that IPO so the run is tied to it (read once on mount).
  useEffect(() => {
    const raw = new URLSearchParams(window.location.search).get("ipo");
    const n = raw ? Number(raw) : NaN;
    if (!Number.isInteger(n)) return;
    api<IPOSummary>(`/api/ipos/${n}`).then((x) => { setIpo(x); setQuery((q) => q || x.company_name); }).catch(() => undefined);
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    const body: Record<string, unknown> = { query: query.trim(), mode };
    if (ipo) body.ipo_id = ipo.id;
    if (budget !== "") body.budget_usd = Number(budget);
    try { const r = await api<{ run_id: number }>("/api/runs", { method: "POST", json: body }); router.push(`/workspace/${r.run_id}`); }
    catch (e2) { setErr(e2 instanceof Error ? e2.message : String(e2)); setBusy(false); }
  };

  return (
    <div className="max-w-4xl space-y-3">
      <PageHeader title="Research New IPO" subtitle="Start a multi-agent research run. Progress is shown live from the backend." />
      <Card title="Claude API status">
        {health.loading && <span className="text-muted">Checking /api/health…</span>}
        {health.error && <span className="text-neg" data-testid="health-error">Backend unreachable ({health.error.message}). A run cannot be started until the API is up.</span>}
        {health.data && (llm ? <Badge tone="pos">Claude API configured: LLM agents will run</Badge> : (
          <div><Badge tone="warn">Claude API not configured</Badge>
            <p className="mt-1 text-muted">LLM tasks will be marked BLOCKED with the reason, and only deterministic code tasks run. Set <span className="mono">ANTHROPIC_API_KEY</span> in the backend environment; this UI never asks for a key.</p></div>))}
        {health.data?.models && <p className="mt-1 text-muted">Models: {Object.entries(health.data.models).map(([k, v]) => `${k}=${v}`).join(" · ")}</p>}
      </Card>
      <form onSubmit={submit} className="space-y-3">
        <Card title="Question">
          <Field label="Research query *" hint="e.g. a company name, or a question about an IPO">
            <Input required value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Assess the listing outlook for …" />
          </Field>
        </Card>
        <div>
          <IpoPicker selected={ipo?.id ?? null} onSelect={setIpo} />
          <div className="mt-1 text-muted">{ipo ? <>Linked IPO: <strong className="text-fg">{ipo.company_name}</strong> (id {ipo.id}) <button type="button" className="text-info underline" onClick={() => setIpo(null)}>clear</button></> : "Optional: link a known IPO so tools can use its stored data."}</div>
        </div>
        <Card title="Options">
          <div className="grid grid-cols-2 gap-3">
            <Field label="Mode" hint={mode === "code_only" ? "Deterministic tasks only; no LLM spend." : mode === "external" ? "Code tasks run now; LLM tasks wait for a Claude Code session (/research-ipo) to work them." : "Code tasks plus LLM agents where the API is configured."}>
              <Select value={mode} onChange={(e) => setMode(e.target.value as "full" | "code_only" | "external")} className="w-full"><option value="full">full</option><option value="code_only">code_only</option><option value="external">external (Claude Code worker)</option></Select>
            </Field>
            <Field label="Budget (USD, optional)" hint="Leave blank to use the backend default.">
              <Input type="number" min="0" step="0.01" value={budget} onChange={(e) => setBudget(e.target.value)} />
            </Field>
          </div>
        </Card>
        {err && <div role="alert" className="rounded border border-neg/50 bg-neg/10 p-2 text-neg">Could not start the run: {err}</div>}
        <Button type="submit" variant="primary" disabled={busy || !query.trim()}><Play size={13} /> {busy ? "Starting…" : "Start run"}</Button>
      </form>
    </div>
  );
}
