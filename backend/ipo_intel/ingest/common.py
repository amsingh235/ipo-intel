"""Helpers shared by the ingest adapters.

Rules applied everywhere in this package:
- A missing value is stored as None. NaN, NaT, blank strings and unparseable text all become None.
  Nothing is filled with 0 or guessed.
- IPOs are upserted on IPO.external_key. Child rows (subscriptions, listing outcomes, GMP, financial
  lines, anchors) are deleted per IPO and source, then reinserted, so a re-run gives the same counts.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from typing import Any, Sequence

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db.models import IPO, Company, Source, utcnow

BOARDS = ("mainboard", "sme")
IPO_STATUSES = ("drhp_filed", "rhp_filed", "upcoming", "open", "closed", "listed", "withdrawn", "lapsed")
ISSUE_TYPES = ("book_built", "fixed_price")
SUBSCRIPTION_CATEGORIES = ("qib", "nii", "bnii", "snii", "retail", "employee", "shareholder", "total")
GMP_TIMINGS = ("pre_open", "bidding", "post_close", "listing_eve", "unknown")
FINANCIAL_UNITS = ("INR crore", "INR lakh", "INR million", "unknown")
STATEMENTS = ("pl", "bs", "cf")
INVESTOR_TYPES = ("mutual_fund", "insurance", "fpi_long_only", "fpi_other", "aif", "other")


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def is_missing(x: Any) -> bool:
    if x is None:
        return True
    if isinstance(x, str):
        return x.strip() == ""
    try:
        return bool(pd.isna(x))
    except (TypeError, ValueError):
        return False


def opt_float(x: Any) -> float | None:
    if is_missing(x):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if (math.isnan(v) or math.isinf(v)) else v


def opt_int(x: Any) -> int | None:
    v = opt_float(x)
    return None if v is None else int(round(v))


def opt_str(x: Any) -> str | None:
    if is_missing(x):
        return None
    s = str(x).strip()
    return s or None


def opt_date(x: Any) -> date | None:
    if is_missing(x):
        return None
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    ts = pd.to_datetime(x, errors="coerce")
    if ts is None or pd.isna(ts):
        return None
    return ts.date()


_SYMBOL_PLACEHOLDERS = {"", "TBD", "TBA", "NA", "N/A", "NAN", "NONE", "-", "--"}


def clean_symbol(x: Any) -> str | None:
    """Exchange ticker, or None for upstream placeholders such as 'TBD', 'NA' or 'nan'."""
    s = opt_str(x)
    if s is None or s.upper() in _SYMBOL_PLACEHOLDERS:
        return None
    return s.upper()


def vendor_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40]
    if not slug:
        raise ValueError(f"cannot derive an identifier from vendor name {name!r}")
    return slug


def date_chain_errors(chain: Sequence[tuple[str, date | None]]) -> list[str]:
    """Present dates must not go backwards along the chain (missing dates are skipped)."""
    errs: list[str] = []
    prev_name: str | None = None
    prev: date | None = None
    for name, d in chain:
        if d is None:
            continue
        if prev is not None and d < prev:
            errs.append(f"{name} ({d.isoformat()}) is before {prev_name} ({prev.isoformat()})")
        prev_name, prev = name, d
    return errs


def ensure_source(session: Session, **fields: Any) -> Source:
    """Insert or update a Source row. `source_id` is the key; other fields overwrite."""
    sid = fields["source_id"]
    src = session.get(Source, sid)
    if src is None:
        src = Source(source_id=sid)
        session.add(src)
    fields.setdefault("retrieved_at", utcnow())
    for k, v in fields.items():
        if k != "source_id":
            setattr(src, k, v)
    session.flush()
    return src


def upsert_ipo(session: Session, external_key: str, *, company: dict[str, Any], ipo: dict[str, Any]) -> IPO:
    """Create or update the IPO (and its Company) keyed by external_key."""
    row = session.scalars(select(IPO).where(IPO.external_key == external_key)).one_or_none()
    if row is None:
        row = IPO(external_key=external_key, company=Company())
        session.add(row)
    for k, v in company.items():
        setattr(row.company, k, v)
    for k, v in ipo.items():
        setattr(row, k, v)
    session.flush()
    return row


def clear_rows(session: Session, model: Any, ipo_id: int, source_id: str | None = None) -> None:
    """Delete one IPO's child rows (optionally only those from one source) ahead of a reinsert."""
    stmt = delete(model).where(model.ipo_id == ipo_id)
    if source_id is not None:
        stmt = stmt.where(model.source_id == source_id)
    session.execute(stmt)
