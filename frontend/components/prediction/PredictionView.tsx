"use client";
import { useState } from "react";
import { AlertTriangle, Info } from "lucide-react";
import type { GMPView, PredictionOut, PredictionsByStage } from "@/lib/types";
import { Badge, Card, Empty, KV, Tabs } from "../ui";
import { Chart } from "../chart";
import { ProvenanceChip } from "../provenance";
import { date, DASH, gainClass, inr, isNum, num, pct, datetime } from "@/lib/format";
import { DISCLAIMER } from "@/lib/disclaimer";
import { cn } from "@/lib/cn";

const STAGE_LABEL = { A: "A · pre-subscription", B: "B · post-subscription", L: "L · listing-eve (GMP-aware)" } as const;

/** Render a free-form dict (track record etc.) honestly: numbers formatted, nested objects flattened. */
export function flatten(o: Record<string, unknown> | null | undefined, prefix = ""): [string, string][] {
  const out: [string, string][] = [];
  if (!o) return out;
  for (const [k, v] of Object.entries(o)) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v === null || v === undefined) out.push([key, DASH]);
    else if (typeof v === "number") out.push([key, Number.isInteger(v) ? String(v) : v.toFixed(4)]);
    else if (typeof v === "object" && !Array.isArray(v)) out.push(...flatten(v as Record<string, unknown>, key));
    else out.push([key, Array.isArray(v) ? v.map(String).join(", ") : String(v)]);
  }
  return out;
}

export function TrackRecord({ tr, title = "Track record (walk-forward)" }: { tr: Record<string, unknown>; title?: string }) {
  const rows = flatten(tr);
  if (!rows.length) return <p className="text-muted" title="The model artifact carries no walk-forward track record.">Track record: — (none supplied by the API)</p>;
  return (<div><div className="mb-1 text-[11px] uppercase tracking-wider text-muted">{title}</div><KV rows={rows} /></div>);
}

function Histogram({ p }: { p: PredictionOut }) {
  const bins = [...p.distribution].sort((a, b) => a.gain - b.gain);
  if (!bins.length) return <Empty title="No distribution supplied" why="The API returned an empty distribution for this stage, so no histogram can be drawn." />;
  const idx = (g: number | null | undefined) => {
    if (!isNum(g)) return -1;
    let best = 0;
    bins.forEach((b, i) => { if (Math.abs(b.gain - g) < Math.abs(bins[best].gain - g)) best = i; });
    return best;
  };
  const lo = p.point_forecast_shown ? idx(p.interval80?.lo) : -1;
  const hi = p.point_forecast_shown ? idx(p.interval80?.hi) : -1;
  const med = p.point_forecast_shown ? idx(p.median_gain) : -1;
  const cats = bins.map((b) => pct(b.gain, 0));
  return (
    <Chart height={240} option={(c) => ({
      grid: { left: 44, right: 12, top: 18, bottom: 28 },
      tooltip: { trigger: "axis", formatter: (a: unknown) => { const x = (a as { dataIndex: number }[])[0]; const b = bins[x.dataIndex]; return `Listing gain ${pct(b.gain, 1)}<br/>Probability mass ${(b.prob * 100).toFixed(2)}%`; } },
      xAxis: { type: "category", data: cats, axisLabel: { color: c.muted, interval: Math.max(0, Math.floor(bins.length / 12) - 1) }, axisLine: { lineStyle: { color: c.border } }, name: "listing gain", nameLocation: "middle", nameGap: 22, nameTextStyle: { color: c.muted } },
      yAxis: { type: "value", axisLabel: { color: c.muted, formatter: (v: number) => `${(v * 100).toFixed(0)}%` }, splitLine: { lineStyle: { color: c.border, opacity: 0.5 } } },
      series: [{
        type: "bar", barCategoryGap: "8%",
        data: bins.map((b, i) => ({ value: b.prob, itemStyle: { color: b.gain >= 0 ? c.pos : c.neg, opacity: lo >= 0 && (i < lo || i > hi) ? 0.35 : 0.9 } })),
        markArea: lo >= 0 && hi >= 0 ? { silent: true, itemStyle: { color: c.info, opacity: 0.12 }, label: { show: true, position: "insideTop", color: c.info, formatter: "80% interval" }, data: [[{ xAxis: cats[lo] }, { xAxis: cats[hi] }]] } : undefined,
        markLine: med >= 0 ? { silent: true, symbol: "none", lineStyle: { color: c.fg, type: "dashed" }, label: { formatter: `median ${pct(p.median_gain, 1)}`, color: c.fg }, data: [{ xAxis: cats[med] }] } : undefined,
      }],
    })} />
  );
}

