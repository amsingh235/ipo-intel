"""Canonical vendor CSV importer. The format is specified in docs/DATA_SPEC.md.

Flow: parse every row of every file -> reject bad rows with reasons -> drop duplicates -> check that each child
row points at a valid IPO -> only then write. Nothing invalid is ever inserted. A rejected IPO row also rejects
its child rows. Each IPO that has at least one valid row in a file has its rows of that type replaced.

Data class is third_party on the vendor Source (grade B). GMP is always 'unverified' on its own Source
(grade D), whoever supplied it, because GMP is an unofficial quote (BUILD_PLAN rule 3).
"""
from __future__ import annotations

import csv
import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import (AnchorAllocation, FinancialLine, GMPObservation, IPO, ListingOutcome,
                         SubscriptionSnapshot)
from .common import (FINANCIAL_UNITS, GMP_TIMINGS, INVESTOR_TYPES, IPO_STATUSES, ISSUE_TYPES, BOARDS, STATEMENTS,
                     SUBSCRIPTION_CATEGORIES, clear_rows, date_chain_errors, ensure_source, today_utc, upsert_ipo,
                     vendor_slug)
from .manual import derive_status

log = logging.getLogger(__name__)

FILES = ("ipos.csv", "subscription.csv", "listing.csv", "gmp.csv", "financials.csv", "anchors.csv")
FINANCIAL_LINE_ITEMS = ("revenue", "total_income", "ebitda", "pat", "total_assets", "net_worth", "total_borrowing",
                        "reserves_surplus", "cash_from_operations", "receivables", "inventory",
                        "cash_and_equivalents")
LISTING_EXCHANGES = ("NSE", "BSE")

COLUMNS: dict[str, tuple[str, ...]] = {
    "ipos.csv": (
        "vendor_ipo_id", "company_name", "board", "nse_symbol", "isin", "sector", "industry", "exchanges",
        "issue_type", "status", "drhp_filed_on", "rhp_filed_on", "price_band_announced_on", "anchor_on",
        "open_date", "close_date", "allotment_date", "listing_date", "price_band_low_inr", "price_band_high_inr",
        "issue_price_inr", "lot_size", "face_value_inr", "issue_size_cr", "fresh_issue_cr", "ofs_cr",
        "lead_managers", "registrar", "prospectus_url"),
    "subscription.csv": ("vendor_ipo_id", "as_of", "issue_day", "category", "times_subscribed", "applications",
                         "is_final"),
    "listing.csv": ("vendor_ipo_id", "exchange", "listing_price_inr", "open_inr", "high_inr", "low_inr", "close_inr",
                    "volume"),
    "gmp.csv": ("vendor_ipo_id", "tracker", "observed_on", "timing", "gmp_low_inr", "gmp_high_inr", "gmp_mid_inr",
                "issue_price_ref_inr", "notes"),
    "financials.csv": ("vendor_ipo_id", "period_label", "period_end", "period_months", "period_index", "consolidated",
                       "statement", "line_item", "value", "unit", "page", "quote"),
    "anchors.csv": ("vendor_ipo_id", "investor", "investor_type", "shares", "amount_cr", "available_at"),
}


class RejectReason(BaseModel):
    file: str
    line: int = Field(description="1-based line number in the file; the header is line 1")
    key: str | None = None
    reason: str


class ImportReport(BaseModel):
    vendor: str
    source_id: str
    rows_ok: int = 0
    rows_rejected: int = 0
    reasons: list[RejectReason] = Field(default_factory=list)
    files_read: list[str] = Field(default_factory=list)
    files_missing: list[str] = Field(default_factory=list)
    inserted: dict[str, int] = Field(default_factory=dict)


