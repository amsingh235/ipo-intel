"""Pydantic types shared by the analytics engines. Pure data: no DB session needed."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from ipo_intel.contracts import DataClassT, Evidence


@runtime_checkable
class FinancialLineLike(Protocol):
    """Anything shaped like db.models.FinancialLine (ORM row or FinLine). Extra attributes are optional."""
    line_item: str
    value: float | None
    unit: str


class FinLine(BaseModel):
    """Plain, ORM-free financial line (also used for parquet data and tests)."""
    line_item: str
    value: float | None = None
    unit: str = "unknown"
    period_label: str | None = None
    period_end: date | None = None
    period_months: int | None = None
    period_index: int | None = None         # 0 = latest
    consolidated: bool | None = None
    statement: str | None = None
    page: int | None = None
    quote: str | None = None
    document_id: int | None = None
    source_id: str | None = None


class RatioValue(BaseModel):
    value: float | None
    formula: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    period: str | None = None
    missing: list[str] = Field(default_factory=list)
    unit: str | None = None                  # 'fraction' | 'x' | 'days' | 'inr_cr' | 'pct_points'
    note: str | None = None
    data_class: DataClassT = "derived"


class ValuationResult(BaseModel):
    ipo_id: int | None = None
    price_low: float | None = None
    price_high: float | None = None
    shares_post_issue: float | None = None
    financial_period: str | None = None
    metrics: dict[str, RatioValue] = Field(default_factory=dict)   # market_cap_low_cr, pe_high, ev_ebitda_high ...
    reasons: list[str] = Field(default_factory=list)               # why something is None
    version: str = "val:v1"

    def value(self, key: str) -> float | None:
        m = self.metrics.get(key)
        return m.value if m else None


class PeerRow(BaseModel):
    name: str
    symbol: str | None = None
    pe: float | None = None
    pb: float | None = None
    ev_ebitda: float | None = None
    ev_sales: float | None = None
    origin: str = "rhp_basis_for_issue_price"   # rhp_basis_for_issue_price | analyst | model


class PeerMetricComparison(BaseModel):
    metric: str
    target: float | None
    peer_median: float | None
    n_peers: int
    premium_pct: float | None
    reason: str | None = None


class PeerComparison(BaseModel):
    comparisons: dict[str, PeerMetricComparison] = Field(default_factory=dict)
    n_peers: int = 0
    issuer_selected: bool = False
    warnings: list[str] = Field(default_factory=list)
    data_class: DataClassT = "derived"


class PreIPOPlacement(BaseModel):
    on: date
    price: float
    shares: float | None = None
    investor: str | None = None


class IssueContext(BaseModel):
    """Plain inputs for the red-flag and assessment engines. None = unknown (never 0)."""
    ipo_id: int | None = None
    company_name: str | None = None
    sector: str | None = None
    board: str | None = None
    open_date: date | None = None
    price_band_low: float | None = None
    price_band_high: float | None = None
    issue_price: float | None = None
    lot_size: int | None = None
    issue_size_cr: float | None = None
    fresh_issue_cr: float | None = None
    ofs_cr: float | None = None
    ofs_fraction: float | None = None
    pre_issue_shares: float | None = None
    post_issue_shares: float | None = None
    promoter_holding_pre: float | None = None     # fraction (0.62) or percent (62); values > 1 are read as percent
    promoter_holding_post: float | None = None
    lines: list[FinLine] = Field(default_factory=list)
    # demand
    retail_times: float | None = None
    qib_times: float | None = None
    nii_times: float | None = None
    total_times: float | None = None
    retail_applications: int | None = None
    subscription_final: bool | None = None
    # document-derived extras (None = not extracted)
    use_of_proceeds_cr: dict[str, float] | None = None     # e.g. {'debt_repayment': 120.0, 'capex': 80.0}
    pre_ipo_placements: list[PreIPOPlacement] | None = None
    auditor_changed: bool | None = None
    auditor_qualification: bool | None = None
    litigation_count: int | None = None
    litigation_amount_cr: float | None = None
    top_customer_share: float | None = None
    top5_customer_share: float | None = None
    peers: list[PeerRow] = Field(default_factory=list)
    source_id: str | None = None
    field_evidence: dict[str, list[Evidence]] = Field(default_factory=dict)


class RedFlag(BaseModel):
    rule_id: str
    severity: Literal["info", "watch", "concern", "severe"]
    title: str
    detail: str
    evidence: list[Evidence] = Field(default_factory=list)
    data_class: Literal["derived"] = "derived"
    rule_version: str = "rf:v1"
    value: float | None = None
    threshold: str | None = None


class NotEvaluated(BaseModel):
    rule_id: str
    title: str
    missing: list[str]


class RedFlagReport(BaseModel):
    rule_version: str = "rf:v1"
    flags: list[RedFlag] = Field(default_factory=list)
    not_evaluated: list[NotEvaluated] = Field(default_factory=list)
    passed: list[str] = Field(default_factory=list)       # evaluated, not triggered
