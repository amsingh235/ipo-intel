"""Manual entries (BUILD_PLAN §4.5): upcoming IPOs, subscription readings and GMP quotes typed in by an operator.

Everything written here is data_class 'unverified' with Source 'manual_entry' (reliability D).
IPO status is never typed in; it is derived from the dates relative to today (see derive_status).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import IPO, Company, GMPObservation, SubscriptionSnapshot, utcnow
from .common import date_chain_errors, ensure_source, today_utc

MANUAL_SOURCE_ID = "manual_entry"


def derive_status(*, today: date, drhp_filed_on: date | None = None, rhp_filed_on: date | None = None,
                  open_date: date | None = None, close_date: date | None = None,
                  listing_date: date | None = None) -> str:
    """Status from dates relative to `today`, checked in this order:
    listed (listing on or before today) > closed (close before today, not yet listed) > open (today inside
    the bidding window) > upcoming (bidding opens after today) > rhp_filed > drhp_filed.
    Raises ValueError when no dated milestone on or before today exists: the status would be a guess."""
    if listing_date and listing_date <= today:
        return "listed"
    if close_date and close_date < today:
        return "closed"
    if open_date and open_date > today:
        return "upcoming"
    if open_date and open_date <= today:
        return "open"
    if rhp_filed_on and rhp_filed_on <= today:
        return "rhp_filed"
    if drhp_filed_on and drhp_filed_on <= today:
        return "drhp_filed"
    raise ValueError("cannot derive status: no dated milestone on or before today")


def ensure_manual_source(session: Session) -> None:
    ensure_source(
        session, source_id=MANUAL_SOURCE_ID, name="Manual entry (operator)", publisher="Operator manual entry",
        url=None, data_class="unverified", reliability="D",
        license="not applicable: entered by the operator",
        notes="Values typed in by an operator. Unverified until matched to an official or licensed source.",
    )


class ManualIPO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_name: str = Field(min_length=1)
    board: Literal["mainboard", "sme"] = "mainboard"
    external_key: str | None = None
    nse_symbol: str | None = None
    sector: str | None = None
    industry: str | None = None
    issue_type: Literal["book_built", "fixed_price"] | None = None
    exchanges: str | None = None
    drhp_filed_on: date | None = None
    rhp_filed_on: date | None = None
    price_band_announced_on: date | None = None
    anchor_on: date | None = None
    open_date: date | None = None
    close_date: date | None = None
    allotment_date: date | None = None
    listing_date: date | None = None
    price_band_low: float | None = Field(default=None, ge=0)
    price_band_high: float | None = Field(default=None, ge=0)
    issue_price: float | None = Field(default=None, ge=0)
    lot_size: int | None = Field(default=None, ge=1)
    face_value: float | None = Field(default=None, ge=0)
    issue_size_cr: float | None = Field(default=None, ge=0)
    fresh_issue_cr: float | None = Field(default=None, ge=0)
    ofs_cr: float | None = Field(default=None, ge=0)
    lead_managers: list[str] = Field(default_factory=list)
    registrar: str | None = None
    prospectus_url: str | None = None

    @field_validator("company_name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("company_name is required")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> "ManualIPO":
        errs = date_chain_errors([
            ("drhp_filed_on", self.drhp_filed_on), ("rhp_filed_on", self.rhp_filed_on),
            ("price_band_announced_on", self.price_band_announced_on), ("anchor_on", self.anchor_on),
            ("open_date", self.open_date), ("close_date", self.close_date),
            ("allotment_date", self.allotment_date), ("listing_date", self.listing_date)])
        lo, hi, px = self.price_band_low, self.price_band_high, self.issue_price
        if lo is not None and hi is not None and lo > hi:
            errs.append("price_band_low is above price_band_high")
        if px is not None and lo is not None and hi is not None and not (lo <= px <= hi):
            errs.append("issue_price is outside the price band")
        if errs:
            raise ValueError("; ".join(errs))
        return self


class ManualSubscription(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["qib", "nii", "bnii", "snii", "retail", "employee", "shareholder", "total"]
    times_subscribed: float = Field(ge=0)
    applications: int | None = Field(default=None, ge=0)
    issue_day: int | None = Field(default=None, ge=1, le=10)
    is_final: bool = False
    as_of: datetime | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "ManualSubscription":
        if self.as_of is not None and self.as_of.tzinfo is None:
            raise ValueError("as_of must include a timezone offset")
        if self.is_final and self.issue_day is not None:
            raise ValueError("a final reading has no issue_day")
        if not self.is_final and self.issue_day is None:
            raise ValueError("a daywise reading needs issue_day")
        return self


class ManualGMP(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tracker: str
    observed_on: date | None = None
    timing: Literal["pre_open", "bidding", "post_close", "listing_eve", "unknown"] = "unknown"
    gmp_low: float | None = None
    gmp_high: float | None = None
    gmp_mid: float | None = None
    issue_price_ref: float | None = Field(default=None, ge=0)
    notes: str | None = None

    @field_validator("tracker")
    @classmethod
    def _tracker_required(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("tracker is required: name the grey-market tracker the quote came from")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> "ManualGMP":
        # GMP can be negative (a grey-market discount), so no sign check here.
        if self.gmp_low is None and self.gmp_high is None and self.gmp_mid is None:
            raise ValueError("at least one of gmp_low, gmp_high, gmp_mid is required")
        if self.gmp_low is not None and self.gmp_high is not None and self.gmp_low > self.gmp_high:
            raise ValueError("gmp_low is above gmp_high")
        return self


def derive_ofs_fraction(fresh_issue_cr: float | None, ofs_cr: float | None,
                        issue_size_cr: float | None) -> float | None:
    """OFS share of the issue from the amounts entered; None when it cannot be derived (never guessed).
    Fresh + OFS is preferred; OFS / total issue size is used when the fresh amount is absent."""
    if ofs_cr is None:
        return 0.0 if fresh_issue_cr is not None and fresh_issue_cr > 0 and issue_size_cr is not None \
            and abs(fresh_issue_cr - issue_size_cr) <= 0.01 * issue_size_cr else None
    if fresh_issue_cr is not None and fresh_issue_cr + ofs_cr > 0:
        return round(ofs_cr / (fresh_issue_cr + ofs_cr), 6)
    if issue_size_cr:
        return round(min(1.0, ofs_cr / issue_size_cr), 6)
    return None


def create_upcoming(session: Session, payload: dict[str, Any], *, today: date | None = None) -> IPO:
    """Create an IPO from a manual payload. Status is derived from the dates; data_class is 'unverified'."""
    data = ManualIPO.model_validate(payload)
    as_of = today or today_utc()
    status = derive_status(today=as_of, drhp_filed_on=data.drhp_filed_on, rhp_filed_on=data.rhp_filed_on,
                           open_date=data.open_date, close_date=data.close_date, listing_date=data.listing_date)
    if data.external_key and session.scalars(select(IPO.id).where(IPO.external_key == data.external_key)).first():
        raise ValueError(f"external_key {data.external_key!r} already exists")
    ensure_manual_source(session)
    company = Company(legal_name=data.company_name, short_name=data.company_name,
                      nse_symbol=data.nse_symbol, sector=data.sector, industry=data.industry)
    ipo = IPO(
        company=company, external_key=data.external_key, board=data.board, status=status,
        issue_type=data.issue_type, exchanges=data.exchanges,
        drhp_filed_on=data.drhp_filed_on, rhp_filed_on=data.rhp_filed_on,
        price_band_announced_on=data.price_band_announced_on, anchor_on=data.anchor_on,
        open_date=data.open_date, close_date=data.close_date, allotment_date=data.allotment_date,
        listing_date=data.listing_date, price_band_low=data.price_band_low, price_band_high=data.price_band_high,
        issue_price=data.issue_price, lot_size=data.lot_size, face_value=data.face_value,
        issue_size_cr=data.issue_size_cr, fresh_issue_cr=data.fresh_issue_cr, ofs_cr=data.ofs_cr,
        ofs_fraction=derive_ofs_fraction(data.fresh_issue_cr, data.ofs_cr, data.issue_size_cr),
        lead_managers=list(data.lead_managers), registrar=data.registrar, sector=data.sector,
        industry=data.industry, prospectus_url=data.prospectus_url, source_id=MANUAL_SOURCE_ID,
        data_class="unverified",
        quality_flags={"manual_entry": True, "status_derived_as_of": as_of.isoformat()},
        created_at=utcnow(), updated_at=utcnow(),
    )
    session.add(ipo)
    session.flush()
    return ipo


def _get_ipo(session: Session, ipo_id: int) -> IPO:
    ipo = session.get(IPO, ipo_id)
    if ipo is None:
        raise LookupError(f"no IPO with id {ipo_id}")
    return ipo


def add_subscription(session: Session, ipo_id: int, payload: dict[str, Any]) -> SubscriptionSnapshot:
    ipo = _get_ipo(session, ipo_id)
    data = ManualSubscription.model_validate(payload)
    ensure_manual_source(session)
    row = SubscriptionSnapshot(
        ipo_id=ipo.id, as_of=data.as_of, issue_day=data.issue_day, category=data.category,
        times_subscribed=data.times_subscribed, applications=data.applications, is_final=data.is_final,
        source_id=MANUAL_SOURCE_ID, data_class="unverified",
    )
    session.add(row)
    session.flush()
    return row


def add_gmp(session: Session, ipo_id: int, payload: dict[str, Any]) -> GMPObservation:
    """Record an unofficial grey-market quote. The tracker name is required; class is always 'unverified'."""
    ipo = _get_ipo(session, ipo_id)
    data = ManualGMP.model_validate(payload)
    gmp_mid = data.gmp_mid
    notes = data.notes
    if gmp_mid is None and data.gmp_low is not None and data.gmp_high is not None:
        gmp_mid = (data.gmp_low + data.gmp_high) / 2
        notes = "; ".join(x for x in [notes, "gmp_mid computed as the midpoint of low and high"] if x)
    ensure_manual_source(session)
    row = GMPObservation(
        ipo_id=ipo.id, company_name=ipo.company.legal_name, nse_symbol=ipo.company.nse_symbol,
        observed_on=data.observed_on, timing=data.timing, gmp_low=data.gmp_low, gmp_high=data.gmp_high,
        gmp_mid=gmp_mid, issue_price_ref=data.issue_price_ref, tracker=data.tracker,
        source_id=MANUAL_SOURCE_ID, data_class="unverified", notes=notes,
    )
    session.add(row)
    session.flush()
    return row
