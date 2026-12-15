"use client";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import type { EChartsOption } from "echarts";

const ReactECharts = dynamic(() => import("echarts-for-react"), { ssr: false, loading: () => <div className="h-full" /> });

export function palette() {
  if (typeof window === "undefined") return { fg: "#d8dee9", muted: "#8590a2", border: "#252c38", pos: "#34d399", neg: "#f87171", info: "#60a5fa", warn: "#fbbf24" };
  const s = getComputedStyle(document.documentElement);
  const g = (n: string) => s.getPropertyValue(n).trim();
  return { fg: g("--fg"), muted: g("--muted"), border: g("--border"), pos: g("--pos"), neg: g("--neg"), info: g("--info"), warn: g("--warn") };
}

/** Thin echarts wrapper that re-themes when the html class changes. */
export function Chart({ option, height = 220 }: { option: (p: ReturnType<typeof palette>) => EChartsOption; height?: number }) {
  const [p, setP] = useState(palette());
  useEffect(() => {
    setP(palette());
    const mo = new MutationObserver(() => setP(palette()));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => mo.disconnect();
  }, []);
  return (
    <ReactECharts
      option={{ backgroundColor: "transparent", textStyle: { color: p.fg, fontFamily: "Inter Variable, sans-serif", fontSize: 11 }, animation: false, ...option(p) }}
      style={{ height, width: "100%" }}
      notMerge
    />
  );
}