class _Row:
    """Typed, strict access to one CSV row. Each problem is appended to `errs`; the caller rejects the row."""

    def __init__(self, raw: dict[str, str], errs: list[str]):
        self.raw = raw
        self.errs = errs

    def _get(self, col: str) -> str | None:
        v = (self.raw.get(col) or "").strip()
        return v or None

    def text(self, col: str, *, required: bool = False, max_len: int = 200) -> str | None:
        v = self._get(col)
        if v is None:
            if required:
                self.errs.append(f"{col} is required")
            return None
        if len(v) > max_len:
            self.errs.append(f"{col} is longer than {max_len} characters")
            return None
        return v

    def number(self, col: str, *, required: bool = False, minimum: float | None = None, positive: bool = False,
               integer: bool = False, maximum: float | None = None) -> float | int | None:
        v = self._get(col)
        if v is None:
            if required:
                self.errs.append(f"{col} is required")
            return None
        try:
            x = float(v)
        except ValueError:
            self.errs.append(f"{col} = {v!r} is not a number")
            return None
        if not math.isfinite(x):
            self.errs.append(f"{col} must be finite")
            return None
        if integer:
            if x != int(x):
                self.errs.append(f"{col} must be a whole number")
                return None
            x = int(x)
        if positive and x <= 0:
            self.errs.append(f"{col} must be greater than 0")
            return None
        if minimum is not None and x < minimum:
            self.errs.append(f"{col} must be >= {minimum}")
            return None
        if maximum is not None and x > maximum:
            self.errs.append(f"{col} must be <= {maximum}")
            return None
        return x

    def date(self, col: str, *, required: bool = False) -> date | None:
        v = self._get(col)
        if v is None:
            if required:
                self.errs.append(f"{col} is required")
            return None
        try:
            return date.fromisoformat(v)
        except ValueError:
            self.errs.append(f"{col} = {v!r} must be YYYY-MM-DD")
            return None

    def timestamp(self, col: str) -> datetime | None:
        v = self._get(col)
        if v is None:
            return None
        try:
            ts = datetime.fromisoformat(v)
        except ValueError:
            self.errs.append(f"{col} = {v!r} must be an ISO 8601 timestamp with a UTC offset")
            return None
        if ts.tzinfo is None:
            self.errs.append(f"{col} must include a timezone offset (e.g. +05:30)")
            return None
        return ts.astimezone(timezone.utc)

    def choice(self, col: str, choices: tuple[str, ...], *, required: bool = False, default: str | None = None,
               case_insensitive: bool = True) -> str | None:
        v = self._get(col)
        if v is None:
            if required:
                self.errs.append(f"{col} is required")
            return default
        canon = {c.lower(): c for c in choices} if case_insensitive else {c: c for c in choices}
        key = v.lower() if case_insensitive else v
        if key not in canon:
            self.errs.append(f"{col} = {v!r} must be one of {', '.join(choices)}")
            return None
        return canon[key]

    def boolean(self, col: str, *, required: bool = False) -> bool | None:
        v = self._get(col)
        if v is None:
            if required:
                self.errs.append(f"{col} is required (true/false)")
            return None
        lowered = v.lower()
        if lowered in ("true", "yes", "y", "1", "t"):
            return True
        if lowered in ("false", "no", "n", "0", "f"):
            return False
        self.errs.append(f"{col} = {v!r} must be true or false")
        return None


@dataclass
class _Item:
    file: str
    line: int
    key: str
    data: dict[str, Any]


# ----------------------------------------------------------------------------- per-file parsers
def _parse_ipo(r: _Row) -> dict[str, Any]:
    d: dict[str, Any] = {
        "company_name": r.text("company_name", required=True),
        "board": r.choice("board", BOARDS, required=True),
        "nse_symbol": r.text("nse_symbol", max_len=40),
        "isin": r.text("isin", max_len=12),
        "sector": r.text("sector", max_len=120),
        "industry": r.text("industry", max_len=120),
        "exchanges": r.text("exchanges", max_len=40),
        "issue_type": r.choice("issue_type", ISSUE_TYPES),
        "status": r.choice("status", IPO_STATUSES),
        "registrar": r.text("registrar", max_len=200),
        "prospectus_url": r.text("prospectus_url", max_len=2000),
        "lot_size": r.number("lot_size", minimum=1, integer=True),
        "face_value": r.number("face_value_inr", minimum=0),
        "issue_size_cr": r.number("issue_size_cr", minimum=0),
        "fresh_issue_cr": r.number("fresh_issue_cr", minimum=0),
        "ofs_cr": r.number("ofs_cr", minimum=0),
        "price_band_low": r.number("price_band_low_inr", positive=True),
        "price_band_high": r.number("price_band_high_inr", positive=True),
        "issue_price": r.number("issue_price_inr", positive=True),
        "lead_managers": [x.strip() for x in (r.text("lead_managers", max_len=2000) or "").split(";") if x.strip()],
    }
    dates = {c: r.date(c) for c in ("drhp_filed_on", "rhp_filed_on", "price_band_announced_on", "anchor_on",
                                    "open_date", "close_date", "allotment_date", "listing_date")}
    d.update(dates)
    errs: list[str] = []
    errs += date_chain_errors([(c, dates[c]) for c in ("drhp_filed_on", "rhp_filed_on", "price_band_announced_on",
                                                       "anchor_on", "open_date", "close_date", "allotment_date",
                                                       "listing_date")])
    lo, hi, px = d["price_band_low"], d["price_band_high"], d["issue_price"]
    if lo is not None and hi is not None and lo > hi:
        errs.append("price_band_low_inr is above price_band_high_inr")
    if px is not None and lo is not None and hi is not None and not (lo <= px <= hi):
        errs.append("issue_price_inr is outside the price band")
    fresh, ofs, size = d["fresh_issue_cr"], d["ofs_cr"], d["issue_size_cr"]
    if None not in (fresh, ofs, size) and abs((fresh + ofs) - size) > 0.01 * max(size, 1e-9):
        errs.append("fresh_issue_cr + ofs_cr differs from issue_size_cr by more than 1%")
    if d["status"] == "listed" and d["listing_date"] is None:
        errs.append("status 'listed' needs listing_date")
    r.errs.extend(errs)
    return d


