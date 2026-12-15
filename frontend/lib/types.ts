// Mirrors backend/ipo_intel/contracts.py and docs/API_CONTRACT.md.
// Fields the contract does not pin down exactly are optional/nullable: the UI must tolerate their absence.

export type DataClass =
  | "official"
  | "third_party"
  | "derived"
  | "ai_interpretation"
  | "estimate"
  | "unverified";

export type TaskStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "skipped"
  | "blocked"
  | "stalled"
  | "cancelled";

export type EventType =
  | "run.created" | "run.status" | "plan.proposed" | "plan.node_rejected"
  | "task.queued" | "task.started" | "task.progress" | "task.completed" | "task.failed"
  | "task.skipped" | "task.blocked" | "task.stalled"
  | "source.fetched" | "fact.extracted" | "finding.emitted" | "warning" | "llm.call"
  | "review.challenge" | "review.resolved" | "report.section_ready"
  | "run.completed" | "run.failed";

export interface Evidence {
  document_id?: number | null;
  page?: number | null;
  quote?: string | null;
  url?: string | null;
  source_id?: string | null;
  title?: string | null;
  verification?: "unverified" | "quote_matched" | "quote_mismatch" | "recomputed" | "human_verified";
  // Optional extras the API may attach for the drawer
  retrieved_at?: string | null;
  available_at?: string | null;
  data_class?: DataClass | null;
}

export type FindingType = "fact" | "reported_claim" | "opinion" | "inference" | "warning" | "red_flag";
export interface Finding {
  claim: string;
  type: FindingType;
  data_class: DataClass;
  evidence: Evidence[];
  confidence: number;
  materiality: "high" | "medium" | "low";
  axis: string;
}

export interface Calculation { name: string; formula_ref: string; inputs: Record<string, unknown>; result: unknown; unit?: string | null }
export interface Usage { input_tokens: number; output_tokens: number; cache_read_tokens: number; cost_usd: number; llm_calls: number }
export interface Executor { kind: "code" | "llm"; model?: string | null; effort?: string | null }

export interface AgentEnvelope {
  task_key: string;
  role: string;
  objective: string;
  executor: Executor;
  inputs: Record<string, unknown>;
  data_collected: string[];
  sources: Evidence[];
  findings: Finding[];
  calculations: Calculation[];
  confidence: number;
  missing_information: string[];
  contradictions: { with_task?: string | null; detail: string }[];
  recommendation_to_orchestrator?: string | null;
  usage: Usage;
  output: Record<string, unknown>;
}

export interface PlanTask {
  key: string; role: string; task_type: string; title: string; objective: string;
  depends_on: string[]; params: Record<string, unknown>; weight: number;
}
export interface ResearchPlan { rationale: string; tasks: PlanTask[] }

export interface RunEvent {
  id: number;
  run_id: number;
  task_key: string | null;
  ts: string;
  type: EventType;
  payload: Record<string, unknown>;
}

export interface Interval { level: number; lo: number; hi: number }
export interface DistributionBin { gain: number; prob: number }
export interface Factor { feature: string; label: string; value: number | string | null; contribution: number }
export interface Analog {
  ipo_id: number | null; company_name: string; year: number | null;
  listing_gain: number | null; similarity?: number | null;
}

export interface GMPView {
  available: boolean;
  grade: "D";
  label: string;
  observed_on?: string | null;
  timing?: string | null;
  n_quotes: number;
  gmp_mid?: number | null;
  implied_gain?: number | null;
  dispersion?: number | null;
  calibrated_median?: number | null;
  interval80?: Interval | null;
  probabilities: Record<string, number>;
  track_record: Record<string, unknown>;
  stale_days?: number | null;
  warnings: string[];
  tracker?: string | null; // not in contract; shown if the API supplies it
}

export interface PredictionOut {
  ipo_id: number | null;
  stage: "A" | "B" | "L";
  cutoff: string | null;
  model_id: string;
  method: string;
  evidence_status: "sufficient" | "insufficient";
  insufficient_reasons: string[];
  point_forecast_shown: boolean;
  median_gain?: number | null;
  mean_gain?: number | null;
  interval80?: Interval | null;
  quantiles: Record<string, number>;
  probabilities: Record<string, number>;
  distribution: DistributionBin[];
  expected_listing_price?: number | null;
  baselines: Record<string, number | null>;
  gmp?: GMPView | null;
  top_factors: Factor[];
  analogs: Analog[];
  track_record: Record<string, unknown>;
  warnings: string[];
}
export type PredictionsByStage = { A?: PredictionOut | null; B?: PredictionOut | null; L?: PredictionOut | null };

export interface AxisAssessment {
  axis: "business_quality" | "valuation" | "governance_forensics" | "listing_outlook" | "post_listing_outlook" | "summary";
  label: string;
  score?: number | null;
  rule_version: string;
  rationale: string;
  evidence: Evidence[];
  insufficient: boolean;
}

// ---- API-level shapes (API_CONTRACT.md)
export interface Health {
  status: string; db: boolean; llm_configured: boolean; web_research_enabled: boolean;
  models?: { orchestrator?: string; analyst?: string; extractor?: string }; version?: string;
}

export interface IPOSummary {
  id: number; company_name: string; nse_symbol?: string | null; board?: string | null; status?: string | null;
  sector?: string | null; industry?: string | null;
  open_date?: string | null; close_date?: string | null; listing_date?: string | null;
  issue_price?: number | null; price_band_low?: number | null; price_band_high?: number | null;
  issue_size_cr?: number | null; ofs_fraction?: number | null; subscription_total?: number | null;
  listing_gain?: number | null; day1_return?: number | null; gmp_implied_gain?: number | null;
  quality_flags?: string[]; data_class?: DataClass | null; source_id?: string | null;
}
export interface Paged<T> { items: T[]; total: number }

