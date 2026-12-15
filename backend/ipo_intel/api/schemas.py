"""Response/request models mirroring docs/API_CONTRACT.md. Shared shapes come from ipo_intel.contracts."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..contracts import AgentEnvelope, AxisAssessment, DataClassT, ResearchPlan  # noqa: F401


# ------------------------------------------------------------------ system
class ModelNames(BaseModel):
    orchestrator: str
    analyst: str
    extractor: str


class HealthOut(BaseModel):
    status: str
    db: bool
    llm_configured: bool
    web_research_enabled: bool
    models: ModelNames
    version: str
    disclaimer: str          # extension: contracts.DISCLAIMER


class SettingsOut(BaseModel):
    models: ModelNames
    efforts: ModelNames
    run_budget_usd: float
    monthly_budget_usd: float
    month_to_date_cost_usd: float
    llm_configured: bool
    web_research_enabled: bool


class SourceOut(BaseModel):
    source_id: str
    name: str
    publisher: str
    url: str | None = None
    data_class: str
    reliability: str
    license: str
    retrieved_at: datetime | None = None
    published_at: str | None = None
    notes: str | None = None
    record_count: int = 0


# ------------------------------------------------------------------ ipos
class IPOSummary(BaseModel):
    id: int
    company_name: str
    nse_symbol: str | None = None
    board: str | None = None
    status: str
    sector: str | None = None
    industry: str | None = None
    open_date: date | None = None
    close_date: date | None = None
    listing_date: date | None = None
    issue_price: float | None = None
    price_band_low: float | None = None
    price_band_high: float | None = None
    issue_size_cr: float | None = None
    ofs_fraction: float | None = None
    subscription_total: float | None = None
    listing_gain: float | None = None          # open / issue price - 1 (NSE row, else BSE)
    day1_return: float | None = None           # listing-day close / issue price - 1 (same exchange rule)
    gmp_implied_gain: float | None = None      # latest GMP mid / issue price (unofficial, grade D)
    quality_flags: list[str] = Field(default_factory=list)
    data_class: str
    source_id: str


class IPOList(BaseModel):
    items: list[IPOSummary]
    total: int


class CompanyOut(BaseModel):
    id: int
    legal_name: str
    cin: str | None = None
    isin: str | None = None
    website: str | None = None
    description: str | None = None


class SubscriptionOut(BaseModel):
    id: int
    as_of: datetime | None = None
    issue_day: int | None = None
    category: str
    times_subscribed: float | None = None
    applications: int | None = None
    is_final: bool
    source_id: str
    data_class: str


class ListingOut(BaseModel):
    exchange: str
    listing_price: float | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    volume: int | None = None
    listing_gain: float | None = None
    day1_return: float | None = None
    source_id: str
    data_class: str


class GMPObsOut(BaseModel):
    id: int
    observed_on: date | None = None
    timing: str
    gmp_low: float | None = None
    gmp_high: float | None = None
    gmp_mid: float | None = None
    issue_price_ref: float | None = None
    implied_gain: float | None = None
    tracker: str | None = None
    source_id: str
    data_class: str
    label: str = "Unofficial grey-market quote (grade D)"
    notes: str | None = None


class AnchorOut(BaseModel):
    id: int
    investor: str
    investor_type: str | None = None
    shares: int | None = None
    amount_cr: float | None = None
    available_at: date | None = None
    source_id: str


class SectionOut(BaseModel):
    key: str
    title: str
    page_start: int
    page_end: int


class DocumentOut(BaseModel):
    id: int
    ipo_id: int | None = None
    doc_type: str
    title: str | None = None
    url: str | None = None
    n_pages: int | None = None
    sha256: str
    retrieved_at: datetime | None = None
    status: str | None = None


class DocumentDetail(DocumentOut):
    sections: list[SectionOut] = Field(default_factory=list)


class PageOut(BaseModel):
    page_no: int
    text: str


class UploadOut(BaseModel):
    document_id: int
    n_pages: int | None = None
    sections: list[SectionOut] = Field(default_factory=list)
    facts_extracted: int | None = None             # extension: offer-term facts (with page + quote)
    facts_quote_matched: int | None = None
    financial_lines_extracted: int | None = None
    extraction_error: str | None = None            # set when extraction failed; the document is still stored


class PeerOut(BaseModel):
    peer_name: str
    peer_symbol: str | None = None
    origin: str
    metrics: dict[str, Any] = Field(default_factory=dict)
    page: int | None = None
    rationale: str | None = None
    source_id: str | None = None
    data_class: str


class RunSummary(BaseModel):
    id: int
    query: str
    ipo_id: int | None = None
    company_name: str | None = None
    mode: str
    status: str
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    cost_usd: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    tasks_total: int = 0
    tasks_done: int = 0
    tasks_failed: int = 0
    report_id: int | None = None


class ReportSummary(BaseModel):
    id: int
    run_id: int | None = None
    ipo_id: int | None = None
    company_name: str | None = None
    title: str
    created_at: datetime | None = None
    version: int


class IPODetail(IPOSummary):
    company: CompanyOut
    lot_size: int | None = None
    face_value: float | None = None
    fresh_issue_cr: float | None = None
    ofs_cr: float | None = None
    lead_managers: list[str] = Field(default_factory=list)
    registrar: str | None = None
    prospectus_url: str | None = None
    subscription: list[SubscriptionOut] = Field(default_factory=list)
    listing: list[ListingOut] = Field(default_factory=list)
    gmp_observations: list[GMPObsOut] = Field(default_factory=list)
    anchors: list[AnchorOut] = Field(default_factory=list)
    documents: list[DocumentOut] = Field(default_factory=list)
    peers: list[PeerOut] = Field(default_factory=list)
    assessments: list[AxisAssessment] = Field(default_factory=list)
    latest_run: RunSummary | None = None
    reports: list[ReportSummary] = Field(default_factory=list)
    sources: list[SourceOut] = Field(default_factory=list)


class FinancialLineOut(BaseModel):
    id: int
    period_label: str | None = None
    period_end: date | None = None
    period_months: int | None = None
    period_index: int | None = None
    consolidated: bool | None = None
    statement: str | None = None
    line_item: str
    value: float | None = None
    unit: str
    page: int | None = None
    quote: str | None = None
    data_class: str
    extraction_method: str | None = None
    verification: str
    document_id: int | None = None
    source_id: str | None = None


class FinancialsOut(BaseModel):
    lines: list[FinancialLineOut]
    ratios: dict[str, dict[str, Any]]
    anomalies: list[Any]
    anomalies_unavailable_reason: str | None = None   # extension: set when red-flag engine is missing


class ValuationOut(BaseModel):
    metrics: Any = None
    peers: list[Any] = Field(default_factory=list)
    comparison: Any = None
    assessment: AxisAssessment | None = None
    missing: list[str] = Field(default_factory=list)


class RiskOut(BaseModel):
    flags: list[Any]
    findings: list[Any]
    run_id: int | None = None
    flags_unavailable_reason: str | None = None       # extension
    not_evaluated: list[Any] = []                     # extension: rules skipped for missing inputs (+ what is missing)


# ------------------------------------------------------------------ manual entry
SUB_CATEGORIES = Literal["qib", "nii", "bnii", "snii", "retail", "employee", "shareholder", "total"]


class SubscriptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    as_of: datetime
    issue_day: int | None = Field(None, ge=1, le=10)
    category: SUB_CATEGORIES
    times_subscribed: float = Field(ge=0)
    applications: int | None = Field(None, ge=0)
    is_final: bool = False


class GMPIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observed_on: date
    gmp_low: float
    gmp_high: float | None = None
    tracker: str = Field(min_length=1)
    timing: Literal["pre_open", "bidding", "post_close", "listing_eve", "unknown"] = "unknown"
    issue_price_ref: float | None = Field(None, gt=0)   # price the quote is against (upper band before pricing)
    notes: str | None = None


class IPOPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["drhp_filed", "rhp_filed", "upcoming", "open", "closed", "listed", "withdrawn", "lapsed"] | None = None
    open_date: date | None = None
    close_date: date | None = None
    listing_date: date | None = None
    allotment_date: date | None = None
    price_band_low: float | None = Field(None, gt=0)
    price_band_high: float | None = Field(None, gt=0)
    issue_price: float | None = Field(None, gt=0)
    lot_size: int | None = Field(None, gt=0)
    face_value: float | None = Field(None, gt=0)
    issue_size_cr: float | None = Field(None, ge=0)
    fresh_issue_cr: float | None = Field(None, ge=0)
    ofs_cr: float | None = Field(None, ge=0)
    ofs_fraction: float | None = Field(None, ge=0, le=1)
    pre_issue_shares: int | None = Field(None, gt=0)
    post_issue_shares: int | None = Field(None, gt=0)
    promoter_holding_pre: float | None = Field(None, ge=0, le=100)
    promoter_holding_post: float | None = Field(None, ge=0, le=100)
    lead_managers: list[str] | None = None
    registrar: str | None = None
    sector: str | None = None
    industry: str | None = None
    prospectus_url: str | None = None


# ------------------------------------------------------------------ runs
class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=4000)
    ipo_id: int | None = None
    mode: Literal["full", "code_only", "external"] = "full"   # external: LLM tasks wait for a Claude Code worker
    budget_usd: float | None = Field(None, gt=0)


class TaskOut(BaseModel):
    id: int
    key: str
    role: str
    task_type: str
    title: str
    objective: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    executor: str
    model: str | None = None
    status: str
    progress: float | None = None
    weight: float | None = None
    attempt: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    heartbeat_at: datetime | None = None               # extension: last heartbeat written by a live worker
    error: str | None = None
    envelope: AgentEnvelope | None = None


class RunDetail(RunSummary):
    plan: ResearchPlan | None = None
    planner: Literal["llm", "rules"] | None = None
    tasks: list[TaskOut] = Field(default_factory=list)
    usage_by_model: dict[str, dict[str, float | int]] = Field(default_factory=dict)
    budget_usd: float | None = None
    error: str | None = None


class ReportSection(BaseModel):
    key: str | None = None
    title: str | None = None
    markdown: str | None = None
    status: str | None = None


class ReportDetail(ReportSummary):
    sections: list[ReportSection] = Field(default_factory=list)
    markdown: str | None = None
    html: str | None = None
    disclaimer: str          # extension: contracts.DISCLAIMER


# ------------------------------------------------------------------ dashboard / history
class Counts(BaseModel):
    historical_ipos: int
    with_listing_outcome: int
    upcoming: int
    documents: int
    research_runs: int
    reports: int


class BaseRates(BaseModel):
    n: int
    share_open_above_issue: float | None = None
    median_listing_gain: float | None = None
    mean_listing_gain: float | None = None
    share_close_below_issue: float | None = None
    period: str | None = None


class ModelSummaryRow(BaseModel):
    model_id: str
    stage: str
    role: str
    headline_metric: str | None = None
    value: float | None = None
    baseline_value: float | None = None
    gate_passed: bool | None = None


class YearRow(BaseModel):
    year: int
    n: int
    share_open_above_issue: float | None = None
    median_gain: float | None = None


class SectorRow(BaseModel):
    sector: str
    n: int
    median_gain: float | None = None
    share_open_above_issue: float | None = None


class DashboardOut(BaseModel):
    counts: Counts
    base_rates: BaseRates
    model_summary: list[ModelSummaryRow]
    pipeline: list[IPOSummary]
    recent_runs: list[RunSummary]
    recent_reports: list[ReportSummary]
    by_year: list[YearRow]
    by_sector: list[SectorRow]
    data_warnings: list[str]
    disclaimer: str          # extension: contracts.DISCLAIMER


class HistoryRow(BaseModel):
    group: str | int
    n: int
    share_open_above_issue: float | None = None
    median_gain: float | None = None
    mean_gain: float | None = None
    share_close_below_issue: float | None = None