def _parse_subscription(r: _Row) -> dict[str, Any]:
    is_final = r.boolean("is_final", required=True)
    issue_day = r.number("issue_day", minimum=1, maximum=10, integer=True)
    if is_final is True and issue_day is not None:
        r.errs.append("a final reading (is_final true) must leave issue_day blank")
    if is_final is False and issue_day is None:
        r.errs.append("a daywise reading (is_final false) needs issue_day")
    return {
        "as_of": r.timestamp("as_of"),
        "issue_day": issue_day,
        "category": r.choice("category", SUBSCRIPTION_CATEGORIES, required=True),
        "times_subscribed": r.number("times_subscribed", required=True, minimum=0),
        "applications": r.number("applications", minimum=0, integer=True),
        "is_final": bool(is_final),
    }


def _parse_listing(r: _Row) -> dict[str, Any]:
    d = {
        "exchange": r.choice("exchange", LISTING_EXCHANGES, required=True),
        "listing_price": r.number("listing_price_inr", minimum=0),
        "open": r.number("open_inr", minimum=0),
        "high": r.number("high_inr", minimum=0),
        "low": r.number("low_inr", minimum=0),
        "close": r.number("close_inr", minimum=0),
        "volume": r.number("volume", minimum=0, integer=True),
    }
    if all(d[k] is None for k in ("listing_price", "open", "close")):
        r.errs.append("at least one of listing_price_inr, open_inr, close_inr is required")
    if d["high"] is not None and d["low"] is not None and d["high"] < d["low"]:
        r.errs.append("high_inr is below low_inr")
    if d["low"] is not None and d["high"] is not None:
        for k in ("listing_price", "open", "close"):
            v = d[k]
            if v is not None and not (d["low"] <= v <= d["high"]):
                r.errs.append(f"{k} is outside [low_inr, high_inr]")
    return d


def _parse_gmp(r: _Row) -> dict[str, Any]:
    low = r.number("gmp_low_inr")          # GMP may be negative (a grey-market discount)
    high = r.number("gmp_high_inr")
    mid = r.number("gmp_mid_inr")
    notes = r.text("notes", max_len=2000)
    if low is None and high is None and mid is None:
        r.errs.append("at least one of gmp_low_inr, gmp_high_inr, gmp_mid_inr is required")
    if mid is None and low is not None and high is not None:
        mid = (low + high) / 2
        notes = "; ".join(x for x in [notes, "gmp_mid computed as the midpoint of low and high"] if x)
    if mid is None:
        r.errs.append("gmp_mid_inr is required when only one of low/high is given")
    if low is not None and high is not None and low > high:
        r.errs.append("gmp_low_inr is above gmp_high_inr")
    return {
        "tracker": r.text("tracker", required=True, max_len=200),
        "observed_on": r.date("observed_on"),
        "timing": r.choice("timing", GMP_TIMINGS, default="unknown"),
        "gmp_low": low, "gmp_high": high, "gmp_mid": mid,
        "issue_price_ref": r.number("issue_price_ref_inr", positive=True),
        "notes": notes,
    }


