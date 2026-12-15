"use client";
import type { AxisAssessment } from "@/lib/types";
import { Badge, Card, Empty } from "../ui";
import { ProvenanceChip } from "../provenance";
import { DISCLAIMER } from "@/lib/disclaimer";
import { isNum } from "@/lib/format";

const AXES: AxisAssessment["axis"][] = ["business_quality", "valuation", "governance_forensics", "listing_outlook", "post_listing_outlook"];
const AXIS_TITLE: Record<string, string> = { business_quality: "Business quality", valuation: "Valuation", governance_forensics: "Governance & forensics", listing_outlook: "Listing outlook", post_listing_outlook: "Post-listing outlook", summary: "Derived summary label" };

function AxisCard({ a }: { a: AxisAssessment }) {
  return (
    <Card title={AXIS_TITLE[a.axis] ?? a.axis}>
      <div className="flex items-center gap-2">
        <span className="text-base font-semibold">{a.label}</span>
        {a.insufficient && <Badge tone="warn">insufficient evidence</Badge>}
        <span className="mono ml-auto text-muted" title="Score as supplied by the rules/agent; scale defined by rule_version">{isNum(a.score) ? a.score.toFixed(2) : <span title="No score: evidence insufficient or not computed.">—</span>}</span>
      </div>
      <p className="mt-1 text-muted">{a.rationale}</p>
      <div className="mt-1 flex items-center gap-1 text-[11px] text-muted">rule <span className="mono">{a.rule_version}</span><ProvenanceChip dataClass="derived" evidence={a.evidence} title={AXIS_TITLE[a.axis] ?? a.axis} note="Rule-based axis assessment." /></div>
    </Card>
  );
}

export function FinalVerdict({ assessments }: { assessments: AxisAssessment[] | undefined }) {
  const list = assessments ?? [];
  const axes = AXES.map((k) => list.find((a) => a.axis === k)).filter((a): a is AxisAssessment => !!a);
  const summary = list.find((a) => a.axis === "summary");
  return (
    <div className="space-y-3" data-testid="final-verdict">
      {axes.length === 0 && !summary ? <Empty title="No assessments yet" why="The API returned no axis assessments for this IPO. They are produced by the rule engine and research runs; nothing is estimated client-side." /> : (
        <>
          <p className="text-muted">Axis ratings first; the derived label follows only as a summary of them.</p>
          <div className="grid gap-3 md:grid-cols-2">{axes.map((a) => <AxisCard key={a.axis} a={a} />)}</div>
          {summary && <div className="border-t border-border pt-3"><AxisCard a={summary} /></div>}
        </>
      )}
      <p className="rounded border border-border bg-panel2 p-2 text-[11px] text-muted">{DISCLAIMER}</p>
    </div>
  );
}