export interface PeerRow { [k: string]: unknown }
export interface SourceOut {
  source_id: string; name: string; publisher?: string | null; url?: string | null; data_class: DataClass;
  reliability?: string | number | null; license?: string | null; retrieved_at?: string | null;
  published_at?: string | null; notes?: string | null; record_count?: number | null;
}
export interface DocumentOut {
  id: number; ipo_id?: number | null; doc_type: string; title?: string | null; url?: string | null;
  n_pages?: number | null; sha256?: string | null; retrieved_at?: string | null;
  sections?: { key: string; title: string; page_start: number; page_end: number }[];
}
export interface ReportSummary { id: number; run_id?: number | null; ipo_id?: number | null; company_name?: string | null; title: string; created_at: string; version?: number | null }
export interface RunSummary {
  id: number; query: string; ipo_id?: number | null; company_name?: string | null; mode: string; status: string;
  created_at: string; started_at?: string | null; finished_at?: string | null;
  cost_usd?: number | null; input_tokens?: number | null; output_tokens?: number | null;
  tasks_total?: number | null; tasks_done?: number | null; tasks_failed?: number | null; report_id?: number | null;
}
export interface TaskOut {
  id: number; key: string; role: string; task_type: string; title: string; objective?: string | null;
  depends_on: string[]; executor: "code" | "llm"; model?: string | null; status: TaskStatus;
  progress?: number | null; weight: number; attempt?: number | null;
  started_at?: string | null; finished_at?: string | null; error?: string | null;
  envelope?: AgentEnvelope | null;
  heartbeat_at?: string | null; // not in contract; used for heartbeat age only if supplied
}
export interface RunDetail extends RunSummary {
  plan?: ResearchPlan | null; planner?: "llm" | "rules" | null; tasks: TaskOut[];
  usage_by_model?: Record<string, { calls: number; input_tokens: number; output_tokens: number; cost_usd: number }>;
  budget_usd?: number | null; error?: string | null;
}
export interface ReportSection { key: string; title: string; markdown: string; status?: string }
export interface ReportDetail extends ReportSummary { sections: ReportSection[]; markdown?: string; html?: string }

export interface IPODetail extends IPOSummary {
  company?: { id: number; legal_name?: string | null; cin?: string | null; isin?: string | null; website?: string | null; description?: string | null } | null;
  lot_size?: number | null; face_value?: number | null; fresh_issue_cr?: number | null; ofs_cr?: number | null;
  lead_managers?: string[] | string | null; registrar?: string | null; prospectus_url?: string | null;
  subscription?: Record<string, unknown>[]; listing?: Record<string, unknown>[]; gmp_observations?: Record<string, unknown>[];
  anchors?: Record<string, unknown>[]; documents?: DocumentOut[]; peers?: PeerRow[];
  assessments?: AxisAssessment[]; latest_run?: RunSummary | null; reports?: ReportSummary[]; sources?: SourceOut[];
}

export interface RedFlag {
  rule_id: string; severity: "info" | "watch" | "concern" | "severe"; title: string; detail: string;
  evidence?: Evidence[]; data_class?: DataClass;
}
export interface RiskOut { flags: RedFlag[]; findings: Finding[]; run_id?: number | null }
export interface ValuationOut {
  metrics?: Record<string, unknown>; peers?: PeerRow[]; comparison?: Record<string, unknown> | null;
  assessment?: AxisAssessment | null; missing?: string[];
}
export interface FinancialsOut {
  lines: Record<string, unknown>[];
  ratios: Record<string, { value: number | null; formula_ref?: string; period?: string | null }>;
  anomalies: RedFlag[];
}

export interface Dashboard {
  counts?: Record<string, number | null>;
  base_rates?: { n?: number | null; share_open_above_issue?: number | null; median_listing_gain?: number | null; mean_listing_gain?: number | null; share_close_below_issue?: number | null; period?: string | null } | null;
  model_summary?: { model_id: string; stage?: string; role?: string; headline_metric?: string; value?: number | null; baseline_value?: number | null; gate_passed?: boolean | null }[];
  pipeline?: IPOSummary[]; recent_runs?: RunSummary[]; recent_reports?: ReportSummary[];
  by_year?: { year: number; n: number; share_open_above_issue?: number | null; median_gain?: number | null }[];
  by_sector?: { sector: string; n: number; median_gain?: number | null; share_open_above_issue?: number | null }[];
  data_warnings?: string[];
}

export interface HistoryStat { group: string | number; n: number; share_open_above_issue?: number | null; median_gain?: number | null; mean_gain?: number | null; share_close_below_issue?: number | null }

export interface SettingsOut {
  models?: Record<string, string>; efforts?: Record<string, string>;
  run_budget_usd?: number | null; monthly_budget_usd?: number | null; month_to_date_cost_usd?: number | null;
  llm_configured?: boolean; web_research_enabled?: boolean;
}

export interface ModelPerformance {
  models?: { model_id: string; task?: string; stage?: string; role?: string; trained_at?: string; train_start?: string; train_end?: string;
    gate?: { passed?: boolean; criteria?: { name: string; value?: number | null; threshold?: number | null; passed?: boolean }[] }; card_markdown?: string }[];
  backtests?: Record<string, Record<string, unknown>>;
  gmp_study?: Record<string, unknown> | null;
  data_quality?: Record<string, unknown> | null;
}