def _parse_financial(r: _Row) -> dict[str, Any]:
    return {
        "period_label": r.text("period_label", required=True, max_len=40),
        "period_end": r.date("period_end", required=True),
        "period_months": r.number("period_months", required=True, minimum=1, maximum=12, integer=True),
        "period_index": r.number("period_index", minimum=0, integer=True),
        "consolidated": r.boolean("consolidated"),
        "statement": r.choice("statement", STATEMENTS),
        "line_item": r.choice("line_item", FINANCIAL_LINE_ITEMS, required=True),
        "value": r.number("value", required=True),          # financial values may be negative
        "unit": r.choice("unit", FINANCIAL_UNITS, required=True),
        "page": r.number("page", minimum=1, integer=True),
        "quote": r.text("quote", max_len=2000),
    }


def _parse_anchor(r: _Row) -> dict[str, Any]:
    d = {
        "investor": r.text("investor", required=True, max_len=200),
        "investor_type": r.choice("investor_type", INVESTOR_TYPES),
        "shares": r.number("shares", minimum=0, integer=True),
        "amount_cr": r.number("amount_cr", minimum=0),
        "available_at": r.date("available_at", required=True),
    }
    if d["shares"] is None and d["amount_cr"] is None:
        r.errs.append("at least one of shares or amount_cr is required")
    return d


_DUP_KEYS: dict[str, Callable[[_Item], tuple]] = {
    "subscription.csv": lambda it: (it.key, it.data["category"], it.data["issue_day"], it.data["is_final"]),
    "listing.csv": lambda it: (it.key, it.data["exchange"]),
    "gmp.csv": lambda it: (it.key, it.data["tracker"], it.data["observed_on"]),
    "financials.csv": lambda it: (it.key, it.data["period_label"], it.data["line_item"], it.data["statement"]),
    "anchors.csv": lambda it: (it.key, it.data["investor"]),
}


