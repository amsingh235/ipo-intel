"""ORM models: the single source of truth for the database (PostgreSQL in dev/prod; SQLite works for
unit tests). db/schema.sql is generated from these models (python -m ipo_intel.db.schema_dump).

Conventions (Blueprint §5):
- every fact row: source_id + data_class (+ page/quote when it came from a document)
- available_at = when the information became public (point-in-time); retrieved_at = when we fetched it
- append-only for events, predictions and extracted facts; corrections supersede, never overwrite
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JSONType = JSON().with_variant(JSONB(), "postgresql")
BigIntPK = BigInteger().with_variant(Integer(), "sqlite")   # sqlite autoincrement needs INTEGER


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# --------------------------------------------------------------------------------------- provenance
class Source(Base):
    __tablename__ = "source"
    source_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    publisher: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    data_class: Mapped[str] = mapped_column(String(24))        # official|third_party|derived|ai_interpretation|estimate|unverified
    reliability: Mapped[str] = mapped_column(String(1))        # A|B|C|D
    license: Mapped[str] = mapped_column(Text)
    published_at: Mapped[str | None] = mapped_column(String(40))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sha256: Mapped[str | None] = mapped_column(String(64))
    upstream: Mapped[list] = mapped_column(JSONType, default=list)
    notes: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------------------------------------------- entities
class Company(Base):
    __tablename__ = "company"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    legal_name: Mapped[str] = mapped_column(Text, index=True)
    short_name: Mapped[str | None] = mapped_column(Text)
    nse_symbol: Mapped[str | None] = mapped_column(String(40), index=True)
    bse_code: Mapped[str | None] = mapped_column(String(20))
    isin: Mapped[str | None] = mapped_column(String(12))
    cin: Mapped[str | None] = mapped_column(String(21))
    sector: Mapped[str | None] = mapped_column(Text)
    industry: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    ipos: Mapped[list["IPO"]] = relationship(back_populates="company")


class IPO(Base):
    __tablename__ = "ipo"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id"), index=True)
    external_key: Mapped[str | None] = mapped_column(String(80), unique=True)   # e.g. 'g24:433', 'vendor:prime:12345'
    board: Mapped[str] = mapped_column(String(12), default="mainboard")       # mainboard|sme
    status: Mapped[str] = mapped_column(String(20), index=True)                # drhp_filed|rhp_filed|upcoming|open|closed|listed|withdrawn|lapsed
    issue_type: Mapped[str | None] = mapped_column(String(16))                 # book_built|fixed_price
    exchanges: Mapped[str | None] = mapped_column(String(40))
    drhp_filed_on: Mapped[date | None] = mapped_column(Date)
    rhp_filed_on: Mapped[date | None] = mapped_column(Date)
    price_band_announced_on: Mapped[date | None] = mapped_column(Date)
    anchor_on: Mapped[date | None] = mapped_column(Date)
    open_date: Mapped[date | None] = mapped_column(Date, index=True)
    close_date: Mapped[date | None] = mapped_column(Date, index=True)
    allotment_date: Mapped[date | None] = mapped_column(Date)
    listing_date: Mapped[date | None] = mapped_column(Date, index=True)
    price_band_low: Mapped[float | None] = mapped_column(Float)
    price_band_high: Mapped[float | None] = mapped_column(Float)
    issue_price: Mapped[float | None] = mapped_column(Float)
    lot_size: Mapped[int | None] = mapped_column(Integer)
    face_value: Mapped[float | None] = mapped_column(Float)
    issue_size_cr: Mapped[float | None] = mapped_column(Float)
    fresh_issue_cr: Mapped[float | None] = mapped_column(Float)
    ofs_cr: Mapped[float | None] = mapped_column(Float)
    ofs_fraction: Mapped[float | None] = mapped_column(Float)
    pre_issue_shares: Mapped[int | None] = mapped_column(BigInteger)
    post_issue_shares: Mapped[int | None] = mapped_column(BigInteger)
    promoter_holding_pre: Mapped[float | None] = mapped_column(Float)
    promoter_holding_post: Mapped[float | None] = mapped_column(Float)
    retail_min_amount: Mapped[float | None] = mapped_column(Float)
    lead_managers: Mapped[list] = mapped_column(JSONType, default=list)
    registrar: Mapped[str | None] = mapped_column(Text)
    sector: Mapped[str | None] = mapped_column(Text)
    industry: Mapped[str | None] = mapped_column(Text)
    prospectus_url: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(ForeignKey("source.source_id"))
    data_class: Mapped[str] = mapped_column(String(24))
    quality_flags: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    company: Mapped[Company] = relationship(back_populates="ipos")


class SubscriptionSnapshot(Base):
    __tablename__ = "subscription_snapshot"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int] = mapped_column(ForeignKey("ipo.id"), index=True)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issue_day: Mapped[int | None] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(16))     # qib|nii|bnii|snii|retail|employee|shareholder|total
    times_subscribed: Mapped[float | None] = mapped_column(Float)
    applications: Mapped[int | None] = mapped_column(BigInteger)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False)
    source_id: Mapped[str] = mapped_column(ForeignKey("source.source_id"))
    data_class: Mapped[str] = mapped_column(String(24))


class ListingOutcome(Base):
    __tablename__ = "listing_outcome"
    ipo_id: Mapped[int] = mapped_column(ForeignKey("ipo.id"), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(8), primary_key=True)
    listing_price: Mapped[float | None] = mapped_column(Float)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    source_id: Mapped[str] = mapped_column(ForeignKey("source.source_id"))
    data_class: Mapped[str] = mapped_column(String(24))


class GMPObservation(Base):
    """Grey market premium: UNOFFICIAL (reliability D, data_class 'unverified'). Always timestamped;
    never back-filled; several trackers may quote the same IPO on the same day (dispersion matters)."""
    __tablename__ = "gmp_observation"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int | None] = mapped_column(ForeignKey("ipo.id"), index=True)
    company_name: Mapped[str] = mapped_column(Text)
    nse_symbol: Mapped[str | None] = mapped_column(String(40))
    observed_on: Mapped[date | None] = mapped_column(Date)        # NULL = unknown timing (legacy data)
    timing: Mapped[str] = mapped_column(String(24), default="unknown")  # pre_open|bidding|post_close|listing_eve|unknown
    gmp_low: Mapped[float | None] = mapped_column(Float)
    gmp_high: Mapped[float | None] = mapped_column(Float)
    gmp_mid: Mapped[float | None] = mapped_column(Float)
    issue_price_ref: Mapped[float | None] = mapped_column(Float)
    tracker: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(ForeignKey("source.source_id"))
    data_class: Mapped[str] = mapped_column(String(24), default="unverified")
    notes: Mapped[str | None] = mapped_column(Text)


class AnchorAllocation(Base):
    __tablename__ = "anchor_allocation"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int] = mapped_column(ForeignKey("ipo.id"), index=True)
    investor: Mapped[str] = mapped_column(Text)
    investor_type: Mapped[str | None] = mapped_column(String(40))   # mutual_fund|insurance|fpi_long_only|fpi_other|aif|other
    shares: Mapped[int | None] = mapped_column(BigInteger)
    amount_cr: Mapped[float | None] = mapped_column(Float)
    available_at: Mapped[date | None] = mapped_column(Date)
    source_id: Mapped[str] = mapped_column(ForeignKey("source.source_id"))


class FinancialLine(Base):
    __tablename__ = "financial_line"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int | None] = mapped_column(ForeignKey("ipo.id"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("company.id"))
    document_id: Mapped[int | None] = mapped_column(ForeignKey("document.id"))
    period_label: Mapped[str | None] = mapped_column(String(160))    # 'FY2024', 'H1FY2025', or upstream index 'p0'
    period_end: Mapped[date | None] = mapped_column(Date)
    period_months: Mapped[int | None] = mapped_column(Integer)        # 12 for full year; 3/6/9 for stub periods
    period_index: Mapped[int | None] = mapped_column(Integer)         # 0 = latest in the offer document
    consolidated: Mapped[bool | None] = mapped_column(Boolean)
    statement: Mapped[str | None] = mapped_column(String(4))          # pl|bs|cf
    line_item: Mapped[str] = mapped_column(String(60))                # canonical taxonomy (analytics/taxonomy.py)
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(80))                     # 'INR crore' | 'INR lakh' | 'INR million' | 'unknown'
    page: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str | None] = mapped_column(Text)
    data_class: Mapped[str] = mapped_column(String(24))
    extraction_method: Mapped[str | None] = mapped_column(String(60))
    verification: Mapped[str] = mapped_column(String(20), default="unverified")
    available_at: Mapped[date | None] = mapped_column(Date)
    source_id: Mapped[str | None] = mapped_column(ForeignKey("source.source_id"))


class PeerMapping(Base):
    __tablename__ = "peer_mapping"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int] = mapped_column(ForeignKey("ipo.id"), index=True)
    peer_name: Mapped[str] = mapped_column(Text)
    peer_symbol: Mapped[str | None] = mapped_column(String(40))
    origin: Mapped[str] = mapped_column(String(30))                   # rhp_basis_for_issue_price|analyst|model
    metrics: Mapped[dict] = mapped_column(JSONType, default=dict)     # {pe, eps, ronw_pct, nav, revenue_cr, ...} as stated
    page: Mapped[int | None] = mapped_column(Integer)
    rationale: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[str | None] = mapped_column(ForeignKey("source.source_id"))
    data_class: Mapped[str] = mapped_column(String(24), default="official")


class ValuationSnapshot(Base):
    __tablename__ = "valuation_snapshot"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int] = mapped_column(ForeignKey("ipo.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"))
    basis: Mapped[str] = mapped_column(String(20))                    # upper_band|issue_price|listing_close
    metric: Mapped[str] = mapped_column(String(20))                   # pe|pb|ev_ebitda|ps|mcap_cr
    value: Mapped[float | None] = mapped_column(Float)
    peer_median: Mapped[float | None] = mapped_column(Float)
    premium_pct: Mapped[float | None] = mapped_column(Float)
    formula_version: Mapped[str] = mapped_column(String(20))
    inputs: Mapped[dict] = mapped_column(JSONType, default=dict)
    data_class: Mapped[str] = mapped_column(String(24), default="derived")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MarketSeries(Base):
    __tablename__ = "market_series"
    series_id: Mapped[str] = mapped_column(String(60), primary_key=True)   # nifty50_close, india_vix, repo_rate ...
    obs_date: Mapped[date] = mapped_column(Date, primary_key=True)
    available_at: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[float] = mapped_column(Float)
    source_id: Mapped[str] = mapped_column(ForeignKey("source.source_id"))


class PriceDaily(Base):
    __tablename__ = "price_daily"
    symbol: Mapped[str] = mapped_column(String(40), primary_key=True)      # resolved via symbol history at load time
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    adj_factor: Mapped[float] = mapped_column(Float, default=1.0)
    source_id: Mapped[str] = mapped_column(ForeignKey("source.source_id"))


# --------------------------------------------------------------------------------------- documents
class Document(Base):
    __tablename__ = "document"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int | None] = mapped_column(ForeignKey("ipo.id"), index=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("company.id"))
    doc_type: Mapped[str] = mapped_column(String(30))       # DRHP|RHP|prospectus|addendum|anchor|basis_of_allotment|annual_report|presentation|other
    title: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    published_on: Mapped[date | None] = mapped_column(Date)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    n_pages: Mapped[int | None] = mapped_column(Integer)
    storage_key: Mapped[str | None] = mapped_column(Text)   # path under settings().documents_dir
    status: Mapped[str] = mapped_column(String(20), default="ingested")   # ingested|segmented|failed
    source_id: Mapped[str | None] = mapped_column(ForeignKey("source.source_id"))


class DocumentPage(Base):
    __tablename__ = "document_page"
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), primary_key=True)
    page_no: Mapped[int] = mapped_column(Integer, primary_key=True)        # 1-based, as printed by the PDF viewer
    text: Mapped[str] = mapped_column(Text)
    ocr: Mapped[bool] = mapped_column(Boolean, default=False)


class DocumentSection(Base):
    __tablename__ = "document_section"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    key: Mapped[str] = mapped_column(String(60))           # canonical key, see documents/sections.py
    title: Mapped[str] = mapped_column(Text)
    page_start: Mapped[int] = mapped_column(Integer)
    page_end: Mapped[int] = mapped_column(Integer)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)


class ExtractedFact(Base):
    __tablename__ = "extracted_fact"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int | None] = mapped_column(ForeignKey("ipo.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("agent_task.id"))
    field: Mapped[str] = mapped_column(String(80))
    value: Mapped[dict | list | str | float | None] = mapped_column(JSONType)
    unit: Mapped[str | None] = mapped_column(String(40))
    document_id: Mapped[int | None] = mapped_column(ForeignKey("document.id"))
    page: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str | None] = mapped_column(Text)
    data_class: Mapped[str] = mapped_column(String(24))
    confidence: Mapped[float | None] = mapped_column(Float)
    extracted_by: Mapped[str] = mapped_column(String(60))     # model id or 'parser:<name>'
    verification: Mapped[str] = mapped_column(String(20), default="unverified")  # unverified|quote_matched|recomputed|human_verified|failed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    superseded_by: Mapped[int | None] = mapped_column(BigInteger)


class NewsItem(Base):
    __tablename__ = "news_item"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int | None] = mapped_column(ForeignKey("ipo.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"))
    url: Mapped[str] = mapped_column(Text)
    publisher: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[str | None] = mapped_column(String(40))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    title: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    claim_type: Mapped[str | None] = mapped_column(String(20))   # verified_fact|reported_claim|opinion|speculation
    sentiment: Mapped[float | None] = mapped_column(Float)


# --------------------------------------------------------------------------------------- runs & agents
class ResearchRun(Base):
    __tablename__ = "research_run"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int | None] = mapped_column(ForeignKey("ipo.id"), index=True)
    query: Mapped[str] = mapped_column(Text)                   # what the user typed
    mode: Mapped[str] = mapped_column(String(16), default="full")   # full|code_only
    status: Mapped[str] = mapped_column(String(16), default="created")  # created|planning|running|succeeded|failed|cancelled|partial
    plan: Mapped[dict | None] = mapped_column(JSONType)
    budget_usd: Mapped[float] = mapped_column(Float, default=10.0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentTask(Base):
    __tablename__ = "agent_task"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"), index=True)
    key: Mapped[str] = mapped_column(String(40))              # stable within run, e.g. 'fin.ratios'
    role: Mapped[str] = mapped_column(String(40))             # see contracts.AgentRole
    task_type: Mapped[str] = mapped_column(String(60))        # catalogue entry
    title: Mapped[str] = mapped_column(Text)
    objective: Mapped[str | None] = mapped_column(Text)
    depends_on: Mapped[list] = mapped_column(JSONType, default=list)   # list of task keys
    executor: Mapped[str] = mapped_column(String(20))         # 'code' | 'llm'
    model: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|running|succeeded|failed|skipped|stalled|blocked|cancelled
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    envelope: Mapped[dict | None] = mapped_column(JSONType)   # contracts.AgentEnvelope
    error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("run_id", "key"),)


class AgentEvent(Base):
    __tablename__ = "agent_event"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("agent_task.id"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    type: Mapped[str] = mapped_column(String(40))             # contracts.EventType
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    __table_args__ = (Index("ix_agent_event_run_id_id", "run_id", "id"),)


class LLMCall(Base):
    __tablename__ = "llm_call"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("agent_task.id"))
    model: Mapped[str] = mapped_column(String(60))
    effort: Mapped[str | None] = mapped_column(String(10))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    web_search_requests: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    stop_reason: Mapped[str | None] = mapped_column(String(30))
    request_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------------------- models & outputs
class ModelVersion(Base):
    __tablename__ = "model_version"
    model_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    task: Mapped[str] = mapped_column(String(40))             # listing_gain
    stage: Mapped[str] = mapped_column(String(8))             # A|B|L
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    train_start: Mapped[date | None] = mapped_column(Date)
    train_end: Mapped[date | None] = mapped_column(Date)
    feature_names: Mapped[list] = mapped_column(JSONType, default=list)
    metrics: Mapped[dict] = mapped_column(JSONType, default=dict)       # walk-forward results + gates
    artifact_path: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(12), default="champion")  # champion|challenger|retired|failed_gate
    card_markdown: Mapped[str | None] = mapped_column(Text)


class Prediction(Base):
    __tablename__ = "prediction"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int] = mapped_column(ForeignKey("ipo.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"))
    model_id: Mapped[str] = mapped_column(String(80))
    stage: Mapped[str] = mapped_column(String(8))
    cutoff: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSONType)           # contracts.PredictionOut
    evidence_status: Mapped[str] = mapped_column(String(14))  # sufficient|insufficient
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Assessment(Base):
    __tablename__ = "assessment"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ipo_id: Mapped[int] = mapped_column(ForeignKey("ipo.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"))
    axis: Mapped[str] = mapped_column(String(30))   # business_quality|valuation|governance_forensics|listing_outlook|post_listing_outlook|summary
    score: Mapped[float | None] = mapped_column(Float)
    label: Mapped[str] = mapped_column(String(40))
    rule_version: Mapped[str] = mapped_column(String(20))
    rationale: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[list] = mapped_column(JSONType, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Report(Base):
    __tablename__ = "report"
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"), index=True)
    ipo_id: Mapped[int | None] = mapped_column(ForeignKey("ipo.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(Text)
    sections: Mapped[list] = mapped_column(JSONType, default=list)    # [{key, title, markdown, status}]
    markdown: Mapped[str | None] = mapped_column(Text)
    html: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
