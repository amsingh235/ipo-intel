"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { Command } from "cmdk";
import * as Icons from "lucide-react";
import { Moon, Sun, Search } from "lucide-react";
import { NAV } from "@/lib/nav";
import { cn } from "@/lib/cn";
import { DISCLAIMER } from "@/lib/disclaimer";
import { useApi, useDebounced } from "@/lib/hooks";
import { api, qs } from "@/lib/api";
import type { Health, IPOSummary, Paged } from "@/lib/types";
import { ProvenanceProvider } from "../provenance";
import { Badge } from "../ui";

const icon = (name: string) => {
  const I = (Icons as unknown as Record<string, React.ComponentType<{ size?: number }>>)[name] ?? Icons.Circle;
  return <I size={14} />;
};

function HealthPills() {
  const { data, error } = useApi<Health>("/api/health", { refreshMs: 30000 });
  if (error) return <Badge tone="neg" title={error.message}>API offline</Badge>;
  if (!data) return <Badge>API …</Badge>;
  return (
    <div className="flex items-center gap-1.5">
      <Badge tone={data.db ? "pos" : "neg"}>DB {data.db ? "ok" : "down"}</Badge>
      <Badge tone={data.llm_configured ? "pos" : "warn"} title={data.llm_configured ? "Claude API credentials found by the backend." : "No Claude API configured: LLM tasks will be blocked; code-only tasks run."}>
        Claude {data.llm_configured ? "configured" : "not configured"}
      </Badge>
    </div>
  );
}

function Palette({ open, setOpen }: { open: boolean; setOpen: (v: boolean) => void }) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const dq = useDebounced(q, 250);
  const [hits, setHits] = useState<IPOSummary[]>([]);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!open || dq.trim().length < 2) { setHits([]); setErr(null); return; }
    let c = false;
    api<Paged<IPOSummary>>(`/api/ipos${qs({ q: dq.trim(), page_size: 8 })}`)
      .then((r) => { if (!c) { setHits(r.items ?? []); setErr(null); } })
      .catch((e: Error) => { if (!c) { setHits([]); setErr(e.message); } });
    return () => { c = true; };
  }, [dq, open]);
  const go = (href: string) => { setOpen(false); setQ(""); router.push(href); };
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center bg-black/50 pt-[12vh]" onClick={() => setOpen(false)}>
      <div className="w-[560px] max-w-[92vw] overflow-hidden rounded border border-border bg-panel shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <Command shouldFilter={false} label="Command palette">
          <Command.Input autoFocus value={q} onValueChange={setQ} placeholder="Jump to a page or search IPOs by name…" className="w-full border-b border-border bg-transparent px-3 py-2.5 text-sm outline-none" />
          <Command.List className="max-h-[50vh] overflow-y-auto p-1">
            <Command.Group heading="Go to">
              {NAV.flatMap((g) => g.items).filter((i) => !q || `${i.label} ${i.keywords ?? ""}`.toLowerCase().includes(q.toLowerCase())).map((i) => (
                <Command.Item key={i.href} value={i.href} onSelect={() => go(i.href)} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5">
                  {icon(i.icon)} {i.label} <span className="mono ml-auto text-muted">{i.href}</span>
                </Command.Item>
              ))}
            </Command.Group>
            {dq.trim().length >= 2 && (
              <Command.Group heading="IPOs">
                {hits.map((h) => (
                  <Command.Item key={h.id} value={`ipo-${h.id}`} onSelect={() => go(`/company/${h.id}`)} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5">
                    <Icons.Building2 size={14} /> {h.company_name}
                    <span className="ml-auto text-muted">{h.status ?? ""} {h.listing_date ?? h.open_date ?? ""}</span>
                  </Command.Item>
                ))}
                {err && <div className="px-2 py-1.5 text-neg">IPO search failed: {err}</div>}
                {!err && hits.length === 0 && <div className="px-2 py-1.5 text-muted">No IPO matched “{dq}”.</div>}
              </Command.Group>
            )}
          </Command.List>
        </Command>
      </div>
    </div>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [dark, setDark] = useState(true);
  const [pal, setPal] = useState(false);

  useEffect(() => {
    const saved = localStorage.getItem("theme");
    const d = saved ? saved === "dark" : true;
    setDark(d);
    document.documentElement.classList.toggle("dark", d);
  }, []);
  const toggle = () => {
    const d = !dark;
    setDark(d);
    document.documentElement.classList.toggle("dark", d);
    localStorage.setItem("theme", d ? "dark" : "light");
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPal((p) => !p); } else if (e.key === "Escape") setPal(false); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  const active = (href: string) => (href === "/" ? path === "/" : path === href || path.startsWith(href + "/"));

  return (
    <ProvenanceProvider>
      <div className="flex min-h-screen">
        <nav className="sticky top-0 hidden h-screen w-52 shrink-0 flex-col overflow-y-auto border-r border-border bg-panel py-2 md:flex" aria-label="Primary">
          <Link href="/" className="mb-2 px-3 py-1 text-sm font-semibold tracking-tight">IPO Intel <span className="font-normal text-muted">terminal</span></Link>
          {NAV.map((g) => (
            <div key={g.group} className="mb-2">
              <div className="px-3 py-1 text-[10px] font-semibold uppercase tracking-widest text-muted">{g.group}</div>
              {g.items.map((i) => (
                <Link key={i.href} href={i.href} className={cn("flex items-center gap-2 border-l-2 px-3 py-1 hover:bg-panel2", active(i.href) ? "border-accent bg-panel2 text-fg" : "border-transparent text-muted")}>
                  {icon(i.icon)} {i.label}
                </Link>
              ))}
            </div>
          ))}
        </nav>
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-border bg-panel/95 px-4 py-1.5 backdrop-blur">
            <button onClick={() => setPal(true)} className="flex w-72 items-center gap-2 rounded border border-border bg-bg px-2 py-1 text-left text-muted hover:border-accent">
              <Search size={13} /> Search or jump… <kbd className="ml-auto rounded border border-border px-1 text-[10px]">Ctrl K</kbd>
            </button>
            <div className="ml-auto flex items-center gap-3">
              <HealthPills />
              <button onClick={toggle} aria-label="Toggle theme" className="rounded border border-border p-1.5 hover:border-accent">{dark ? <Sun size={13} /> : <Moon size={13} />}</button>
            </div>
          </header>
          <main className="min-w-0 flex-1 p-4">{children}</main>
          <footer className="border-t border-border bg-panel px-4 py-2 text-[11px] leading-snug text-muted" data-testid="disclaimer">
            <strong className="text-fg">Disclaimer.</strong> {DISCLAIMER}
          </footer>
        </div>
      </div>
      <Palette open={pal} setOpen={setPal} />
    </ProvenanceProvider>
  );
}
