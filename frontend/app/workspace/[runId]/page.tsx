"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { OctagonX, Wifi, WifiOff } from "lucide-react";
import { Async, Badge, Button, Card, Empty, PageHeader, Stat } from "@/components/ui";
import { TaskGraph } from "@/components/workspace/Graph";
import { AgentPanel } from "@/components/workspace/AgentPanel";
import { Timeline } from "@/components/workspace/Timeline";
import { FINISHED, LOUD } from "@/components/workspace/status";
import { useApi } from "@/lib/hooks";
import { api } from "@/lib/api";
import { subscribeRunEvents, type StreamMode } from "@/lib/sse";
import type { Health, RunDetail, RunEvent } from "@/lib/types";
import { ageSeconds, datetime, int, pct, usd, isNum } from "@/lib/format";

const TERMINAL_RUN = ["completed", "failed", "cancelled", "succeeded", "partial", "blocked"];

export default function RunPage() {
  const { runId } = useParams<{ runId: string }>();
  const id = Number(runId);
  const valid = Number.isInteger(id) && id > 0;
  const run = useApi<RunDetail>(valid ? `/api/runs/${id}` : null);
  const health = useApi<Health>("/api/health");
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [mode, setMode] = useState<StreamMode>("connecting");
  const [streamErr, setStreamErr] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [cancelMsg, setCancelMsg] = useState<string | null>(null);
  const reload = run.reload; // stable (useCallback)
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Real event stream (SSE with Last-Event-ID resume; polling fallback). Each event triggers a debounced refetch of the run
  // so task state always comes from the API, never from client-side guessing.
  useEffect(() => {
    if (!valid) return;
    setEvents([]);
    const h = subscribeRunEvents(id, {
      onEvent: (e) => {
        setEvents((prev) => (prev.some((x) => x.id === e.id) ? prev : [...prev, e]));
        if (debounce.current) clearTimeout(debounce.current);
        debounce.current = setTimeout(() => reload(), 400);
      },
      onMode: setMode,
      onError: setStreamErr,
    });
    return () => { h.close(); if (debounce.current) clearTimeout(debounce.current); };
  }, [id, valid, reload]);

  // Clock used only to display ages (elapsed time since a real event); it never advances progress.
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 5000); return () => clearInterval(t); }, []);

  const lastEventByTask = useMemo(() => {
    const m = new Map<string, string>();
    for (const e of events) if (e.task_key) m.set(e.task_key, e.ts);
    return m;
  }, [events]);

  const cancel = async () => {
    setCancelMsg(null);
    try { const r = await api<{ status: string }>(`/api/runs/${id}/cancel`, { method: "POST" }); setCancelMsg(`Cancel requested: ${r.status}`); run.reload(); }
    catch (e) { setCancelMsg(`Cancel failed: ${e instanceof Error ? e.message : String(e)}`); }
  };

  if (!valid) return <Empty title="Invalid run id" why={`“${runId}” is not a run id.`} />;

  return (
    <div>
      <PageHeader title={<>Live Agent Workspace <span className="mono text-muted">run #{id}</span></>} subtitle={<Link href="/workspace" className="text-info underline">all runs</Link>} />
      <Async state={run} what="run">
        {(r) => {
          const total = r.tasks.reduce((s, t) => s + (t.weight || 0), 0);
          const done = r.tasks.filter((t) => FINISHED.includes(t.status)).reduce((s, t) => s + (t.weight || 0), 0);
          const frac = total > 0 ? done / total : null;
          const blockedLlm = r.tasks.filter((t) => t.status === "blocked" && t.executor === "llm");
          const loudTasks = r.tasks.filter((t) => LOUD.includes(t.status));
          const selTask = r.tasks.find((t) => t.key === sel) ?? null;
          const finished = TERMINAL_RUN.includes(r.status);
          const external = r.mode === "external";   // LLM tasks are done by a Claude Code session, not the API
          const noLlm = !external && health.data && !health.data.llm_configured;
          return (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={r.status === "running" ? "info" : r.status === "failed" ? "neg" : r.status === "completed" ? "pos" : "neutral"}>run {r.status}</Badge>
                <Badge title={r.planner === "llm" ? "Plan proposed by the Claude orchestrator" : "Plan built by deterministic rules (no LLM planner)"}>planner: {r.planner ?? "unknown"}</Badge>
                <Badge>{r.mode}</Badge>
                <span className="text-muted">“{r.query}”{r.company_name ? ` · ${r.company_name}` : ""}</span>
                <span className="ml-auto flex items-center gap-2">
                  <span className="flex items-center gap-1 text-muted" data-testid="stream-mode">{mode === "sse" ? <Wifi size={13} className="text-pos" /> : <WifiOff size={13} />} stream: {mode}</span>
                  {!finished && <Button variant="danger" onClick={cancel}><OctagonX size={13} /> Cancel run</Button>}
                  {r.report_id && <Link className="text-info underline" href={`/reports/${r.report_id}`}>report</Link>}
                </span>
              </div>
              {cancelMsg && <div className="text-muted">{cancelMsg}</div>}
              {streamErr && <div className="rounded border border-warn/50 bg-warn/10 p-2 text-warn">{streamErr}</div>}
              {r.error && (r.status === "partial" && !r.tasks.some((t) => ["failed", "stalled"].includes(t.status))
                ? <div role="status" className="rounded-md border-2 border-warn bg-warn/10 p-3 font-medium text-warn">Run completed with gaps: {r.error}. Skipped tasks lacked input data; see each task for the reason.</div>
                : <div role="alert" className="rounded-md border-2 border-neg bg-neg/10 p-3 font-medium text-neg">Run error: {r.error}</div>)}
              {external && (
                <div className="rounded border-2 border-info bg-info/10 p-3" data-testid="external-banner">
                  <div className="font-semibold text-info">External worker mode: LLM tasks are performed by a Claude Code session.</div>
                  <p className="text-fg/80">A task shows RUNNING only after the worker claims it; it is BLOCKED (awaiting worker) until then and STALLED if the worker goes silent. Every submitted quote is string-matched against the stored page text. Token usage of the Claude Code session is not metered by the platform.</p>
                </div>
              )}
              {(blockedLlm.length > 0 || noLlm) && (
                <div role="alert" className="rounded border-2 border-warn bg-warn/10 p-3" data-testid="llm-banner">
                  <div className="font-semibold text-warn">{noLlm ? "Claude API not configured — code-only tasks ran." : `${blockedLlm.length} LLM task(s) blocked.`}</div>
                  <p className="text-fg/80">{noLlm ? "Tasks that need the model are shown as BLOCKED rather than running. Set ANTHROPIC_API_KEY in the backend environment (never in this UI) to enable them." : "See each blocked task for its reason."}</p>
                  {blockedLlm.length > 0 && <ul className="mt-1 list-disc pl-5 text-fg/80">{blockedLlm.map((t) => <li key={t.key}><strong>{t.title}</strong>: {t.error ?? "no reason recorded"}</li>)}</ul>}
                </div>
              )}

              <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
                <div className="col-span-2 rounded border border-border bg-panel px-3 py-2">
                  <div className="text-[11px] uppercase tracking-wider text-muted">Progress (finished weight / total weight)</div>
                  <div className="mono text-xl font-semibold">{frac === null ? <span className="text-muted" title="No tasks with weight in this run.">—</span> : pct(frac, 0, false)} <span className="text-xs font-normal text-muted">{total > 0 ? `${done} / ${total}` : ""}</span></div>
                  <div className="mt-1 h-1.5 rounded bg-panel2" role="progressbar" aria-valuenow={frac === null ? undefined : Math.round(frac * 100)} aria-valuemin={0} aria-valuemax={100}>
                    <div className="h-1.5 rounded bg-pos" style={{ width: `${(frac ?? 0) * 100}%` }} /></div>
                  <div className="mt-1 text-[11px] text-muted">{r.tasks.filter((t) => t.status === "failed").length} failed · {r.tasks.filter((t) => t.status === "blocked").length} blocked · {r.tasks.filter((t) => t.status === "stalled").length} stalled</div>
                </div>
                {external ? (<>
                  <Stat label="API cost" value={<span className="text-muted" title="LLM work in this run was done by a Claude Code session; its usage is not metered by the platform.">not metered</span>} sub="Claude Code session (external worker)" />
                  <Stat label="Tokens in" value={<span className="text-muted">—</span>} sub="not metered" />
                  <Stat label="Tokens out" value={<span className="text-muted">—</span>} sub="not metered" />
                </>) : (<>
                  <Stat label="Cost" value={usd(r.cost_usd)} sub={isNum(r.budget_usd) ? `budget ${usd(r.budget_usd, 2)}` : "no budget recorded"} />
                  <Stat label="Tokens in" value={int(r.input_tokens)} />
                  <Stat label="Tokens out" value={int(r.output_tokens)} />
                </>)}
              </div>

              {loudTasks.length > 0 && (
                <div className="space-y-1">{loudTasks.filter((t) => !(t.status === "blocked" && t.executor === "llm")).map((t) => (
                  <button key={t.key} onClick={() => setSel(t.key)} className="block w-full rounded border-2 border-neg bg-neg/10 p-2 text-left text-neg"><strong className="uppercase">{t.status}</strong> · {t.title}: {t.error ?? "no reason recorded"}</button>))}</div>
              )}

              {r.tasks.length === 0 ? <Empty title="No tasks in this run" why={r.plan === null ? "No plan has been proposed yet (or the planner failed). Tasks appear only when the backend creates them." : "The plan has no tasks."} /> : (
                <div className="grid gap-3 xl:grid-cols-[1fr_420px]">
                  <div className="space-y-3 min-w-0">
                    <TaskGraph tasks={r.tasks} selected={sel} onSelect={setSel} />
                    <div className="flex flex-wrap gap-3 text-[11px] text-muted"><Legend /></div>
                  </div>
                  <AgentPanel task={selTask} lastEventAgeSec={selTask ? ageSeconds(lastEventByTask.get(selTask.key) ?? null, now) : null}
                    heartbeatAgeSec={selTask?.heartbeat_at ? ageSeconds(selTask.heartbeat_at, now) : null} />
                </div>
              )}

              {r.plan?.rationale && <Card title={`Plan rationale (${r.planner ?? "?"})`}><p>{r.plan.rationale}</p></Card>}

              <div className="grid gap-3 lg:grid-cols-3">
                <Card title="Live event timeline" className="lg:col-span-2" actions={<span className="text-muted">{events.length} events</span>}>
                  <Timeline events={events} onSelectTask={setSel} />
                </Card>
                <Card title="Cost and tokens by model">
                  {r.usage_by_model && Object.keys(r.usage_by_model).length ? (
                    <table className="dense w-full text-xs"><thead><tr className="text-left text-[11px] uppercase text-muted"><th>Model</th><th className="text-right">Calls</th><th className="text-right">In</th><th className="text-right">Out</th><th className="text-right">Cost</th></tr></thead>
                      <tbody>{Object.entries(r.usage_by_model).map(([m, u]) => <tr key={m} className="border-t border-border/50"><td className="mono">{m}</td><td className="mono text-right">{int(u.calls)}</td><td className="mono text-right">{int(u.input_tokens)}</td><td className="mono text-right">{int(u.output_tokens)}</td><td className="mono text-right">{usd(u.cost_usd)}</td></tr>)}</tbody></table>
                  ) : <p className="text-muted">No LLM API calls recorded for this run{external ? " (LLM tasks were done by an external Claude Code worker; not metered)" : noLlm ? " (Claude API not configured)" : ""}.</p>}
                  <div className="mt-2 text-[11px] text-muted">Created {datetime(r.created_at)} · started {datetime(r.started_at)} · finished {datetime(r.finished_at)}</div>
                </Card>
              </div>
            </div>
          );
        }}
      </Async>
    </div>
  );
}

function Legend() {
  const items: [string, string][] = [["queued", "var(--muted)"], ["running", "var(--info)"], ["succeeded", "var(--pos)"], ["blocked", "var(--warn)"], ["failed / stalled", "var(--neg)"]];
  return <>{items.map(([l, c]) => <span key={l} className="flex items-center gap-1"><span className="inline-block h-2 w-2 rounded-sm" style={{ background: c }} />{l}</span>)}</>;
}
