"""Loaders for open datasets already on disk.

- load_ghosh: data/processed/*.parquet written by ghosh2024.py -> IPO, subscription, listing, financial and
  GMP rows. Data class third_party (grade C); GMP is unverified (grade D) as the parquet's own registry says.
- load_iposcouter: IPO Scouter GMP-vs-listing CSV (CC BY 4.0) -> IPO, listing and GMP rows.

Both are idempotent: IPOs upsert on external_key, child rows are replaced per IPO and source.
"""
from __future__ import annotations

import csv
import json
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..config import settings
from ..db.models import FinancialLine, GMPObservation, ListingOutcome, SubscriptionSnapshot
from ..provenance import sha256_file
from .common import (clean_symbol, clear_rows, ensure_source, opt_date, opt_float, opt_int, opt_str, today_utc,
                     upsert_ipo)
from .manual import derive_status

log = logging.getLogger(__name__)

GHOSH_MAIN = "ghosh2024_mainboard_v18"
GHOSH_GMP = "ghosh2024_gmp_mainboard"
GHOSH_GMP_TRACKER = "investorgain (via Ghosh 2024)"

ISC_MAIN = "iposcouter_gmp_vs_listing_2026"
ISC_GMP = "iposcouter_gmp_vs_listing_2026_gmp"
ISC_ATTRIBUTION = "Source: IPO Scouter (iposcouter.com) — https://iposcouter.com/ipo-gmp-vs-listing-price/"
ISC_TRACKER = "IPO Scouter (aggregated from public grey-market trackers)"
ISC_URL = "https://iposcouter.com/ipo-gmp-vs-listing-price/"
ISC_LICENCE = "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)"

_DROP_NAME_WORDS = {"limited", "ltd", "the", "private", "pvt"}


# ----------------------------------------------------------------------------- Ghosh 2024
def _read_parquet(path: Path, *, required: bool = True) -> pd.DataFrame | None:
    if not path.exists():
        if required:
            raise FileNotFoundError(f"{path} not found; run ipo_intel.ingest.ghosh2024.run first")
        return None
    return pd.read_parquet(path)


def _read_registry(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"{path} not found; the Ghosh source registry is required for provenance")
    out: dict[str, dict[str, Any]] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            out[rec["source_id"]] = rec
    return out


def _source_fields(rec: dict[str, Any]) -> dict[str, Any]:
    out = dict(rec)
    out["retrieved_at"] = datetime.fromisoformat(rec["retrieved_at"]) if rec.get("retrieved_at") else None
    out["upstream"] = list(rec.get("upstream") or [])
    return out


def _norm_name(s: Any) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", str(s).lower()).split()
    return " ".join(w for w in words if w not in _DROP_NAME_WORDS)


