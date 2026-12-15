"""Tests for ipo_intel.ingest: loaders, vendor CSV importer, manual entries.

Databases: each test gets its own SQLite file under tmp_path, so the product DB and the shared test DBs are never
touched. Real-row tests read the Ghosh parquet under data/processed (skipped if absent). Vendor fixtures are
synthetic and their names start with TEST_.
"""
from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from ipo_intel.db.models import (AnchorAllocation, Base, FinancialLine, GMPObservation, IPO, ListingOutcome,
                                 Source, SubscriptionSnapshot)
from ipo_intel.ingest import (ImportReport, add_gmp, add_subscription, create_upcoming, derive_status,
                              import_vendor_csv, load_ghosh, load_iposcouter)
from ipo_intel.ingest.vendor import COLUMNS

REPO = Path(__file__).resolve().parents[2]
PROCESSED = REPO / "data" / "processed"
ISC_CSV = Path("/home/user/iposcouter/india-ipo-gmp-vs-listing/ipo_gmp_vs_listing_2026.csv")
ATTRIBUTION = "Source: IPO Scouter (iposcouter.com) — https://iposcouter.com/ipo-gmp-vs-listing-price/"
TODAY = date(2026, 12, 15)


@pytest.fixture()
def sf(tmp_path: Path) -> sessionmaker:
    engine = create_engine(f"sqlite:///{tmp_path / 'ingest.db'}", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def _count(s: Session, model) -> int:
    return s.scalar(select(func.count()).select_from(model))


def _need(path: Path) -> None:
    if not path.exists():
        pytest.skip(f"{path} not present")


# ----------------------------------------------------------------------------- Ghosh 2024
def test_ghosh_load_is_idempotent(sf):
    _need(PROCESSED / "ipo_issue.parquet")
    with sf() as s:
        first = load_ghosh(s)
        s.commit()
        counts_1 = {m.__tablename__: _count(s, m) for m in (IPO, SubscriptionSnapshot, ListingOutcome,
                                                            FinancialLine, GMPObservation)}
    with sf() as s:
        second = load_ghosh(s)
        s.commit()
        counts_2 = {m.__tablename__: _count(s, m) for m in (IPO, SubscriptionSnapshot, ListingOutcome,
                                                            FinancialLine, GMPObservation)}
    assert first == second
    assert counts_1 == counts_2
    assert first["ipo"] == 418
    assert first["financial_line"] == 4279
    assert first["subscription_snapshot"] == 4166


def test_ghosh_real_row_mapping(sf):
    _need(PROCESSED / "ipo_issue.parquet")
    with sf() as s:
        load_ghosh(s)
        s.commit()
        ipo = s.scalars(select(IPO).where(IPO.external_key == "g24:433")).one()
        assert ipo.company.legal_name == "Edserv Softsystems Limited"
        assert ipo.board == "mainboard" and ipo.status == "listed"
        assert ipo.open_date == date(2009, 2, 5) and ipo.close_date == date(2009, 2, 9)
        assert ipo.listing_date == date(2009, 3, 2)
        assert (ipo.price_band_low, ipo.price_band_high, ipo.issue_price) == (55.0, 60.0, 60.0)
        assert ipo.lot_size == 100 and ipo.face_value == 10.0
        assert ipo.source_id == "ghosh2024_mainboard_v18" and ipo.data_class == "third_party"
        assert ipo.lead_managers == []
        assert ipo.quality_flags["lead_managers_unavailable"] is True
        nse = s.scalars(select(ListingOutcome).where(ListingOutcome.ipo_id == ipo.id,
                                                     ListingOutcome.exchange == "NSE")).one()
        assert (nse.open, nse.close, nse.listing_price) == (60.0, 136.4, 60.0)
        bse = s.scalars(select(ListingOutcome).where(ListingOutcome.ipo_id == ipo.id,
                                                     ListingOutcome.exchange == "BSE")).one()
        assert bse.close == 137.55 and bse.open is None
        fin = s.scalars(select(FinancialLine).where(FinancialLine.ipo_id == ipo.id,
                                                    FinancialLine.line_item == "pat",
                                                    FinancialLine.period_index == 0)).one()
        assert fin.value == 266.28 and fin.unit == "unknown" and fin.extraction_method == "dataset"
        assert fin.verification == "unverified" and fin.period_label == "p0"
        final = s.scalars(select(SubscriptionSnapshot).where(SubscriptionSnapshot.ipo_id == ipo.id,
                                                             SubscriptionSnapshot.is_final.is_(True))).all()
        assert len(final) == 1 and final[0].issue_day is None and final[0].category == "total"
        day1 = s.scalars(select(SubscriptionSnapshot).where(SubscriptionSnapshot.ipo_id == ipo.id,
                                                            SubscriptionSnapshot.issue_day == 1,
                                                            SubscriptionSnapshot.category == "qib")).one()
        assert day1.is_final is False and day1.times_subscribed == 0.0


def test_ghosh_missing_values_stay_none(sf):
    _need(PROCESSED / "ipo_issue.parquet")
    issue = pd.read_parquet(PROCESSED / "ipo_issue.parquet")
    missing_band = issue[issue["price_band_low"].isna()]["ipo_id"].tolist()
    assert missing_band, "fixture expects one IPO with no price band"
    with sf() as s:
        load_ghosh(s)
        s.commit()
        ipo = s.scalars(select(IPO).where(IPO.external_key == missing_band[0])).one()
        assert ipo.price_band_low is None and ipo.price_band_high is None
        no_ofs = issue[issue["ofs_fraction"].isna()]["ipo_id"].iloc[0]
        ipo2 = s.scalars(select(IPO).where(IPO.external_key == no_ofs)).one()
        assert ipo2.ofs_fraction is None
        # every financial line corresponds to a non-NaN upstream value: no zero placeholders added
        assert s.scalar(select(func.count()).select_from(FinancialLine).where(FinancialLine.value.is_(None))) == 0


def test_ghosh_gmp_is_unverified_and_linked_or_unlinked(sf):
    _need(PROCESSED / "gmp_observation.parquet")
    with sf() as s:
        out = load_ghosh(s)
        s.commit()
        rows = s.scalars(select(GMPObservation).where(GMPObservation.source_id == "ghosh2024_gmp_mainboard")).all()
        assert len(rows) == 208 == out["gmp_observation"]
        assert all(r.data_class == "unverified" and r.observed_on is None and r.timing == "unknown" for r in rows)
        linked = sum(1 for r in rows if r.ipo_id is not None)
        assert linked + out["gmp_unlinked"] == 208
        assert linked > 150
        src = s.get(Source, "ghosh2024_gmp_mainboard")
        assert src.reliability == "D" and src.data_class == "unverified"
        main = s.get(Source, "ghosh2024_mainboard_v18")
        assert main.reliability == "C" and main.data_class == "third_party"
        assert "CC BY-NC-SA 4.0" in main.license


# ----------------------------------------------------------------------------- IPO Scouter
def test_iposcouter_mapping_and_attribution(sf):
    _need(ISC_CSV)
    with sf() as s:
        out = load_iposcouter(s, ISC_CSV)
        s.commit()
        assert out["ipo"] == 26 and out["excluded_from_gmp_stats"] == 1
        assert out["listing_outcome"] == 26 and out["gmp_observation"] == 25
        eaaa = s.scalars(select(IPO).where(IPO.external_key == "isc:13")).one()
        assert eaaa.quality_flags["excluded_from_gmp_stats"] is True
        assert "conflicting" in eaaa.quality_flags["exclusion_reason"]
        assert s.scalar(select(func.count()).select_from(GMPObservation).where(GMPObservation.ipo_id == eaaa.id)) == 0
        sahajanand = s.scalars(select(IPO).where(IPO.external_key == "isc:7")).one()
        gmp = s.scalars(select(GMPObservation).where(GMPObservation.ipo_id == sahajanand.id)).one()
        assert gmp.timing == "bidding" and gmp.observed_on == date(2026, 10, 16)
        assert (gmp.gmp_low, gmp.gmp_high, gmp.gmp_mid) == (35.0, 41.0, 38.0)
        assert gmp.data_class == "unverified" and gmp.tracker.startswith("IPO Scouter")
        sme = s.scalars(select(IPO).where(IPO.external_key == "isc:2")).one()
        assert sme.board == "sme" and sme.exchanges == "NSE SME"
        mb = s.scalars(select(IPO).where(IPO.external_key == "isc:1")).one()
        assert mb.board == "mainboard" and mb.exchanges is None
        assert mb.quality_flags["notes"] == "GMP approximate"
        lo = s.scalars(select(ListingOutcome).where(ListingOutcome.ipo_id == mb.id)).one()
        assert (lo.open, lo.close, lo.exchange) == (335.0, 306.75, "NSE/BSE")
        src = s.get(Source, "iposcouter_gmp_vs_listing_2026")
        assert ATTRIBUTION in src.notes and "CC BY 4.0" in src.license
        assert src.reliability == "B" and src.data_class == "third_party"
        gsrc = s.get(Source, "iposcouter_gmp_vs_listing_2026_gmp")
        assert gsrc.reliability == "D" and gsrc.data_class == "unverified"


def test_iposcouter_is_idempotent(sf):
    _need(ISC_CSV)
    with sf() as s:
        a = load_iposcouter(s, ISC_CSV)
        s.commit()
        n1 = (_count(s, IPO), _count(s, GMPObservation), _count(s, ListingOutcome))
    with sf() as s:
        b = load_iposcouter(s, ISC_CSV)
        s.commit()
        n2 = (_count(s, IPO), _count(s, GMPObservation), _count(s, ListingOutcome))
    assert a == b and n1 == n2 == (26, 25, 26)


# ----------------------------------------------------------------------------- manual entries
@pytest.mark.parametrize("kwargs, expected", [
    (dict(listing_date=date(2026, 11, 1)), "listed"),
    (dict(close_date=date(2026, 12, 1)), "closed"),
    (dict(open_date=date(2026, 12, 10), close_date=date(2026, 12, 20)), "open"),
    (dict(open_date=date(2026, 12, 15), close_date=date(2026, 12, 17)), "open"),
    (dict(open_date=date(2027, 1, 5)), "upcoming"),
    (dict(drhp_filed_on=date(2026, 10, 1), rhp_filed_on=date(2026, 11, 20)), "rhp_filed"),
    (dict(drhp_filed_on=date(2026, 10, 1)), "drhp_filed"),
    (dict(close_date=date(2026, 12, 1), listing_date=date(2027, 1, 5)), "closed"),
])
def test_manual_status_derivation(kwargs, expected):
    assert derive_status(today=TODAY, **kwargs) == expected


def test_manual_status_refuses_to_guess():
    with pytest.raises(ValueError):
        derive_status(today=TODAY, drhp_filed_on=date(2027, 2, 1))


def test_create_upcoming_is_unverified_and_status_derived(sf):
    with sf() as s:
        ipo = create_upcoming(s, {"company_name": "TEST_Upcoming Co",
                                  "drhp_filed_on": date(2026, 10, 1),
                                  "rhp_filed_on": date(2026, 12, 5),
                                  "open_date": date(2027, 1, 12),
                                  "close_date": date(2027, 1, 14)}, today=TODAY)
        s.commit()
        assert ipo.status == "upcoming" and ipo.data_class == "unverified"
        assert ipo.source_id == "manual_entry"
        assert ipo.lot_size is None and ipo.issue_price is None and ipo.price_band_low is None
        assert ipo.lead_managers == []
        src = s.get(Source, "manual_entry")
        assert src.data_class == "unverified" and src.reliability == "D"


def test_create_upcoming_rejects_inconsistent_dates(sf):
    with sf() as s, pytest.raises(ValueError):
        create_upcoming(s, {"company_name": "TEST_Bad Dates", "open_date": date(2026, 12, 20),
                            "close_date": date(2026, 12, 10)}, today=TODAY)


def test_add_gmp_requires_tracker(sf):
    with sf() as s:
        ipo = create_upcoming(s, {"company_name": "TEST_Gmp Co", "open_date": date(2027, 1, 12)}, today=TODAY)
        s.commit()
        with pytest.raises(ValidationError):
            add_gmp(s, ipo.id, {"gmp_mid": 12.0})
        with pytest.raises(ValidationError):
            add_gmp(s, ipo.id, {"tracker": "   ", "gmp_mid": 12.0})
        row = add_gmp(s, ipo.id, {"tracker": "TEST_tracker", "gmp_low": 10, "gmp_high": 14,
                                  "observed_on": date(2027, 1, 10), "timing": "bidding"})
        s.commit()
        assert row.gmp_mid == 12.0 and row.data_class == "unverified" and row.source_id == "manual_entry"
        assert row.timing == "bidding"


def test_add_subscription_rules(sf):
    with sf() as s:
        ipo = create_upcoming(s, {"company_name": "TEST_Sub Co", "open_date": date(2027, 1, 12)}, today=TODAY)
        s.commit()
        with pytest.raises(ValidationError):
            add_subscription(s, ipo.id, {"category": "total", "times_subscribed": 2.0, "is_final": True,
                                         "issue_day": 3})
        with pytest.raises(ValidationError):
            add_subscription(s, ipo.id, {"category": "qib", "times_subscribed": 2.0, "is_final": False})
        with pytest.raises(ValidationError):
            add_subscription(s, ipo.id, {"category": "bogus", "times_subscribed": 2.0, "is_final": True})
        row = add_subscription(s, ipo.id, {"category": "total", "times_subscribed": 3.5, "is_final": True})
        s.commit()
        assert row.is_final and row.issue_day is None and row.data_class == "unverified"
        with pytest.raises(LookupError):
            add_subscription(s, 999999, {"category": "total", "times_subscribed": 1.0, "is_final": True})


# ----------------------------------------------------------------------------- vendor CSV
def _write_csv(folder: Path, name: str, rows: list[dict]) -> None:
    cols = COLUMNS[name]
    with (folder / name).open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


def _good_ipo(vid: str = "V1", **over) -> dict:
    base = {"vendor_ipo_id": vid, "company_name": "TEST_Alpha Industries", "board": "mainboard",
            "drhp_filed_on": "2026-01-05", "rhp_filed_on": "2026-02-01", "open_date": "2026-02-10",
            "close_date": "2026-02-12", "allotment_date": "2026-02-13", "listing_date": "2026-02-16",
            "price_band_low_inr": "100", "price_band_high_inr": "110", "issue_price_inr": "105",
            "lot_size": "140", "face_value_inr": "10", "issue_size_cr": "500", "fresh_issue_cr": "300",
            "ofs_cr": "200", "lead_managers": "TEST_Lead A; TEST_Lead B", "isin": "INETEST00001"}
    base.update(over)
    return base


def _vendor_folder(tmp_path: Path) -> Path:
    d = tmp_path / "vendor"
    d.mkdir()
    _write_csv(d, "ipos.csv", [
        _good_ipo("V1"),
        _good_ipo("V2", company_name="TEST_Beta", open_date="2026-03-10", close_date="2026-03-08"),
        _good_ipo("V3", company_name="TEST_Gamma", issue_price_inr="120"),
        _good_ipo("V4", company_name="TEST_Delta", ofs_cr="-5", fresh_issue_cr="505"),
    ])
    _write_csv(d, "subscription.csv", [
        {"vendor_ipo_id": "V1", "issue_day": "1", "category": "qib", "times_subscribed": "0.5", "is_final": "false"},
        {"vendor_ipo_id": "V1", "category": "total", "times_subscribed": "12.3", "is_final": "true",
         "as_of": "2026-02-12T17:00:00+05:30"},
        {"vendor_ipo_id": "V1", "issue_day": "1", "category": "retailer", "times_subscribed": "1", "is_final": "false"},
        {"vendor_ipo_id": "V9", "category": "total", "times_subscribed": "1", "is_final": "true"},
        {"vendor_ipo_id": "V2", "category": "total", "times_subscribed": "1", "is_final": "true"},
        {"vendor_ipo_id": "V1", "category": "total", "times_subscribed": "2", "is_final": "true", "issue_day": "3"},
        {"vendor_ipo_id": "V1", "issue_day": "1", "category": "qib", "times_subscribed": "0.9", "is_final": "false"},
    ])
    _write_csv(d, "listing.csv", [
        {"vendor_ipo_id": "V1", "exchange": "nse", "open_inr": "105", "high_inr": "112", "low_inr": "104",
         "close_inr": "108"},
        {"vendor_ipo_id": "V1", "exchange": "BSE", "high_inr": "100", "low_inr": "110", "close_inr": "104"},
    ])
    _write_csv(d, "gmp.csv", [
        {"vendor_ipo_id": "V1", "tracker": "TEST_tracker", "observed_on": "2026-02-09", "timing": "bidding",
         "gmp_low_inr": "5", "gmp_high_inr": "10"},
        {"vendor_ipo_id": "V1", "tracker": "TEST_tracker_2", "observed_on": "2026-02-09", "gmp_mid_inr": "9"},
        {"vendor_ipo_id": "V1", "tracker": "TEST_tracker_3", "observed_on": "2026-02-09"},
    ])
    _write_csv(d, "financials.csv", [
        {"vendor_ipo_id": "V1", "period_label": "FY2025", "period_end": "2025-03-31", "period_months": "12",
         "period_index": "0", "statement": "pl", "line_item": "revenue", "value": "1000", "unit": "INR crore"},
        {"vendor_ipo_id": "V1", "period_label": "FY2025", "period_end": "2025-03-31", "period_months": "12",
         "line_item": "profit", "value": "1", "unit": "INR crore"},
        {"vendor_ipo_id": "V1", "period_label": "FY2024", "period_end": "2024-03-31", "period_months": "13",
         "line_item": "revenue", "value": "900", "unit": "INR crore"},
    ])
    _write_csv(d, "anchors.csv", [
        {"vendor_ipo_id": "V1", "investor": "TEST_Anchor Fund", "investor_type": "mutual_fund", "shares": "1000",
         "available_at": "2026-02-09"},
    ])
    return d


def _db_counts(s: Session) -> dict[str, int]:
    return {
        "ipo": s.scalar(select(func.count()).select_from(IPO).where(IPO.external_key.like("vendor:test_vendor:%"))),
        "sub": _count(s, SubscriptionSnapshot),
        "listing": _count(s, ListingOutcome),
        "gmp": _count(s, GMPObservation),
        "fin": _count(s, FinancialLine),
        "anchor": _count(s, AnchorAllocation),
    }


def test_vendor_import_validates_and_inserts_only_valid_rows(sf, tmp_path):
    folder = _vendor_folder(tmp_path)
    with sf() as s:
        rep = import_vendor_csv(s, folder, vendor="Test Vendor", license_note="TEST licence")
        s.commit()
        counts = _db_counts(s)
    assert isinstance(rep, ImportReport)
    assert counts == {"ipo": 1, "sub": 2, "listing": 1, "gmp": 2, "fin": 1, "anchor": 1}
    assert rep.rows_ok == 1 + 2 + 1 + 2 + 1 + 1
    assert rep.rows_rejected == len(rep.reasons)
    by_file: dict[str, list] = {}
    for r in rep.reasons:
        by_file.setdefault(r.file, []).append(r)
    ipo_reasons = " | ".join(r.reason for r in by_file["ipos.csv"])
    assert "is before" in ipo_reasons and "outside the price band" in ipo_reasons
    assert "must be >= 0" in ipo_reasons
    sub_reasons = " | ".join(r.reason for r in by_file["subscription.csv"])
    assert "must be one of" in sub_reasons and "not found" in sub_reasons
    assert "parent IPO row was rejected" in sub_reasons and "duplicate" in sub_reasons
    assert "must leave issue_day blank" in sub_reasons
    assert "high_inr is below low_inr" in " ".join(r.reason for r in by_file["listing.csv"])
    assert "at least one of gmp_low_inr" in " ".join(r.reason for r in by_file["gmp.csv"])
    assert "must be one of" in " ".join(r.reason for r in by_file["financials.csv"])
    assert "must be <= 12" in " ".join(r.reason for r in by_file["financials.csv"])
    assert all(r.line >= 2 for r in rep.reasons)


def test_vendor_values_and_provenance(sf, tmp_path):
    folder = _vendor_folder(tmp_path)
    with sf() as s:
        import_vendor_csv(s, folder, vendor="Test Vendor", license_note="TEST licence")
        s.commit()
        ipo = s.scalars(select(IPO).where(IPO.external_key == "vendor:test_vendor:V1")).one()
        assert ipo.status == "listed" and ipo.data_class == "third_party" and ipo.source_id == "vendor_test_vendor"
        assert ipo.lead_managers == ["TEST_Lead A", "TEST_Lead B"]
        assert ipo.issue_price == 105.0 and ipo.lot_size == 140
        assert ipo.company.isin == "INETEST00001"
        assert ipo.open_date == date(2026, 2, 10)
        assert ipo.ofs_fraction is None  # derived fields are not invented by the importer
        final = s.scalars(select(SubscriptionSnapshot).where(SubscriptionSnapshot.is_final.is_(True))).one()
        # 17:00 at +05:30 is 11:30 UTC; SQLite drops tzinfo on read, so compare the stored UTC wall time
        assert final.as_of is not None and final.as_of.replace(tzinfo=None) == datetime(2026, 2, 12, 11, 30)
        assert final.issue_day is None
        gmp = s.scalars(select(GMPObservation).where(GMPObservation.tracker == "TEST_tracker")).one()
        assert gmp.gmp_mid == 7.5 and gmp.data_class == "unverified" and "midpoint" in gmp.notes
        assert gmp.timing == "bidding"
        other = s.scalars(select(GMPObservation).where(GMPObservation.tracker == "TEST_tracker_2")).one()
        assert other.gmp_low is None and other.gmp_high is None and other.gmp_mid == 9.0  # missing stays None
        assert other.timing == "unknown"
        assert s.scalars(select(GMPObservation).where(GMPObservation.tracker == "TEST_tracker_3")).first() is None
        fin = s.scalars(select(FinancialLine)).one()
        assert fin.unit == "INR crore" and fin.data_class == "third_party" and fin.extraction_method == "vendor_csv"
        src = s.get(Source, "vendor_test_vendor")
        assert src.publisher == "Test Vendor" and src.license == "TEST licence" and src.reliability == "B"
        gsrc = s.get(Source, "vendor_test_vendor_gmp")
        assert gsrc.data_class == "unverified" and gsrc.reliability == "D"


def test_vendor_import_is_idempotent(sf, tmp_path):
    folder = _vendor_folder(tmp_path)
    with sf() as s:
        import_vendor_csv(s, folder, vendor="Test Vendor", license_note="TEST licence")
        s.commit()
        first = _db_counts(s)
    with sf() as s:
        import_vendor_csv(s, folder, vendor="Test Vendor", license_note="TEST licence")
        s.commit()
        second = _db_counts(s)
    assert first == second == {"ipo": 1, "sub": 2, "listing": 1, "gmp": 2, "fin": 1, "anchor": 1}


def test_vendor_child_rows_may_reference_an_ipo_already_in_db(sf, tmp_path):
    folder = _vendor_folder(tmp_path)
    with sf() as s:
        import_vendor_csv(s, folder, vendor="Test Vendor", license_note="TEST licence")
        s.commit()
    second = tmp_path / "second"
    second.mkdir()
    _write_csv(second, "ipos.csv", [])
    _write_csv(second, "subscription.csv", [
        {"vendor_ipo_id": "V1", "issue_day": "2", "category": "nii", "times_subscribed": "4.2", "is_final": "false"},
    ])
    with sf() as s:
        rep = import_vendor_csv(s, second, vendor="Test Vendor", license_note="TEST licence")
        s.commit()
        assert rep.rows_ok == 1 and rep.rows_rejected == 0
        subs = s.scalars(select(SubscriptionSnapshot)).all()
        assert len(subs) == 1 and subs[0].category == "nii"  # V1's subscription rows were replaced by this file


def test_vendor_missing_ipos_file_or_header_writes_nothing(sf, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with sf() as s:
        with pytest.raises(FileNotFoundError):
            import_vendor_csv(s, empty, vendor="Test Vendor", license_note="TEST licence")
    bad = tmp_path / "badhdr"
    bad.mkdir()
    (bad / "ipos.csv").write_text("vendor_ipo_id,company_name\nV1,TEST_X\n")
    with sf() as s:
        with pytest.raises(ValueError, match="missing required columns"):
            import_vendor_csv(s, bad, vendor="Test Vendor", license_note="TEST licence")
        assert _count(s, IPO) == 0


def test_vendor_requires_licence_note(sf, tmp_path):
    folder = _vendor_folder(tmp_path)
    with sf() as s, pytest.raises(ValueError):
        import_vendor_csv(s, folder, vendor="Test Vendor", license_note="  ")


def test_derive_ofs_fraction_never_guesses():
    from ipo_intel.ingest.manual import derive_ofs_fraction
    assert derive_ofs_fraction(200.0, 300.0, 500.0) == 0.6
    assert derive_ofs_fraction(None, 300.0, 500.0) == 0.6
    assert derive_ofs_fraction(500.0, None, 500.0) == 0.0          # pure fresh issue
    assert derive_ofs_fraction(None, None, 500.0) is None          # nothing entered -> unknown
    assert derive_ofs_fraction(200.0, None, 500.0) is None         # OFS amount missing -> unknown, not 0
