import { api, API_BASE } from "./api";
import type { RunEvent } from "./types";

const TERMINAL = new Set(["run.completed", "run.failed"]);
const EVENT_TYPES = [
  "run.created","run.status","plan.proposed","plan.node_rejected","task.queued","task.started","task.progress",
  "task.completed","task.failed","task.skipped","task.blocked","task.stalled","source.fetched","fact.extracted",
  "finding.emitted","warning","llm.call","review.challenge","review.resolved","report.section_ready","run.completed","run.failed",
];

export type StreamMode = "sse" | "polling" | "closed" | "connecting";
export interface StreamHandle { close: () => void }

/**
 * Subscribe to a run's events. Uses EventSource (browser resumes with Last-Event-ID automatically on reconnect;
 * we also pass ?after=<lastId> when we re-create the connection). If SSE fails repeatedly, falls back to polling
 * events.json. Events are de-duplicated by id by the caller-visible `lastId` check.
 */
export function subscribeRunEvents(
  runId: number,
  handlers: { onEvent: (e: RunEvent) => void; onMode: (m: StreamMode) => void; onError?: (msg: string | null) => void },
): StreamHandle {
  let lastId = 0;
  let es: EventSource | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let closed = false;
  let failures = 0;

  const deliver = (e: RunEvent) => {
    if (e.id <= lastId) return;
    lastId = e.id;
    handlers.onEvent(e);
    if (TERMINAL.has(e.type)) finish();
  };
  const finish = () => {
    closed = true;
    es?.close();
    if (pollTimer) clearTimeout(pollTimer);
    handlers.onMode("closed");
  };

  const poll = async () => {
    if (closed) return;
    handlers.onMode("polling");
    try {
      const evs = await api<RunEvent[]>(`/api/runs/${runId}/events.json?after=${lastId}`);
      handlers.onError?.(null);
      for (const e of evs) deliver(e);
    } catch (err) {
      handlers.onError?.(err instanceof Error ? err.message : String(err));
    }
    if (!closed) pollTimer = setTimeout(poll, 3000);
  };

  const connect = () => {
    if (closed) return;
    handlers.onMode("connecting");
    es = new EventSource(`${API_BASE}/api/runs/${runId}/events?after=${lastId}`);
    es.onopen = () => { failures = 0; handlers.onMode("sse"); handlers.onError?.(null); };
    const onMsg = (m: MessageEvent) => {
      try { deliver(JSON.parse(m.data) as RunEvent); } catch { /* ignore malformed frame */ }
    };
    for (const t of EVENT_TYPES) es.addEventListener(t, onMsg as EventListener);
    es.onerror = () => {
      failures += 1;
      if (closed) return;
      // readyState CLOSED = the browser gave up (e.g. HTTP error on the stream): fall back immediately.
      if (failures >= 3 || es?.readyState === EventSource.CLOSED) {
        es?.close();
        handlers.onError?.("Live stream unavailable; polling events.json instead.");
        poll();
      }
      // otherwise EventSource auto-reconnects with Last-Event-ID
    };
  };

  if (typeof EventSource === "undefined") poll(); else connect();
  return { close: () => { closed = true; es?.close(); if (pollTimer) clearTimeout(pollTimer); } };
}
