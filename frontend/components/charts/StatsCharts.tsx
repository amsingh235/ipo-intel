"use client";
import { Chart } from "../chart";
import { pct, isNum } from "@/lib/format";
import { Empty } from "../ui";

export interface StatRow { label: string; n: number; median?: number | null; share?: number | null }

/** Bars = median listing gain, line = share opening above issue; n in tooltip. Missing values are gaps, never 0. */
export function GroupStatChart({ rows, height = 240, rotate = 0 }: { rows: StatRow[]; height?: number; rotate?: number }) {
  if (!rows.length) return <Empty title="No statistics" why="The API returned no grouped statistics (empty database or endpoint unavailable)." />;
  return (
    <Chart height={height} option={(c) => ({
      grid: { left: 48, right: 48, top: 24, bottom: rotate ? 70 : 30 },
      legend: { top: 0, textStyle: { color: c.muted }, data: ["Median gain", "Share above issue"] },
      tooltip: { trigger: "axis", formatter: (a: unknown) => { const i = (a as { dataIndex: number }[])[0].dataIndex; const r = rows[i]; return `${r.label}<br/>n = ${r.n}<br/>Median gain: ${pct(r.median)}<br/>Share above issue: ${isNum(r.share) ? (r.share * 100).toFixed(1) + "%" : "—"}`; } },
      xAxis: { type: "category", data: rows.map((r) => r.label), axisLabel: { color: c.muted, rotate }, axisLine: { lineStyle: { color: c.border } } },
      yAxis: [
        { type: "value", axisLabel: { color: c.muted, formatter: (v: number) => pct(v, 0) }, splitLine: { lineStyle: { color: c.border, opacity: 0.4 } } },
        { type: "value", min: 0, max: 1, axisLabel: { color: c.muted, formatter: (v: number) => `${v * 100}%` }, splitLine: { show: false } },
      ],
      series: [
        { name: "Median gain", type: "bar", data: rows.map((r) => (isNum(r.median) ? { value: r.median, itemStyle: { color: r.median >= 0 ? c.pos : c.neg } } : null)) },
        { name: "Share above issue", type: "line", yAxisIndex: 1, data: rows.map((r) => (isNum(r.share) ? r.share : null)), itemStyle: { color: c.info }, symbolSize: 5 },
      ],
    })} />
  );
}
