"use client";
import type { TaskOut } from "@/lib/types";
import { Badge, Card, Empty, KV } from "../ui";
import { ProvenanceChip } from "../provenance";
import { datetime, humanAge, int, usd, isNum } from "@/lib/format";
import { LOUD, STATUS_META } from "./status";

export function AgentPanel({ task, lastEventAgeSec, heartbeatAgeSec }: { task: TaskOut | null; lastEventAgeSec: number | null; heartbeatAgeSec: number | null }) {
  if (!task) return <Card title="Agent"><Empty title="No task selected" why="Click a node in the graph or a task key in the timeline." /></Card>;
  const m = STATUS_META[task.status];
  const env = task.envelope;
  const u = env?.usage;
  return (
    <Card title={`Agent · ${task.title}`} className="h-full" actions={<Badge tone={task.status === "succeeded" ? "pos" : task.status === "running" ? "info" : LOUD.includes(task.status) ? "neg" : "neutral"}>{m.label}</Badge>}>
      <div className="space-y-3">
        {LOUD.includes(task.status) && (
          <div role="alert" className="rounded border-2 p-2" style={{ borderColor: m.color, color: m.color }}>
            <div className="font-bold uppercase">{m.label}</div>
            <div>{task.error ?? "The backend gave no reason for this status."}</div>
          </div>
        )}
        {task.status === "skipped" && task.error && <p className="text-muted">Skipped: {task.error}</p>}
        <KV rows={[
          ["Role", task.role.replace(/_/g, " ")],
          ["Task type", task.task_type],
          ["Executor", task.executor === "llm" ? `LLM · ${task.model ?? "model not recorded"}${task.model?.startsWith("claude-code-session/") ? " (label reported by the Claude Code worker)" : ""}` : "code (no LLM)"],
          ["Attempt", isNum(task.attempt) ? String(task.attempt) : "—"],
          ["Weight", String(task.weight)],
          ["Started", datetime(task.started_at)],
          ["Finished", datetime(task.finished_at)],
          ["Heartbeat age", task.status === "running" || task.status === "stalled"
            ? (heartbeatAgeSec !== null ? humanAge(heartbeatAgeSec) : `no heartbeat recorded (last event ${humanAge(lastEventAgeSec)})`)
            : "—"],
          ["Depends on", task.depends_on.length ? task.depends_on.join(", ") : "none"],
        ]} />
        {task.objective && <p className="text-muted">{task.objective}</p>}
        {env ? (
          <>
            <KV rows={[
              ["Confidence", isNum(env.confidence) ? env.confidence.toFixed(2) : "—"],
              ["Tokens in / out", u ? `${int(u.input_tokens)} / ${int(u.output_tokens)}` : "—"],
              ["Cache-read tokens", u ? int(u.cache_read_tokens) : "—"],
              ["LLM calls", u ? int(u.llm_calls) : "—"],
              ["Cost", u ? usd(u.cost_usd) : "—"],
            ]} />
            {env.recommendation_to_orchestrator && <p><span className="text-muted">Recommendation: </span>{env.recommendation_to_orchestrator}</p>}
            <div>
              <div className="mb-1 text-[11px] uppercase tracking-wider text-muted">Findings ({env.findings.length})</div>
              {env.findings.length === 0 && <p className="text-muted">This task emitted no findings.</p>}
              <ul className="space-y-2">
                {env.findings.map((f, i) => (
                  <li key={i} className="rounded border border-border p-2">
                    <div>{f.claim}<ProvenanceChip dataClass={f.data_class} evidence={f.evidence} title={f.claim.slice(0, 80)} /></div>
                    <div className="mt-1 flex flex-wrap gap-2 text-[11px] text-muted"><span>{f.type}</span><span>materiality {f.materiality}</span><span>confidence {f.confidence.toFixed(2)}</span><span>{f.axis}</span><span>{f.evidence.length} evidence</span></div>
                  </li>))}
              </ul>
            </div>
            {env.missing_information.length > 0 && <div><div className="text-[11px] uppercase tracking-wider text-muted">Missing information</div><ul className="list-disc pl-5">{env.missing_information.map((m2, i) => <li key={i}>{m2}</li>)}</ul></div>}
            {env.contradictions.length > 0 && <div><div className="text-[11px] uppercase tracking-wider text-warn">Contradictions</div><ul className="list-disc pl-5">{env.contradictions.map((c, i) => <li key={i}>{c.with_task ? `[${c.with_task}] ` : ""}{c.detail}</li>)}</ul></div>}
          </>
        ) : <p className="text-muted">{task.status === "queued" || task.status === "running" ? "No result envelope yet; it is attached when the task finishes." : "No result envelope was recorded for this task."}</p>}
      </div>
    </Card>
  );
}
