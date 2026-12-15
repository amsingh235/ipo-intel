"use client";
import { useEffect, useState } from "react";
import { Async, Badge, Button, Card, Field, Input, KV, PageHeader } from "@/components/ui";
import { useApi } from "@/lib/hooks";
import { api, API_BASE } from "@/lib/api";
import type { Health, SettingsOut } from "@/lib/types";
import { usd, isNum } from "@/lib/format";

function Form({ s, reload }: { s: SettingsOut; reload: () => void }) {
  const [run, setRun] = useState(s.run_budget_usd?.toString() ?? "");
  const [month, setMonth] = useState(s.monthly_budget_usd?.toString() ?? "");
  const [web, setWeb] = useState(!!s.web_research_enabled);
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  useEffect(() => { setRun(s.run_budget_usd?.toString() ?? ""); setMonth(s.monthly_budget_usd?.toString() ?? ""); setWeb(!!s.web_research_enabled); }, [s]);
  const save = async () => {
    const body: Record<string, unknown> = { web_research_enabled: web };
    if (run !== "") body.run_budget_usd = Number(run);
    if (month !== "") body.monthly_budget_usd = Number(month);
    try { await api("/api/settings", { method: "PUT", json: body }); setMsg({ ok: true, t: "Saved." }); reload(); }
    catch (e) { setMsg({ ok: false, t: e instanceof Error ? e.message : String(e) }); }
  };
  return (
    <div className="space-y-3">
      <Card title="Claude API">
        <p>{s.llm_configured ? <Badge tone="pos">configured</Badge> : <Badge tone="warn">not configured</Badge>}</p>
        <p className="mt-1 text-muted">Credentials are read by the backend from its environment (<span className="mono">ANTHROPIC_API_KEY</span>). This UI never asks for, stores or transmits a key.</p>
      </Card>
      <Card title="Models and effort"><KV rows={[...Object.entries(s.models ?? {}).map(([k, v]): [string, string] => [`model.${k}`, v]), ...Object.entries(s.efforts ?? {}).map(([k, v]): [string, string] => [`effort.${k}`, v])]} /></Card>
      <Card title="Budgets">
        <p className="mb-2 text-muted">Month-to-date spend: <span className="mono text-fg">{isNum(s.month_to_date_cost_usd) ? usd(s.month_to_date_cost_usd, 2) : "—"}</span></p>
        <div className="grid max-w-xl grid-cols-2 gap-3">
          <Field label="Per-run budget (USD)"><Input type="number" min="0" step="0.01" value={run} onChange={(e) => setRun(e.target.value)} /></Field>
          <Field label="Monthly budget (USD)"><Input type="number" min="0" step="0.01" value={month} onChange={(e) => setMonth(e.target.value)} /></Field>
        </div>
        <label className="mt-3 flex items-center gap-2"><input type="checkbox" checked={web} onChange={(e) => setWeb(e.target.checked)} /> Allow web research (Claude server-side web_search / web_fetch)</label>
        <div className="mt-3 flex items-center gap-3"><Button variant="primary" onClick={save}>Save</Button>{msg && <span className={msg.ok ? "text-pos" : "text-neg"}>{msg.t}</span>}</div>
      </Card>
    </div>
  );
}

export default function Settings() {
  const st = useApi<SettingsOut>("/api/settings");
  const health = useApi<Health>("/api/health");
  return (
    <div className="space-y-3">
      <PageHeader title="Settings" subtitle="Backend-held configuration. No secrets are entered here." />
      <Card title="Connection"><KV rows={[["API base", API_BASE], ["Status", health.data ? `${health.data.status} · v${health.data.version ?? "?"}` : health.error ? `unreachable: ${health.error.message}` : "checking…"]]} /></Card>
      <Async state={st} what="settings">{(s) => <Form s={s} reload={st.reload} />}</Async>
    </div>
  );
}
