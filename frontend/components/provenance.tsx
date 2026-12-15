"use client";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { X, ExternalLink } from "lucide-react";
import type { DataClass, Evidence, SourceOut } from "@/lib/types";
import { api } from "@/lib/api";
import { datetime } from "@/lib/format";
import { cn } from "@/lib/cn";

export const CLASS_META: Record<DataClass, { label: string; color: string; desc: string }> = {
  official: { label: "Official", color: "var(--c-official)", desc: "From an official filing or exchange/regulator source." },
  third_party: { label: "Third-party", color: "var(--c-third)", desc: "From a third-party data provider or open dataset." },
  derived: { label: "Derived", color: "var(--c-derived)", desc: "Computed by deterministic code from other fields." },
  ai_interpretation: { label: "AI", color: "var(--c-ai)", desc: "AI interpretation; not verified against a document." },
  estimate: { label: "Estimate", color: "var(--c-estimate)", desc: "Model estimate or forecast." },
  unverified: { label: "Unverified", color: "var(--c-unverified)", desc: "Unverified or unofficial (e.g. grey-market quotes)." },
};

export interface ProvenanceTarget {
  title: string;
  dataClass?: DataClass | null;
  sourceId?: string | null;
  evidence?: Evidence[];
  note?: string;
}

const Ctx = createContext<{ open: (t: ProvenanceTarget) => void }>({ open: () => {} });
export const useProvenance = () => useContext(Ctx);

export function ProvenanceProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<ProvenanceTarget | null>(null);
  const open = useCallback((t: ProvenanceTarget) => setTarget(t), []);
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") setTarget(null); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);
  return (
    <Ctx.Provider value={{ open }}>
      {children}
      {target && <EvidenceDrawer target={target} onClose={() => setTarget(null)} />}
    </Ctx.Provider>
  );
}

export function ProvenanceChip({ dataClass, sourceId, evidence, title, note, className }: {
  dataClass?: DataClass | null; sourceId?: string | null; evidence?: Evidence[]; title: string; note?: string; className?: string;
}) {
  const { open } = useProvenance();
  const meta = dataClass ? CLASS_META[dataClass] : null;
  return (
    <button
      type="button"
      onClick={() => open({ title, dataClass, sourceId, evidence, note })}
      title={meta ? `${meta.label}: ${meta.desc} Click for evidence.` : "Data class not supplied by the API. Click for details."}
      className={cn("ml-1 inline-flex items-center gap-1 rounded border px-1 align-middle text-[9px] font-semibold uppercase leading-3 tracking-wide hover:bg-panel2", className)}
      style={{ color: meta?.color ?? "var(--muted)", borderColor: meta?.color ?? "var(--border)" }}
      data-testid="provenance-chip"
    >
      <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: meta?.color ?? "var(--muted)" }} />
      {meta?.label ?? "No class"}
    </button>
  );
}

let sourceCache: Promise<SourceOut[]> | null = null;

function EvidenceDrawer({ target, onClose }: { target: ProvenanceTarget; onClose: () => void }) {
  const [source, setSource] = useState<SourceOut | null>(null);
  const [srcErr, setSrcErr] = useState<string | null>(null);
  useEffect(() => {
    if (!target.sourceId) return;
    sourceCache ??= api<SourceOut[]>("/api/sources");
    sourceCache.then((l) => setSource(l.find((s) => s.source_id === target.sourceId) ?? null))
      .catch((e: Error) => { sourceCache = null; setSrcErr(e.message); });
  }, [target.sourceId]);
  const meta = target.dataClass ? CLASS_META[target.dataClass] : null;
  const ev = target.evidence ?? [];
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/40" onClick={onClose} data-testid="evidence-drawer">
      <aside className="h-full w-[460px] max-w-full overflow-y-auto border-l border-border bg-panel p-4" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-start justify-between gap-2">
          <div>
            <div className="text-[11px] uppercase tracking-wider text-muted">Evidence</div>
            <h3 className="text-sm font-semibold">{target.title}</h3>
          </div>
          <button onClick={onClose} aria-label="Close" className="rounded p-1 hover:bg-panel2"><X size={14} /></button>
        </div>
        <div className="space-y-3">
          <div>
            <div className="text-[11px] uppercase tracking-wider text-muted">Data class</div>
            {meta ? <div style={{ color: meta.color }} className="font-semibold">{meta.label}</div> : <div className="text-muted">Not supplied by the API for this value.</div>}
            {meta && <div className="text-muted">{meta.desc}</div>}
          </div>
          {target.sourceId && (
            <div>
              <div className="text-[11px] uppercase tracking-wider text-muted">Source</div>
              <div className="mono">{target.sourceId}</div>
              {source ? (
                <div className="space-y-0.5 text-muted">
                  <div>{source.name}{source.publisher ? ` · ${source.publisher}` : ""}</div>
                  {source.url && <a className="inline-flex items-center gap-1 text-info underline" href={source.url} target="_blank" rel="noreferrer noopener">{source.url} <ExternalLink size={10} /></a>}
                  <div>Retrieved: {datetime(source.retrieved_at)} · Published: {datetime(source.published_at)}</div>
                  {source.license && <div>License: {source.license}</div>}
                </div>
              ) : srcErr ? <div className="text-warn">Source registry unavailable: {srcErr}</div> : <div className="text-muted">Source registry entry not found.</div>}
            </div>
          )}
          {target.note && <p className="text-muted">{target.note}</p>}
          <div>
            <div className="text-[11px] uppercase tracking-wider text-muted">Evidence items ({ev.length})</div>
            {ev.length === 0 && <p className="text-muted">The API attached no document evidence (page/quote) to this value. It is shown with its data class only.</p>}
            <ul className="space-y-2">
              {ev.map((e, i) => (
                <li key={i} className="rounded border border-border p-2">
                  <div className="flex flex-wrap items-center gap-x-3 text-muted">
                    {e.title && <span className="text-fg">{e.title}</span>}
                    {e.document_id != null && <span>doc #{e.document_id}</span>}
                    {e.page != null && <span>page {e.page}</span>}
                    <span className={cn(e.verification === "quote_matched" || e.verification === "human_verified" || e.verification === "recomputed" ? "text-pos" : e.verification === "quote_mismatch" ? "text-neg" : "text-warn")}>
                      {e.verification ?? "unverified"}
                    </span>
                  </div>
                  {e.quote && <blockquote className="mt-1 border-l-2 border-border pl-2 italic">“{e.quote}”</blockquote>}
                  {e.source_id && <div className="mono text-muted">source: {e.source_id}</div>}
                  {e.url && <a className="break-all text-info underline" href={e.url} target="_blank" rel="noreferrer noopener">{e.url}</a>}
                  {(e.retrieved_at || e.available_at) && <div className="text-muted">Retrieved {datetime(e.retrieved_at)} · Available {datetime(e.available_at)}</div>}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </aside>
    </div>
  );
}

/** A number with its provenance chip. `value` null renders — with the reason. */
export function PNum({ value, text, dataClass, sourceId, evidence, title, reason, className }: {
  value: number | null | undefined; text: string; dataClass?: DataClass | null; sourceId?: string | null; evidence?: Evidence[]; title: string; reason?: string; className?: string;
}) {
  if (value === null || value === undefined || !Number.isFinite(value))
    return <span className="text-muted" title={reason ?? "Not available: the API returned no value."}>—</span>;
  return <span><span className={cn("mono", className)}>{text}</span><ProvenanceChip dataClass={dataClass} sourceId={sourceId} evidence={evidence} title={title} /></span>;
}