function QuantileFan({ p }: { p: PredictionOut }) {
  const keys = Object.keys(p.quantiles).sort();
  if (!p.point_forecast_shown || keys.length < 3) return null;
  return (
    <Chart height={110} option={(c) => ({
      grid: { left: 44, right: 12, top: 8, bottom: 22 },
      xAxis: { type: "value", axisLabel: { color: c.muted, formatter: (v: number) => pct(v, 0) }, splitLine: { lineStyle: { color: c.border, opacity: 0.4 } } },
      yAxis: { type: "category", data: ["quantiles"], show: false },
      tooltip: { trigger: "item", formatter: (a: unknown) => { const d = a as { data: [number, string] }; return `${d.data[1]}: ${pct(d.data[0], 1)}`; } },
      series: [{ type: "scatter", symbolSize: 10, data: keys.map((k) => [p.quantiles[k], k]), label: { show: true, position: "top", color: c.muted, formatter: (a: unknown) => (a as { data: [number, string] }).data[1] }, itemStyle: { color: c.info } }],
    })} />
  );
}

const PROB_ROWS: [string, string][] = [["gain_gt_0", "Gain > 0%"], ["gain_gt_10", "Gain > 10%"], ["gain_gt_20", "Gain > 20%"], ["gain_gt_30", "Gain > 30%"], ["loss", "Loss (< 0%)"]];

