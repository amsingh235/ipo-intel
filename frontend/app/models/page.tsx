"use client";
import { Async, Badge, Card, Empty, PageHeader } from "@/components/ui";
import { Generic } from "@/components/Generic";
import { DynTable } from "@/components/DynTable";
import { Chart } from "@/components/chart";
import { Markdown } from "@/components/Markdown";
import { useApi } from "@/lib/hooks";
import type { ModelPerformance } from "@/lib/types";
import { isNum } from "@/lib/format";

type Row = Record<string, unknown>;
const pick = (r: Row, names: string[]) => names.find((n) => isNum(r[n] as number));

function Reliability({ rows }: { rows: Row[] }) {
  const xk = pick(rows[0] ?? {}, ["mean_pred", "predicted", "pred", "p_pred", "prob", "bin_mean", "p_hat", "confidence", "mean_predicted"]);
  const yk = pick(rows[0] ?? {}, ["observed", "frac_pos", "freq", "observed_freq", "actual", "obs", "mean_obs", "observed_rate"]);
  if (!xk || !yk) return <p className="text-muted">Reliability rows do not contain recognisable predicted/observed columns, so only the table is shown.</p>;
  const pts = rows.filter((r) => isNum(r[xk] as number) && isNum(r[yk] as number)).map((r) => [r[xk] as number, r[yk] as number]);
  return (
    <Chart height={260} option={(c) => ({
      grid: { left: 44, right: 12, top: 12, bottom: 34 },
      tooltip: { trigger: "item" },
      xAxis: { type: "value", min: 0, max: 1, name: "predicted probability", nameLocation: "middle", nameGap: 22, axisLabel: { color: c.muted }, splitLine: { lineStyle: { color: c.border, opacity: 0.4 } } },
      yAxis: { type: "value", min: 0, max: 1, name: "observed frequency", axisLabel: { color: c.muted }, splitLine: { lineStyle: { color: c.border, opacity: 0.4 } } },
      series: [
        { type: "line", data: [[0, 0], [1, 1]], symbol: "none", lineStyle: { color: c.muted, type: "dashed" }, name: "perfect calibration" },
        { type: "line", data: pts, itemStyle: { color: c.info }, symbolSize: 7, name: "model" },
      ],
    })} />
  );
}

const SECTIONS: [string, string][] = [["pooled", "Pooled walk-forward metrics (models vs baselines)"], ["by_year", "By year (walk-forward folds)"], ["by_regime", "By market regime"], ["probabilities", "Probability forecasts (Brier / skill)"], ["coverage", "Interval coverage (nominal vs empirical)"]];

export default function Models() {
  const st = useApi<ModelPerformance>("/api/models/performance");
  return (
    <div className="space-y-3">
      <PageHeader title="Model Performance" subtitle="Walk-forward, out-of-sample evidence generated from the same artefacts as the backtest." />
      <Async state={st} what="model performance">{(m) => {
        const stages = Object.entries(m.backtests ?? {});
        return (
          <div className="space-y-3">
            <Card title="Trained models and gates">
              {m.models?.length ? m.models.map((x) => (
                <div key={x.model_id} className="mb-3 border-b border-border/60 pb-3 last:border-0">
                  <div className="flex flex-wrap items-center gap-2"><span className="mono font-semibold">{x.model_id}</span><Badge>{x.stage ?? "stage ?"}</Badge><span className="text-muted">{x.task} · {x.role}</span>
                    {x.gate?.passed === true ? <Badge tone="pos">gate passed</Badge> : x.gate?.passed === false ? <Badge tone="neg">gate NOT passed</Badge> : <Badge>gate unknown</Badge>}
                    <span className="text-muted">train {x.train_start ?? "—"} → {x.train_end ?? "—"}</span></div>
                  {x.gate?.criteria?.length ? <table className="dense mt-1 text-xs"><thead><tr className="text-left text-[11px] uppercase text-muted"><th>Criterion</th><th className="text-right">Value</th><th className="text-right">Threshold</th><th>Pass</th></tr></thead>
                    <tbody>{x.gate.criteria.map((c) => <tr key={c.name} className="border-t border-border/50"><td>{c.name}</td><td className="mono text-right">{isNum(c.value) ? c.value.toFixed(4) : "—"}</td><td className="mono text-right">{isNum(c.threshold) ? c.threshold.toFixed(4) : "—"}</td><td>{c.passed ? <Badge tone="pos">yes</Badge> : <Badge tone="neg">no</Badge>}</td></tr>)}</tbody></table> : null}
                  {x.card_markdown && <details className="mt-1"><summary className="cursor-pointer text-info">Model card</summary><Markdown>{x.card_markdown}</Markdown></details>}
                </div>)) : <Empty title="No trained models" why="/api/models/performance lists none. Train the models (ml module) to populate this page." />}
            </Card>
            {stages.length === 0 && <Empty title="No backtest results" why="The API returned no backtests key. Run the walk-forward evaluation to generate it." />}
            {stages.map(([stage, bt]) => (
              <Card key={stage} title={`Backtest · ${stage.replace("stage_", "stage ")}`}>
                <div className="space-y-4">
                  {SECTIONS.map(([k, label]) => (bt as Row)[k] !== undefined && (
                    <div key={k}><div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</div><Generic value={(bt as Row)[k]} name={k} /></div>))}
                  {Array.isArray((bt as Row).reliability) && ((bt as Row).reliability as Row[]).length > 0 && (
                    <div><div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-muted">Reliability diagram</div><Reliability rows={(bt as Row).reliability as Row[]} /><DynTable rows={(bt as Row).reliability as Row[]} title="reliability" emptyWhy="" /></div>)}
                  {Object.keys(bt).filter((k) => ![...SECTIONS.map(([s]) => s), "reliability"].includes(k)).map((k) => <div key={k}><div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-muted">{k.replace(/_/g, " ")}</div><Generic value={(bt as Row)[k]} name={k} /></div>)}
                </div>
              </Card>))}
            <Card title="GMP study (unofficial grey-market quotes, grade D)">
              {m.gmp_study && Object.keys(m.gmp_study).length ? <Generic value={m.gmp_study} /> : <Empty title="No GMP study" why="No GMP backtest or calibration result was supplied. GMP is never used as an input without one." />}
            </Card>
            <Card title="Data quality">{m.data_quality && Object.keys(m.data_quality).length ? <Generic value={m.data_quality} /> : <Empty title="No data-quality report" why="The API supplied none." />}</Card>
          </div>);
      }}</Async>
    </div>
  );
}