def _flags_payload(rec: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in rec.items():
        if k == "ipo_id":
            continue
        if isinstance(v, (bool, np.bool_)):
            out[k] = bool(v)
        else:
            out[k] = opt_float(v)
    return out


def _link_gmp(rec: dict[str, Any], issues: list[dict[str, Any]]) -> int | None:
    """Link a GMP row to one IPO: same NSE symbol and listing date, else same listing date and normalised name.
    Ambiguous or missing matches stay unlinked (ipo_id NULL)."""
    ld = opt_date(rec.get("listing_date"))
    sym = clean_symbol(rec.get("nse_symbol"))
    if ld is None:
        return None
    if sym:
        hits = [i for i in issues if i["listing_date"] == ld and i["nse_symbol"] == sym]
        if len(hits) == 1:
            return hits[0]["id"]
    nn = _norm_name(rec.get("name"))
    hits = [i for i in issues if i["listing_date"] == ld and i["norm_name"] == nn]
    if len(hits) == 1:
        return hits[0]["id"]
    # Tier 3: trackers use short brand names ("Burger King" vs "Burger King India Limited") and the listing
    # date can be off by a day. Require ALL of: listing within 3 days, issue price within 2%, and the
    # tracker's normalised name being a prefix of the legal name (or vice versa). Still unique-or-nothing.
    px = opt_float(rec.get("issue_price"))
    if px and nn:
        hits = [i for i in issues if i["listing_date"] is not None and abs((i["listing_date"] - ld).days) <= 3
                and i.get("issue_price") and abs(i["issue_price"] - px) <= 0.02 * px
                and i["norm_name"] and (i["norm_name"].startswith(nn[:8]) or nn.startswith(i["norm_name"][:8]))]
        if len(hits) == 1:
            return hits[0]["id"]
    return None


def load_ghosh(session: Session, processed_dir: Path | None = None) -> dict[str, int]:
    """Load the Ghosh 2024 parquet tables. Returns the number of rows written per table."""
    pdir = Path(processed_dir) if processed_dir else settings().data_dir / "processed"
    rdir = pdir.parent / "reports"
    issue = _read_parquet(pdir / "ipo_issue.parquet")
    listing = _read_parquet(pdir / "ipo_listing.parquet")
    subs = _read_parquet(pdir / "ipo_subscription.parquet")
    fins = _read_parquet(pdir / "ipo_financials.parquet")
    gmp = _read_parquet(pdir / "gmp_observation.parquet", required=False)
    flags = _read_parquet(rdir / "ipo_quality_flags.parquet", required=False)
    registry = _read_registry(pdir / "source_registry.jsonl")

    counts: Counter[str] = Counter()
    for sid in (GHOSH_MAIN, GHOSH_GMP):
        if sid not in registry:
            raise KeyError(f"source {sid} missing from source_registry.jsonl")
        ensure_source(session, **_source_fields(registry[sid]))
        counts["source"] += 1

    today = today_utc()
    flags_by_id = {r["ipo_id"]: _flags_payload(r) for r in flags.to_dict("records")} if flags is not None else {}
    listing_by_id = {r["ipo_id"]: r for r in listing.to_dict("records")}
    subs_by_id: dict[str, list[dict]] = defaultdict(list)
    for r in subs.to_dict("records"):
        subs_by_id[r["ipo_id"]].append(r)
    fins_by_id: dict[str, list[dict]] = defaultdict(list)
    for r in fins.to_dict("records"):
        fins_by_id[r["ipo_id"]].append(r)

    # ---- IPOs (company + ipo), then per-IPO children
    issue_rows = issue.to_dict("records")
    link_index: list[dict[str, Any]] = []
    for r in issue_rows:
        key = r["ipo_id"]
        listing_date = opt_date(r["listing_date"])
        open_date = opt_date(r["open_date"])
        close_date = opt_date(r["close_date"])
        status = "listed" if listing_date else derive_status(
            today=today, open_date=open_date, close_date=close_date)
        flags_payload = dict(flags_by_id.get(key, {}))
        flags_payload["ofs_fraction_basis"] = opt_str(r["ofs_fraction_basis"])
        flags_payload["lead_managers_unavailable"] = True
        ipo = upsert_ipo(
            session, key,
            company=dict(legal_name=str(r["company_name"]).strip(), short_name=str(r["company_name"]).strip(),
                         nse_symbol=clean_symbol(r["nse_symbol"]), sector=opt_str(r["sector"]),
                         industry=opt_str(r["industry"])),
            ipo=dict(
                board="mainboard", status=status, issue_type=opt_str(r["issue_type"]),
                exchanges=opt_str(r["exchanges"]), open_date=open_date, close_date=close_date,
                listing_date=listing_date, price_band_low=opt_float(r["price_band_low"]),
                price_band_high=opt_float(r["price_band_high"]), issue_price=opt_float(r["issue_price"]),
                lot_size=opt_int(r["lot_size"]), face_value=opt_float(r["face_value"]),
                issue_size_cr=opt_float(r["issue_size_cr"]), fresh_issue_cr=opt_float(r["fresh_amount_cr"]),
                ofs_cr=opt_float(r["ofs_amount_cr"]), ofs_fraction=opt_float(r["ofs_fraction"]),
                retail_min_amount=opt_float(r["retail_min_amount"]), lead_managers=[], registrar=None,
                sector=opt_str(r["sector"]), industry=opt_str(r["industry"]),
                prospectus_url=opt_str(r["prospectus_url"]), source_id=GHOSH_MAIN,
                data_class="third_party", quality_flags=flags_payload,
            ),
        )
        counts["ipo"] += 1
        link_index.append({"id": ipo.id, "listing_date": listing_date, "nse_symbol": clean_symbol(r["nse_symbol"]),
                           "norm_name": _norm_name(r["company_name"]), "issue_price": opt_float(r["issue_price"])})

        clear_rows(session, SubscriptionSnapshot, ipo.id, GHOSH_MAIN)
        for s in subs_by_id.get(key, []):
            is_final = s["kind"] == "final"
            session.add(SubscriptionSnapshot(
                ipo_id=ipo.id, as_of=None, issue_day=None if is_final else opt_int(s["day"]),
                category=str(s["category"]), times_subscribed=opt_float(s["times"]), applications=None,
                is_final=is_final, source_id=GHOSH_MAIN, data_class="third_party"))
            counts["subscription_snapshot"] += 1

        clear_rows(session, ListingOutcome, ipo.id, GHOSH_MAIN)
        lr = listing_by_id.get(key)
        if lr is not None:
            nse = [opt_float(lr[c]) for c in ("nse_open", "nse_high", "nse_low", "nse_close")]
            if any(v is not None for v in nse):
                # Listing price is the NSE opening trade on listing day.
                session.add(ListingOutcome(ipo_id=ipo.id, exchange="NSE", listing_price=nse[0], open=nse[0],
                                           high=nse[1], low=nse[2], close=nse[3], volume=None,
                                           source_id=GHOSH_MAIN, data_class="third_party"))
                counts["listing_outcome"] += 1
            if opt_float(lr["bse_close"]) is not None:
                session.add(ListingOutcome(ipo_id=ipo.id, exchange="BSE", listing_price=None, open=None,
                                           high=None, low=None, close=opt_float(lr["bse_close"]), volume=None,
                                           source_id=GHOSH_MAIN, data_class="third_party"))
                counts["listing_outcome"] += 1

        clear_rows(session, FinancialLine, ipo.id, GHOSH_MAIN)
        for f in fins_by_id.get(key, []):
            value = opt_float(f["value"])
            if value is None:
                continue
            idx = opt_int(f["period_index"])
            session.add(FinancialLine(
                ipo_id=ipo.id, company_id=ipo.company_id, period_label=f"p{idx}", period_index=idx,
                line_item=str(f["metric"]), value=value,
                unit="unknown",  # ORM column is NOT NULL; 'unknown' is the documented value for unstated units
                data_class="third_party", extraction_method="dataset", verification="unverified",
                source_id=GHOSH_MAIN))
            counts["financial_line"] += 1

    # ---- GMP: source-wide replace (unlinked rows have no IPO to scope the delete to)
    session.execute(delete(GMPObservation).where(GMPObservation.source_id == GHOSH_GMP))
    if gmp is not None:
        for g in gmp.to_dict("records"):
            gmp_mid = opt_float(g["gmp_rupees"])
            if gmp_mid is None:
                counts["gmp_skipped_no_value"] += 1
                continue
            ipo_id = _link_gmp(g, link_index)
            session.add(GMPObservation(
                ipo_id=ipo_id, company_name=str(g["name"]), nse_symbol=clean_symbol(g["nse_symbol"]),
                observed_on=None, timing="unknown", gmp_low=None, gmp_high=None, gmp_mid=gmp_mid,
                issue_price_ref=opt_float(g["issue_price"]), tracker=GHOSH_GMP_TRACKER,
                source_id=GHOSH_GMP, data_class="unverified",
                notes="Upstream value; observation date not recorded (timing unknown)."))
            counts["gmp_observation"] += 1
            if ipo_id is None:
                counts["gmp_unlinked"] += 1
    session.flush()
    return dict(counts)


# ----------------------------------------------------------------------------- IPO Scouter
def load_iposcouter(session: Session, csv_path: Path | str) -> dict[str, int]:
    """Load the IPO Scouter GMP-vs-listing CSV (CC BY 4.0, attribution required). Returns counts."""
    path = Path(csv_path)
    digest = sha256_file(path)
    attribution_notes = (
        f"Licence: {ISC_LICENCE}. Attribution: {ISC_ATTRIBUTION}. Dataset v2026.11, data as of 12 Nov 2026 "
        "(README). Read from the repository CSV; percentages in the CSV are derived and not stored here.")
    ensure_source(session, source_id=ISC_MAIN, name="IPO Scouter: India IPO GMP vs actual listing price 2026",
                  publisher="IPO Scouter (iposcouter.com)", url=ISC_URL, data_class="third_party",
                  reliability="B", license=f"{ISC_LICENCE}; {ISC_ATTRIBUTION}", published_at="2026-11-25",
                  sha256=digest, notes=attribution_notes,
                  upstream=["NSE quote pages", "BSE quote pages", "public grey-market trackers"])
    ensure_source(session, source_id=ISC_GMP, name="IPO Scouter: grey market premium quotes (unofficial)",
                  publisher="IPO Scouter (iposcouter.com)", url=ISC_URL, data_class="unverified",
                  reliability="D", license=f"{ISC_LICENCE}; {ISC_ATTRIBUTION}", published_at="2026-11-25",
                  sha256=digest,
                  notes="Unofficial grey-market quotes reported by IPO Scouter from public trackers. Grade D. "
                        "gmp_observed_date is the last reading before listing; timing is 'bidding' only where the "
                        "row notes say so.",
                  upstream=["public grey-market trackers"])

    counts: Counter[str] = Counter()
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        isc_id = (row.get("id") or "").strip()
        if not isc_id:
            counts["skipped_no_id"] += 1
            continue
        segment = (row.get("segment") or "").strip().lower()
        if segment not in ("mainboard", "sme"):
            counts["skipped_unknown_segment"] += 1
            log.warning("iposcouter row %s skipped: unknown segment %r", isc_id, row.get("segment"))
            continue
        name = (row.get("ipo_name") or "").strip()
        key = f"isc:{isc_id}"
        notes = opt_str(row.get("notes"))
        excluded = (row.get("excluded_from_gmp_stats") or "").strip().lower() == "yes"
        exchange_sme = opt_str(row.get("exchange_sme"))
        listing_date = opt_date(row.get("listing_date"))
        if listing_date is None:
            # Every row in this dataset is a listing; a row without a listing date cannot be given a status.
            counts["skipped_no_listing_date"] += 1
            continue
        issue_price = opt_float(row.get("issue_price_inr"))
        day1_note = opt_str(row.get("day1_close_source_note"))
        flags: dict[str, Any] = {"source_row_id": isc_id}
        if notes:
            flags["notes"] = notes
        if excluded:
            flags["excluded_from_gmp_stats"] = True
            flags["exclusion_reason"] = notes or "excluded from GMP statistics; no reason recorded"
        if day1_note:
            flags["day1_close_source_note"] = day1_note
        ipo = upsert_ipo(
            session, key,
            company=dict(legal_name=name, short_name=name),
            ipo=dict(board=segment, status="listed",
                exchanges=exchange_sme if segment == "sme" else None,
                listing_date=listing_date, issue_price=issue_price, source_id=ISC_MAIN,
                data_class="third_party", quality_flags=flags),
        )
        counts["ipo"] += 1
        if excluded:
            counts["excluded_from_gmp_stats"] += 1

        clear_rows(session, ListingOutcome, ipo.id, ISC_MAIN)
        open_px = opt_float(row.get("listing_open_inr"))
        close_px = opt_float(row.get("day1_close_inr"))
        if open_px is not None or close_px is not None:
            exchange = exchange_sme if segment == "sme" else "NSE/BSE"
            if exchange:
                session.add(ListingOutcome(ipo_id=ipo.id, exchange=exchange, listing_price=open_px, open=open_px,
                                           high=None, low=None, close=close_px, volume=None,
                                           source_id=ISC_MAIN, data_class="third_party"))
                counts["listing_outcome"] += 1
            else:
                counts["listing_skipped_no_exchange"] += 1

        clear_rows(session, GMPObservation, ipo.id, ISC_GMP)
        gl = opt_float(row.get("gmp_low_inr"))
        gh = opt_float(row.get("gmp_high_inr"))
        gm = opt_float(row.get("gmp_mid_inr"))
        if gl is not None or gh is not None or gm is not None:
            timing = "bidding" if notes and "during bidding" in notes.lower() else "unknown"
            gmp_notes = "; ".join(x for x in [
                ISC_ATTRIBUTION,
                "EXCLUDED from GMP statistics: " + flags["exclusion_reason"] if excluded else None,
                notes] if x)
            session.add(GMPObservation(
                ipo_id=ipo.id, company_name=name, nse_symbol=None,
                observed_on=opt_date(row.get("gmp_observed_date")), timing=timing,
                gmp_low=gl, gmp_high=gh, gmp_mid=gm, issue_price_ref=issue_price,
                tracker=ISC_TRACKER, source_id=ISC_GMP, data_class="unverified", notes=gmp_notes))
            counts["gmp_observation"] += 1
    session.flush()
    return dict(counts)
