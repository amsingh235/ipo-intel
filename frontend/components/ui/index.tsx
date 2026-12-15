"use client";
import { cn } from "@/lib/cn";
import { AlertTriangle, Inbox, Loader2, ServerCrash } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode, InputHTMLAttributes, SelectHTMLAttributes } from "react";
import { ApiError } from "@/lib/api";

export function Card({ title, actions, children, className, pad = true }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; pad?: boolean }) {
  return (
    <section className={cn("rounded border border-border bg-panel", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-2 border-b border-border px-3 py-1.5">
          <h2 className="text-[11px] font-semibold uppercase tracking-wider text-muted">{title}</h2>
          <div className="flex items-center gap-2">{actions}</div>
        </header>
      )}
      <div className={pad ? "p-3" : ""}>{children}</div>
    </section>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: ReactNode; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
      <div>
        <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="text-muted">{subtitle}</p>}
      </div>
      <div className="flex items-center gap-2">{actions}</div>
    </div>
  );
}

type Tone = "neutral" | "pos" | "neg" | "warn" | "info";
const toneCls: Record<Tone, string> = {
  neutral: "border-border text-muted",
  pos: "border-pos/50 text-pos bg-pos/10",
  neg: "border-neg/50 text-neg bg-neg/10",
  warn: "border-warn/50 text-warn bg-warn/10",
  info: "border-info/50 text-info bg-info/10",
};
export function Badge({ tone = "neutral", children, className, title }: { tone?: Tone; children: ReactNode; className?: string; title?: string }) {
  return <span title={title} className={cn("inline-flex items-center gap-1 rounded border px-1.5 py-px text-[11px] font-medium leading-4 whitespace-nowrap", toneCls[tone], className)}>{children}</span>;
}

export function Button({ variant = "default", className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "default" | "primary" | "danger" | "ghost" }) {
  const v = {
    default: "border-border bg-panel2 hover:border-accent",
    primary: "border-accent bg-accent/15 text-accent hover:bg-accent/25",
    danger: "border-neg/60 bg-neg/10 text-neg hover:bg-neg/20",
    ghost: "border-transparent hover:bg-panel2",
  }[variant];
  return <button {...p} className={cn("inline-flex items-center gap-1.5 rounded border px-2.5 py-1 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50", v, className)} />;
}

export function Input(p: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...p} className={cn("w-full rounded border border-border bg-bg px-2 py-1 text-xs placeholder:text-muted", p.className)} />;
}
export function Select(p: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...p} className={cn("rounded border border-border bg-bg px-2 py-1 text-xs", p.className)} />;
}
export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block space-y-1">
      <span className="text-[11px] font-medium uppercase tracking-wider text-muted">{label}</span>
      {children}
      {hint && <span className="block text-[11px] text-muted">{hint}</span>}
    </label>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { id: T; label: string }[]; value: T; onChange: (t: T) => void }) {
  return (
    <div role="tablist" className="flex flex-wrap gap-px border-b border-border">
      {tabs.map((t) => (
        <button key={t.id} role="tab" aria-selected={value === t.id} onClick={() => onChange(t.id)}
          className={cn("border-b-2 px-3 py-1.5 text-xs font-medium", value === t.id ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg")}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** Honest empty state: says what is missing and why. */
export function Empty({ title, why, children }: { title: string; why?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-1 rounded border border-dashed border-border p-4 text-muted" data-testid="empty-state">
      <div className="flex items-center gap-2 font-medium text-fg"><Inbox size={14} /> {title}</div>
      {why && <p className="max-w-3xl">{why}</p>}
      {children}
    </div>
  );
}

export function ErrorBox({ error, what, retry }: { error: ApiError | Error | string; what: string; retry?: () => void }) {
  const status = error instanceof ApiError ? error.status : null;
  const msg = typeof error === "string" ? error : error.message;
  const down = status === 0;
  return (
    <div role="alert" data-testid="error-state" className="flex flex-col items-start gap-1 rounded border border-neg/50 bg-neg/10 p-3">
      <div className="flex items-center gap-2 font-medium text-neg">
        {down ? <ServerCrash size={14} /> : <AlertTriangle size={14} />}
        {down ? `Could not load ${what}: backend unreachable` : `Could not load ${what}${status ? ` (HTTP ${status})` : ""}`}
      </div>
      <p className="text-fg/80">{msg}</p>
      {down && <p className="text-muted">No data is shown because none was received. Nothing on this panel is a placeholder.</p>}
      {retry && <Button onClick={retry}>Retry</Button>}
    </div>
  );
}

export function Loading({ what }: { what: string }) {
  return <div className="flex items-center gap-2 py-3 text-muted" data-testid="loading"><Loader2 size={14} className="animate-spin" /> Loading {what}…</div>;
}

/** Wrap an ApiState: loading / error / data. */
export function Async<T>({ state, what, children }: { state: { data: T | null; error: ApiError | null; loading: boolean; reload: () => void }; what: string; children: (d: T) => ReactNode }) {
  if (state.loading && !state.data) return <Loading what={what} />;
  if (state.error) return <ErrorBox error={state.error} what={what} retry={state.reload} />;
  if (state.data === null) return <Empty title={`No ${what}`} why="The API returned an empty body." />;
  return <>{children(state.data)}</>;
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className="rounded border border-border bg-panel px-3 py-2">
      <div className="text-[11px] uppercase tracking-wider text-muted">{label}</div>
      <div className={cn("mono text-xl font-semibold", tone)}>{value}</div>
      {sub && <div className="text-[11px] text-muted">{sub}</div>}
    </div>
  );
}

/** A value that may be missing: renders — with a tooltip reason, never 0. */
export function Maybe({ value, fmt, reason, className }: { value: number | string | null | undefined; fmt: (v: number) => string; reason?: string; className?: string }) {
  if (value === null || value === undefined || (typeof value === "number" && !Number.isFinite(value)))
    return <span className={cn("text-muted", className)} title={reason ?? "Not available: the API returned no value for this field."}>—</span>;
  return <span className={cn("mono", className)}>{typeof value === "number" ? fmt(value) : value}</span>;
}

export function KV({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(110px,max-content)_1fr] gap-x-4 gap-y-1">
      {rows.map(([k, v]) => (<div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="mono min-w-0 break-words">{v}</dd></div>))}
    </dl>
  );
}
