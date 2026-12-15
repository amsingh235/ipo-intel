"""Cross-module data contracts (Pydantic v2). Agents, the API and the frontend all speak these shapes.
Change them only deliberately: docs/API_CONTRACT.md mirrors them for the frontend."""
from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

DataClassT = Literal["official", "third_party", "derived", "ai_interpretation", "estimate", "unverified"]


# ------------------------------------------------------------------------------ agents & runs
class AgentRole(str, Enum):
    ORCHESTRATOR = "orchestrator"
    HISTORICAL = "historical_researcher"
    FINANCIAL = "financial_analyst"
    FORENSIC = "drhp_forensic_analyst"
    INDUSTRY = "industry_analyst"
    NEWS = "news_analyst"
    VALUATION = "valuation_analyst"
    QUANT = "quant_analyst"
    RISK = "risk_analyst"
    REVIEWER = "independent_reviewer"


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"        # not needed (e.g. no document) - reason in error
    BLOCKED = "blocked"        # cannot run: missing prerequisite (e.g. no API key, dependency failed)
    STALLED = "stalled"        # no heartbeat within settings().task_stall_seconds
    CANCELLED = "cancelled"


class EventType(str, Enum):
    RUN_CREATED = "run.created"
    RUN_STATUS = "run.status"
    PLAN_PROPOSED = "plan.proposed"
    PLAN_NODE_REJECTED = "plan.node_rejected"
    TASK_QUEUED = "task.queued"
    TASK_STARTED = "task.started"
    TASK_PROGRESS = "task.progress"          # real units only: {"done": 140, "total": 512, "unit": "pages", "note": ...}
    TASK_COMPLETED = "task.completed"
    TASK_FAILED = "task.failed"
    TASK_SKIPPED = "task.skipped"
    TASK_BLOCKED = "task.blocked"
    TASK_STALLED = "task.stalled"
    SOURCE_FETCHED = "source.fetched"        # {"url"|"document_id", "title", "data_class"}
    FACT_EXTRACTED = "fact.extracted"        # {"fact_id", "field", "value", "page", "verification"}
    FINDING_EMITTED = "finding.emitted"      # contracts.Finding
    WARNING = "warning"
    LLM_CALL = "llm.call"                    # {"model", "input_tokens", "output_tokens", "cache_read_tokens", "cost_usd", "latency_ms", "stop_reason"}
    REVIEW_CHALLENGE = "review.challenge"
    REVIEW_RESOLVED = "review.resolved"
    REPORT_SECTION_READY = "report.section_ready"
    RUN_COMPLETED = "run.completed"
    RUN_FAILED = "run.failed"


class Evidence(BaseModel):
    document_id: int | None = None
    page: int | None = None
    quote: str | None = None
    url: str | None = None
    source_id: str | None = None
    title: str | None = None
    verification: Literal["unverified", "quote_matched", "quote_mismatch", "recomputed", "human_verified"] = "unverified"


class Finding(BaseModel):
    claim: str
    type: Literal["fact", "reported_claim", "opinion", "inference", "warning", "red_flag"] = "inference"
    data_class: DataClassT = "ai_interpretation"
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float = Field(0.5, ge=0, le=1)
    materiality: Literal["high", "medium", "low"] = "medium"
    axis: Literal["business_quality", "valuation", "governance_forensics", "listing_outlook",
                  "post_listing_outlook", "general"] = "general"


class Calculation(BaseModel):
    name: str
    formula_ref: str                      # e.g. 'analytics.ratios.roce@v1' (code, never an LLM)
    inputs: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    unit: str | None = None


class Contradiction(BaseModel):
    with_task: str | None = None
    detail: str


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    llm_calls: int = 0


class Executor(BaseModel):
    kind: Literal["code", "llm"]
    model: str | None = None
    effort: str | None = None


class AgentEnvelope(BaseModel):
    """What every agent task returns to the orchestrator (Blueprint §7.3)."""
    task_key: str
    role: AgentRole
    objective: str
    executor: Executor
    inputs: dict[str, Any] = Field(default_factory=dict)
    data_collected: list[str] = Field(default_factory=list)
    sources: list[Evidence] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)
    confidence: float = Field(0.5, ge=0, le=1)
    missing_information: list[str] = Field(default_factory=list)
    contradictions: list[Contradiction] = Field(default_factory=list)
    recommendation_to_orchestrator: str | None = None
    usage: Usage = Field(default_factory=Usage)
    output: dict[str, Any] = Field(default_factory=dict)   # structured payload specific to the task type


