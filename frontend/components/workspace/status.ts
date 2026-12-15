import type { TaskStatus } from "@/lib/types";

export const STATUS_META: Record<TaskStatus, { color: string; label: string }> = {
  queued: { color: "var(--muted)", label: "queued" },
  running: { color: "var(--info)", label: "running" },
  succeeded: { color: "var(--pos)", label: "succeeded" },
  failed: { color: "var(--neg)", label: "FAILED" },
  skipped: { color: "var(--muted)", label: "skipped" },
  blocked: { color: "var(--warn)", label: "BLOCKED" },
  stalled: { color: "var(--neg)", label: "STALLED" },
  cancelled: { color: "var(--muted)", label: "cancelled" },
};
/** Statuses that count toward overall progress (finished work). */
export const FINISHED: TaskStatus[] = ["succeeded", "skipped"];
export const LOUD: TaskStatus[] = ["failed", "blocked", "stalled"];