function Probabilities({ p, stageA }: { p: PredictionOut; stageA: boolean }) {
  const extra = Object.keys(p.probabilities).filter((k) => !PROB_ROWS.some(([r]) => r === k));
  return (
    <div>
      {stageA && <div className="mb-1 text-[11px] uppercase tracking-wider text-muted">Base-rate probabilities (historical, not a forecast)</div>}
      <table className="w-full text-xs">
        <tbody>
          {[...PROB_ROWS, ...extra.map((k): [string, string] => [k, k])].map(([k, label]) => (
            <tr key={k} className="border-b border-border/60">
              <td className="py-1 text-muted">{label}</td>
              <td className="mono py-1 text-right">{isNum(p.probabilities[k]) ? `${(p.probabilities[k] * 100).toFixed(1)}%` : <span className="text-muted" title="Not supplied for this stage.">—</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-2"><TrackRecord tr={p.track_record} /></div>
    </div>
  );
}

export function GMPPanel({ g }: { g: GMPView }) {
  return (
    <Card title={<span className="flex items-center gap-2">Unofficial grey-market quote · grade D <ProvenanceChip dataClass="unverified" title="GMP quote" note="Grey-market premium is an unofficial, unregulated quote from third-party trackers. It is never treated as an exchange price." /></span>} className="border-warn/40">
      <p className="mb-2 text-muted">{g.label}</p>
      {!g.available ? (
        <Empty title="No GMP quote available" why="No grey-market observation has been recorded for this IPO, so no GMP-based view exists. Nothing is estimated in its place." />
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          <KV rows={[
            ["Tracker", g.tracker ?? <span className="text-muted" title="The API did not report which tracker.">—</span>],
            ["Observed on", date(g.observed_on)],
            ["Timing", g.timing ?? DASH],
            ["Stale (days)", isNum(g.stale_days) ? String(g.stale_days) : DASH],
            ["Quotes", String(g.n_quotes)],
            ["GMP mid", isNum(g.gmp_mid) ? inr(g.gmp_mid) : DASH],
            ["Dispersion across trackers", isNum(g.dispersion) ? pct(g.dispersion, 1, false) : DASH],
          ]} />
          <KV rows={[
            ["Raw implied gain", <span key="r" className={gainClass(g.implied_gain)}>{pct(g.implied_gain)}</span>],
            ["Calibrated median", <span key="m" className={gainClass(g.calibrated_median)} title={isNum(g.calibrated_median) ? undefined : "No calibrated estimate: insufficient GMP history."}>{pct(g.calibrated_median)}</span>],
            ["Calibrated 80% interval", g.interval80 ? `${pct(g.interval80.lo)} to ${pct(g.interval80.hi)}` : DASH],
            ...Object.entries(g.probabilities).map(([k, v]): [string, string] => [k, `${(v * 100).toFixed(1)}%`]),
          ]} />
          <div className="md:col-span-2"><TrackRecord tr={g.track_record} title="GMP track record" /></div>
        </div>
      )}
      {g.warnings.length > 0 && <ul className="mt-2 space-y-1">{g.warnings.map((w, i) => <li key={i} className="flex gap-1.5 text-warn"><AlertTriangle size={12} className="mt-0.5 shrink-0" />{w}</li>)}</ul>}
    </Card>
  );
}

export function StageView({ p }: { p: PredictionOut }) {
  const stageA = !p.point_forecast_shown;
  return (
    <div className="space-y-3" data-testid={`prediction-stage-${p.stage}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={p.evidence_status === "sufficient" ? "pos" : "warn"}>evidence {p.evidence_status}</Badge>
        <Badge>{STAGE_LABEL[p.stage]}</Badge>
        <span className="mono text-muted">{p.model_id}</span>
        <ProvenanceChip dataClass="estimate" title={`Prediction stage ${p.stage}`} note={p.method} />
        <span className="text-muted">cutoff {datetime(p.cutoff)}</span>
      </div>
      <p className="text-muted"><Info size={12} className="mr-1 inline" />{p.method}</p>

      {stageA && (
        <div className="rounded border border-info/40 bg-info/10 p-3" data-testid="no-point-forecast">
          <div className="font-medium text-info">Why there is no point forecast before subscription data</div>
          <p className="mt-1 text-fg/80">Before subscription data exists, no tested model beats the historical base rate out of sample. Only base rates and historical analogs are shown; any single-number forecast here would imply skill the evidence does not support. A point forecast becomes available at stage B, once subscription data arrives.</p>
        </div>
      )}
      {p.insufficient_reasons.length > 0 && (
        <div className="rounded border border-warn/50 bg-warn/10 p-3"><div className="font-medium text-warn">Insufficient evidence</div>
          <ul className="list-disc pl-5">{p.insufficient_reasons.map((r, i) => <li key={i}>{r}</li>)}</ul></div>
      )}
      {p.warnings.length > 0 && (
        <ul className="space-y-1">{p.warnings.map((w, i) => <li key={i} className="flex gap-1.5 text-warn"><AlertTriangle size={12} className="mt-0.5 shrink-0" />{w}</li>)}</ul>
      )}

      {!stageA && (
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          <Metric label="Median listing gain" v={p.median_gain} />
          <Metric label="Mean listing gain" v={p.mean_gain} />
          <div className="rounded border border-border bg-panel px-3 py-2"><div className="text-[11px] uppercase tracking-wider text-muted">80% interval</div>
            <div className="mono text-base font-semibold">{p.interval80 ? <>{pct(p.interval80.lo)} <span className="text-muted">to</span> {pct(p.interval80.hi)}</> : <span className="text-muted" title="No interval supplied.">—</span>}</div></div>
          <div className="rounded border border-border bg-panel px-3 py-2"><div className="text-[11px] uppercase tracking-wider text-muted">Expected listing price</div>
            <div className="mono text-base font-semibold">{isNum(p.expected_listing_price) ? inr(p.expected_listing_price) : <span className="text-muted" title="Needs issue price and a median forecast.">—</span>}</div></div>
        </div>
      )}

      <div className="grid gap-3 lg:grid-cols-3">
        <Card title={stageA ? "Historical base-rate distribution of listing gains" : "Predicted listing-gain distribution"} className="lg:col-span-2">
          <Histogram p={p} />
          <QuantileFan p={p} />
        </Card>
        <Card title="Probabilities"><Probabilities p={p} stageA={stageA} /></Card>
      </div>

      <div className="grid gap-3 lg:grid-cols-3">
        <Card title="Baselines">
          {Object.keys(p.baselines).length === 0 ? <p className="text-muted">No baselines supplied.</p> : (
            <KV rows={Object.entries(p.baselines).map(([k, v]): [string, React.ReactNode] => [k, isNum(v) ? pct(v) : <span key={k} className="text-muted" title="Baseline unavailable.">—</span>])} />)}
        </Card>
        <Card title="Top factors (SHAP, log-return units)">
          {p.top_factors.length === 0 ? <p className="text-muted">{stageA ? "No factor attribution at stage A (no model forecast)." : "No factor attribution supplied."}</p> : (
            <ul className="space-y-1">
              {p.top_factors.map((f) => {
                const max = Math.max(...p.top_factors.map((x) => Math.abs(x.contribution)), 1e-9);
                const w = Math.min(100, (Math.abs(f.contribution) / max) * 100);
                return (
                  <li key={f.feature} className="grid grid-cols-[1fr_90px] items-center gap-2">
                    <span className="truncate" title={f.feature}>{f.label} <span className="mono text-muted">{f.value === null ? "" : String(f.value)}</span></span>
                    <span className="flex items-center gap-1"><span className="h-2 rounded-sm" style={{ width: `${w * 0.5}px`, background: f.contribution >= 0 ? "var(--pos)" : "var(--neg)" }} /><span className={cn("mono", gainClass(f.contribution))}>{f.contribution >= 0 ? "+" : ""}{f.contribution.toFixed(3)}</span></span>
                  </li>
                );
              })}
            </ul>)}
        </Card>
        <Card title="Historical analogs">
          {p.analogs.length === 0 ? <p className="text-muted">No analogs supplied.</p> : (
            <table className="w-full text-xs"><thead><tr className="text-left text-muted"><th>Company</th><th>Year</th><th className="text-right">Gain</th><th className="text-right">Sim.</th></tr></thead>
              <tbody>{p.analogs.map((a, i) => (
                <tr key={i} className="border-t border-border/60"><td>{a.company_name}</td><td className="mono">{a.year ?? DASH}</td><td className={cn("mono text-right", gainClass(a.listing_gain))}>{pct(a.listing_gain)}</td><td className="mono text-right">{isNum(a.similarity) ? num(a.similarity, 2) : DASH}</td></tr>))}</tbody></table>)}
        </Card>
      </div>

      {p.gmp && <GMPPanel g={p.gmp} />}
      <p className="text-[11px] text-muted">{DISCLAIMER}</p>
    </div>
  );
}

function Metric({ label, v }: { label: string; v: number | null | undefined }) {
  return (
    <div className="rounded border border-border bg-panel px-3 py-2">
      <div className="text-[11px] uppercase tracking-wider text-muted">{label}</div>
      <div className={cn("mono text-base font-semibold", gainClass(v))}>{isNum(v) ? pct(v) : <span className="text-muted" title="No value supplied for this stage.">—</span>}</div>
    </div>
  );
}

/** Prediction view with stage tabs A/B/L (only the stages the API returned). */
export function PredictionView({ data }: { data: PredictionsByStage }) {
  const present = (["A", "B", "L"] as const).filter((s) => data[s]);
  const [stage, setStage] = useState<"A" | "B" | "L" | null>(null);
  if (!present.length) return <Empty title="No predictions available" why="The API returned no stage (A/B/L) for this IPO, so no forecast or base rate can be shown." />;
  const cur = stage && data[stage] ? stage : present[present.length - 1];
  const p = data[cur]!;
  return (
    <div className="space-y-3">
      <Tabs tabs={present.map((s) => ({ id: s, label: `Stage ${s}` }))} value={cur} onChange={setStage} />
      <StageView p={p} />
    </div>
  );
}