# ----------------------------------------------------------------------------- file reading
def _read(path: Path, columns: tuple[str, ...]) -> list[tuple[int, dict[str, str]]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = [(h or "").strip() for h in (reader.fieldnames or [])]
        missing = [c for c in columns if c not in header]
        if missing:
            raise ValueError(f"{path.name}: missing required columns {missing}")
        out = []
        for i, raw in enumerate(reader, start=2):
            out.append((i, {(k or "").strip(): (v or "") for k, v in raw.items() if k is not None}))
        return out


def _parse_file(name: str, rows: list[tuple[int, dict[str, str]]], parser: Callable[[_Row], dict[str, Any]],
                rep: ImportReport) -> list[_Item]:
    items: list[_Item] = []
    for line, raw in rows:
        errs: list[str] = []
        r = _Row(raw, errs)
        key = r.text("vendor_ipo_id", required=True, max_len=60)
        data = parser(r) if key else {}
        if errs or key is None:
            _reject(rep, name, line, key, errs)
            continue
        items.append(_Item(name, line, key, data))
    return items


def _reject(rep: ImportReport, file: str, line: int, key: str | None, errs: list[str]) -> None:
    rep.rows_rejected += 1
    rep.reasons.append(RejectReason(file=file, line=line, key=key, reason="; ".join(errs) or "invalid row"))


def _dedupe(name: str, items: list[_Item], rep: ImportReport) -> list[_Item]:
    keyf = _DUP_KEYS.get(name, lambda it: it.key)
    seen: dict[tuple, int] = {}
    kept: list[_Item] = []
    for it in items:
        k = keyf(it)
        if k in seen:
            _reject(rep, name, it.line, it.key, [f"duplicate of line {seen[k]}"])
            continue
        seen[k] = it.line
        kept.append(it)
    return kept


# ----------------------------------------------------------------------------- import
def import_vendor_csv(session: Session, path: Path | str, *, vendor: str, license_note: str) -> ImportReport:
    """Validate and load a vendor's canonical CSV folder (see docs/DATA_SPEC.md).

    `path` is a directory holding ipos.csv (required) and optionally subscription.csv, listing.csv, gmp.csv,
    financials.csv and anchors.csv. Returns an ImportReport. The caller commits the session.
    """
    vendor = vendor.strip()
    license_note = license_note.strip()
    if not vendor or not license_note:
        raise ValueError("vendor and license_note are required")
    base = Path(path)
    if not (base / "ipos.csv").is_file():
        raise FileNotFoundError(f"{base / 'ipos.csv'} not found")
    slug = vendor_slug(vendor)
    src_id, gmp_src_id = f"vendor_{slug}", f"vendor_{slug}_gmp"
    prefix = f"vendor:{slug}:"
    rep = ImportReport(vendor=vendor, source_id=src_id)
    today = today_utc()

    # ---- 1. parse all files
    parsers: dict[str, Callable[[_Row], dict[str, Any]]] = {
        "ipos.csv": _parse_ipo, "subscription.csv": _parse_subscription, "listing.csv": _parse_listing,
        "gmp.csv": _parse_gmp, "financials.csv": _parse_financial, "anchors.csv": _parse_anchor,
    }
    parsed: dict[str, list[_Item]] = {}
    for name in FILES:
        p = base / name
        if not p.is_file():
            rep.files_missing.append(name)
            parsed[name] = []
            continue
        rows = _read(p, COLUMNS[name])
        rep.files_read.append(name)
        parsed[name] = _dedupe(name, _parse_file(name, rows, parsers[name], rep), rep)

    # ---- 2. IPO rows: status derivation, then decide which IPOs are valid
    valid_ipos: dict[str, _Item] = {}
    for it in parsed["ipos.csv"]:
        d = it.data
        if d["status"] is None:
            try:
                d["status"] = derive_status(today=today, drhp_filed_on=d["drhp_filed_on"],
                                            rhp_filed_on=d["rhp_filed_on"], open_date=d["open_date"],
                                            close_date=d["close_date"], listing_date=d["listing_date"])
            except ValueError as exc:
                _reject(rep, "ipos.csv", it.line, it.key, [str(exc)])
                continue
        valid_ipos[it.key] = it
    rejected_ipo_lines = {r.key: r.line for r in rep.reasons if r.file == "ipos.csv" and r.key}

    # ---- 3. child rows: must reference a valid IPO in this import, or an existing IPO in the database
    child_names = [n for n in FILES if n != "ipos.csv"]
    unknown_keys: set[str] = set()
    for name in child_names:
        for it in parsed[name]:
            if it.key not in valid_ipos and it.key not in rejected_ipo_lines:
                unknown_keys.add(it.key)
    existing: dict[str, IPO] = {}
    if unknown_keys:
        for ipo in session.scalars(select(IPO).where(IPO.external_key.in_([prefix + k for k in unknown_keys]))):
            existing[ipo.external_key[len(prefix):]] = ipo

    kept_children: dict[str, list[_Item]] = {}
    for name in child_names:
        kept_children[name] = []
        for it in parsed[name]:
            if it.key in valid_ipos or (it.key not in rejected_ipo_lines and it.key in existing):
                kept_children[name].append(it)
            elif it.key in rejected_ipo_lines:
                _reject(rep, name, it.line, it.key, [f"parent IPO row was rejected (ipos.csv line "
                                                      f"{rejected_ipo_lines[it.key]})"])
            else:
                _reject(rep, name, it.line, it.key, ["vendor_ipo_id not found in ipos.csv or the database"])

    # ---- 4. write: only validated rows reach this point
    ensure_source(session, source_id=src_id, name=f"{vendor}: licensed data export", publisher=vendor, url=None,
                  data_class="third_party", reliability="B", license=license_note,
                  notes=f"Imported from the canonical vendor CSV format (docs/DATA_SPEC.md). Files read: "
                        f"{', '.join(rep.files_read)}. GMP rows use the separate Source {gmp_src_id}.",
                  upstream=[vendor])
    ensure_source(session, source_id=gmp_src_id, name=f"{vendor}: grey market premium quotes (unofficial)",
                  publisher=vendor, url=None, data_class="unverified", reliability="D", license=license_note,
                  notes="Unofficial grey-market quotes. Always unverified, grade D, whoever supplied them.",
                  upstream=[vendor])

    ipo_rows: dict[str, IPO] = {}
    for key, it in valid_ipos.items():
        d = it.data
        ipo_rows[key] = upsert_ipo(
            session, prefix + key,
            company=dict(legal_name=d["company_name"], short_name=d["company_name"], nse_symbol=d["nse_symbol"],
                         isin=d["isin"], sector=d["sector"], industry=d["industry"]),
            ipo=dict(board=d["board"], status=d["status"], issue_type=d["issue_type"], exchanges=d["exchanges"],
                     drhp_filed_on=d["drhp_filed_on"], rhp_filed_on=d["rhp_filed_on"],
                     price_band_announced_on=d["price_band_announced_on"], anchor_on=d["anchor_on"],
                     open_date=d["open_date"], close_date=d["close_date"], allotment_date=d["allotment_date"],
                     listing_date=d["listing_date"], price_band_low=d["price_band_low"],
                     price_band_high=d["price_band_high"], issue_price=d["issue_price"], lot_size=d["lot_size"],
                     face_value=d["face_value"], issue_size_cr=d["issue_size_cr"],
                     fresh_issue_cr=d["fresh_issue_cr"], ofs_cr=d["ofs_cr"], lead_managers=d["lead_managers"],
                     registrar=d["registrar"], sector=d["sector"], industry=d["industry"],
                     prospectus_url=d["prospectus_url"], source_id=src_id, data_class="third_party",
                     quality_flags={}),
        )
    rep.inserted["ipo"] = len(ipo_rows)

    def ipo_for(key: str) -> IPO:
        return ipo_rows[key] if key in ipo_rows else existing[key]

    def replace(name: str, model: Any, source: str, make: Callable[[IPO, dict[str, Any]], Any]) -> None:
        items = kept_children[name]
        by_ipo: dict[str, list[_Item]] = {}
        for it in items:
            by_ipo.setdefault(it.key, []).append(it)
        n = 0
        for key, group in by_ipo.items():
            ipo = ipo_for(key)
            clear_rows(session, model, ipo.id, source)
            for it in group:
                session.add(make(ipo, it.data))
                n += 1
        rep.inserted[name.replace(".csv", "")] = rep.inserted.get(name.replace(".csv", ""), 0) + n

    replace("subscription.csv", SubscriptionSnapshot, src_id, lambda ipo, d: SubscriptionSnapshot(
        ipo_id=ipo.id, as_of=d["as_of"], issue_day=d["issue_day"], category=d["category"],
        times_subscribed=d["times_subscribed"], applications=d["applications"], is_final=d["is_final"],
        source_id=src_id, data_class="third_party"))
    replace("listing.csv", ListingOutcome, src_id, lambda ipo, d: ListingOutcome(
        ipo_id=ipo.id, exchange=d["exchange"], listing_price=d["listing_price"], open=d["open"], high=d["high"],
        low=d["low"], close=d["close"], volume=d["volume"], source_id=src_id, data_class="third_party"))
    replace("gmp.csv", GMPObservation, gmp_src_id, lambda ipo, d: GMPObservation(
        ipo_id=ipo.id, company_name=ipo.company.legal_name, nse_symbol=ipo.company.nse_symbol,
        observed_on=d["observed_on"], timing=d["timing"], gmp_low=d["gmp_low"], gmp_high=d["gmp_high"],
        gmp_mid=d["gmp_mid"], issue_price_ref=d["issue_price_ref"], tracker=d["tracker"], notes=d["notes"],
        source_id=gmp_src_id, data_class="unverified"))
    replace("financials.csv", FinancialLine, src_id, lambda ipo, d: FinancialLine(
        ipo_id=ipo.id, company_id=ipo.company_id, period_label=d["period_label"], period_end=d["period_end"],
        period_months=d["period_months"], period_index=d["period_index"], consolidated=d["consolidated"],
        statement=d["statement"], line_item=d["line_item"], value=d["value"], unit=d["unit"], page=d["page"],
        quote=d["quote"], data_class="third_party", extraction_method="vendor_csv", verification="unverified",
        source_id=src_id))
    replace("anchors.csv", AnchorAllocation, src_id, lambda ipo, d: AnchorAllocation(
        ipo_id=ipo.id, investor=d["investor"], investor_type=d["investor_type"], shares=d["shares"],
        amount_cr=d["amount_cr"], available_at=d["available_at"], source_id=src_id))

    session.flush()
    rep.rows_ok = len(valid_ipos) + sum(len(v) for v in kept_children.values())
    log.info("vendor import %s: ok=%d rejected=%d", vendor, rep.rows_ok, rep.rows_rejected)
    return rep
