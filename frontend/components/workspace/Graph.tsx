"use client";
import { useMemo } from "react";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { TaskOut } from "@/lib/types";
import { LOUD, STATUS_META } from "./status";
import { cn } from "@/lib/cn";

type TaskNodeData = { task: TaskOut; selected: boolean } & Record<string, unknown>;

function TaskNode({ data }: NodeProps<Node<TaskNodeData>>) {
  const t = data.task;
  const m = STATUS_META[t.status];
  const loud = LOUD.includes(t.status);
  return (
    <div
      className={cn("w-[210px] rounded border bg-panel px-2 py-1.5 text-xs shadow-sm", t.status === "running" && "running-pulse", data.selected && "ring-1 ring-accent")}
      style={{ borderColor: m.color, borderWidth: loud ? 2 : 1, background: loud ? `color-mix(in srgb, ${m.color} 12%, var(--panel))` : undefined }}
      data-testid={`task-node-${t.key}`} data-status={t.status}
    >
      <Handle type="target" position={Position.Left} style={{ opacity: 0 }} />
      <div className="flex items-center justify-between gap-1">
        <span className="truncate font-medium" title={t.title}>{t.title}</span>
        <span className="mono shrink-0 text-[10px] font-bold" style={{ color: m.color }}>{m.label}</span>
      </div>
      <div className="mt-0.5 flex items-center justify-between text-[10px] text-muted">
        <span className="truncate">{t.role.replace(/_/g, " ")}</span>
        <span>{t.executor}{t.executor === "llm" && t.model ? ` · ${t.model}` : ""}</span>
      </div>
      {t.status === "running" && typeof t.progress === "number" && (
        <div className="mt-1 h-1 rounded bg-panel2"><div className="h-1 rounded bg-info" style={{ width: `${Math.round(t.progress * 100)}%` }} /></div>
      )}
      {loud && t.error && <div className="mt-1 line-clamp-2 text-[10px]" style={{ color: m.color }} title={t.error}>{t.error}</div>}
      <Handle type="source" position={Position.Right} style={{ opacity: 0 }} />
    </div>
  );
}
const nodeTypes = { task: TaskNode };

/** Depth = longest dependency chain to the task. Unknown deps are ignored (and shown as a layout warning by the caller). */
export function layoutDepths(tasks: TaskOut[]): Map<string, number> {
  const byKey = new Map(tasks.map((t) => [t.key, t]));
  const memo = new Map<string, number>();
  const visiting = new Set<string>();
  const depth = (k: string): number => {
    if (memo.has(k)) return memo.get(k)!;
    if (visiting.has(k)) return 0; // cycle guard
    visiting.add(k);
    const deps = (byKey.get(k)?.depends_on ?? []).filter((d) => byKey.has(d));
    const d = deps.length ? 1 + Math.max(...deps.map(depth)) : 0;
    visiting.delete(k);
    memo.set(k, d);
    return d;
  };
  tasks.forEach((t) => depth(t.key));
  return memo;
}

export function TaskGraph({ tasks, selected, onSelect }: { tasks: TaskOut[]; selected: string | null; onSelect: (k: string) => void }) {
  const { nodes, edges } = useMemo(() => {
    const depths = layoutDepths(tasks);
    const layerCount = new Map<number, number>();
    const nodes: Node<TaskNodeData>[] = tasks.map((t) => {
      const d = depths.get(t.key) ?? 0;
      const row = layerCount.get(d) ?? 0;
      layerCount.set(d, row + 1);
      return { id: t.key, type: "task", position: { x: d * 260, y: row * 92 }, data: { task: t, selected: selected === t.key }, draggable: false };
    });
    const keys = new Set(tasks.map((t) => t.key));
    const edges: Edge[] = tasks.flatMap((t) => t.depends_on.filter((d) => keys.has(d)).map((d) => {
      const src = tasks.find((x) => x.key === d)!;
      const c = STATUS_META[src.status].color;
      return { id: `${d}->${t.key}`, source: d, target: t.key, markerEnd: { type: MarkerType.ArrowClosed, color: c }, style: { stroke: c }, animated: t.status === "running" };
    }));
    return { nodes, edges };
  }, [tasks, selected]);
  return (
    <div className="h-[420px] rounded border border-border bg-panel" data-testid="task-graph">
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{ padding: 0.15 }} nodesConnectable={false}
        onNodeClick={(_, n) => onSelect(n.id)} proOptions={{ hideAttribution: true }} minZoom={0.3}>
        <Background gap={20} color="var(--border)" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