class PlanTask(BaseModel):
    key: str
    role: AgentRole
    task_type: str
    title: str
    objective: str
    depends_on: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    weight: float = 1.0


class ResearchPlan(BaseModel):
    rationale: str
    tasks: list[PlanTask]


class RunEvent(BaseModel):
    id: int
    run_id: int
    task_key: str | None = None
    ts: datetime
    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------------------------ predictions
class Interval(BaseModel):
    level: float = 0.8
    lo: float
    hi: float


class DistributionBin(BaseModel):
    gain: float        # bin centre, simple return (0.12 = +12%)
    prob: float        # probability mass


class Factor(BaseModel):
    feature: str
    label: str
    value: float | str | None
    contribution: float          # SHAP in log-return units (+ pushes listing up)


class Analog(BaseModel):
    ipo_id: int | None = None
    company_name: str
    year: int | None
    listing_gain: float | None
    similarity: float | None = None


class GMPView(BaseModel):
    """GMP is shown, never hidden, never blended silently. Grade D, unofficial."""
    available: bool
    grade: Literal["D"] = "D"
    label: str = "Unofficial grey-market quote (not an exchange price)"
    observed_on: date | None = None
    timing: str | None = None
    n_quotes: int = 0
    gmp_mid: float | None = None
    implied_gain: float | None = None
    dispersion: float | None = None                   # (max-min)/issue price across trackers on the latest date
    calibrated_median: float | None = None            # after historical calibration of GMP errors
    interval80: Interval | None = None
    probabilities: dict[str, float] = Field(default_factory=dict)
    track_record: dict[str, Any] = Field(default_factory=dict)   # {"n", "mae", "coverage80", "period"}
    stale_days: int | None = None
    tracker: str | None = None                        # tracker name(s) behind the latest quote, comma-joined
    warnings: list[str] = Field(default_factory=list)


class PredictionOut(BaseModel):
    ipo_id: int | None
    stage: Literal["A", "B", "L"]          # A pre-subscription, B post-subscription, L listing-eve (GMP-aware)
    cutoff: datetime | None
    model_id: str
    method: str                            # plain-language description of how this number was produced
    evidence_status: Literal["sufficient", "insufficient"]
    insufficient_reasons: list[str] = Field(default_factory=list)
    point_forecast_shown: bool              # False at stage A: base rates only (no skill, Blueprint §2.1)
    median_gain: float | None = None
    mean_gain: float | None = None
    interval80: Interval | None = None
    quantiles: dict[str, float] = Field(default_factory=dict)        # "q05".."q95"
    probabilities: dict[str, float] = Field(default_factory=dict)    # gain_gt_0, gain_gt_10, gain_gt_20, gain_gt_30, loss
    distribution: list[DistributionBin] = Field(default_factory=list)
    expected_listing_price: float | None = None
    baselines: dict[str, float | None] = Field(default_factory=dict)
    gmp: GMPView | None = None
    top_factors: list[Factor] = Field(default_factory=list)
    analogs: list[Analog] = Field(default_factory=list)
    track_record: dict[str, Any] = Field(default_factory=dict)        # walk-forward metrics of this model
    warnings: list[str] = Field(default_factory=list)


class AxisAssessment(BaseModel):
    axis: Literal["business_quality", "valuation", "governance_forensics", "listing_outlook",
                  "post_listing_outlook", "summary"]
    label: str
    score: float | None = None
    rule_version: str
    rationale: str
    evidence: list[Evidence] = Field(default_factory=list)
    insufficient: bool = False


DISCLAIMER = (
    "Research and education only. Not investment advice, not a recommendation to subscribe, buy or sell, "
    "and not a solicitation. Forecasts are probabilistic, can be wrong, and past performance does not "
    "guarantee future results. Grey-market premium (GMP) figures are unofficial, unregulated quotes. "
    "The platform does not execute trades. Consult a SEBI-registered adviser before investing."
)
