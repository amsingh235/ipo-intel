export const DASH = "—";

export const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** Fraction -> signed percent. Null -> em dash (never 0). */
export function pct(v: number | null | undefined, digits = 1, signed = true): string {
  if (!isNum(v)) return DASH;
  const s = (v * 100).toFixed(digits);
  return `${signed && v > 0 ? "+" : ""}${s}%`;
}
export function num(v: number | null | undefined, digits = 2): string {
  if (!isNum(v)) return DASH;
  return v.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
export function int(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  return Math.round(v).toLocaleString("en-IN");
}
export function inr(v: number | null | undefined, digits = 2): string {
  if (!isNum(v)) return DASH;
  return `₹${num(v, digits)}`;
}
/** Value already in crore. */
export function crore(v: number | null | undefined, digits = 0): string {
  if (!isNum(v)) return DASH;
  return `₹${v.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })} cr`;
}
export function times(v: number | null | undefined, digits = 2): string {
  return isNum(v) ? `${num(v, digits)}x` : DASH;
}
export function usd(v: number | null | undefined, digits = 4): string {
  return isNum(v) ? `$${v.toFixed(digits)}` : DASH;
}
export function date(v: string | null | undefined): string {
  if (!v) return DASH;
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toISOString().slice(0, 10);
}
export function datetime(v: string | null | undefined): string {
  if (!v) return DASH;
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toISOString().replace("T", " ").slice(0, 19) + "Z";
}
export function ageSeconds(iso: string | null | undefined, nowMs: number): number | null {
  if (!iso) return null;
  const t = new Date(iso).getTime();
  return Number.isNaN(t) ? null : Math.max(0, Math.round((nowMs - t) / 1000));
}
export function humanAge(sec: number | null): string {
  if (sec === null) return DASH;
  if (sec < 90) return `${sec}s`;
  if (sec < 5400) return `${Math.round(sec / 60)}m`;
  return `${(sec / 3600).toFixed(1)}h`;
}
export function gainClass(v: number | null | undefined): string {
  if (!isNum(v)) return "text-muted";
  return v > 0 ? "text-pos" : v < 0 ? "text-neg" : "text-fg";
}
export const titleCase = (s: string) => s.replace(/[_.]/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
