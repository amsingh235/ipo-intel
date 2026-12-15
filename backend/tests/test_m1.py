"""Leakage guards and parser tests for Milestone 1. Run: pytest -q backend/tests"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ipo_intel import features
from ipo_intel.ingest.ghosh2024 import parse_date, parse_price_band, parse_shares_and_amount, to_float
from ipo_intel.ml.walkforward import _inner_split, split_masks

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed"


# ----------------------------------------------------------------------------- parsers
def test_price_band():
    assert parse_price_band("55 to 60 per share") == (55, 60)
    assert parse_price_band("1,100 to 1,125 per share") == (1100, 1125)
    assert parse_price_band("120 per share") == (120, 120)
    assert all(np.isnan(v) for v in parse_price_band(None))


def test_shares_and_amount():
    assert parse_shares_and_amount("18,326,227 shares (aggregating up to 2,800.00 Cr)") == (18326227, 2800.0)
    s, a = parse_shares_and_amount("[.] shares (aggregating up to 627.00 Cr)")
    assert np.isnan(s) and a == 627.0
    s, a = parse_shares_and_amount("5,120,619 shares of 10 (aggregating up to [.] Cr)")
    assert s == 5120619 and np.isnan(a)


def test_dates_and_numbers():
    assert parse_date("Aug 3, 2009") == pd.Timestamp("2009-08-03")
    assert parse_date("Feb 05, 2009") == pd.Timestamp("2009-02-05")
    assert to_float("2.27%") == 2.27 and np.isnan(to_float("[.]"))


# ----------------------------------------------------------------------------- leakage
def _synthetic_meta(n=300, seed=0):
    rng = np.random.default_rng(seed)
    close = pd.Timestamp("2010-01-01") + pd.to_timedelta(np.sort(rng.integers(0, 365 * 14, n)), "D")
    listing = close + pd.to_timedelta(rng.integers(3, 25, n), "D")
    return pd.DataFrame({"cutoff": close, "listing_date": listing, "year": close.year}, index=[f"x{i}" for i in range(n)])


@pytest.mark.parametrize("year", range(2012, 2024))
def test_outer_split_never_trains_on_unlisted(year):
    meta = _synthetic_meta()
    train, test = split_masks(meta, pd.Series(True, index=meta.index), year)
    if test.any():
        assert meta.loc[train, "listing_date"].max() < meta.loc[test, "cutoff"].min()
        assert not (train & test).any()


def test_inner_split_respects_time():
    meta = _synthetic_meta()
    train, _ = split_masks(meta, pd.Series(True, index=meta.index), 2020)
    itr, ival = _inner_split(meta, train)
    assert ival.sum() >= 40
    assert meta.loc[itr, "listing_date"].max() < meta.loc[ival, "cutoff"].min()
    assert not (itr & ival).any() and (itr | ival).le(train).all()


def test_recent_ipo_stats_use_only_prior_listings():
    listing = pd.DataFrame({"listing_date": pd.to_datetime(["2020-01-10", "2020-02-01", "2020-03-01"]),
                            "listing_gain_open": [0.5, -0.2, 9.9]}, index=["a", "b", "c"])
    cut = pd.Series(pd.to_datetime(["2020-02-01", "2020-03-02"]), index=["q", "r"])
    s = features._recent_ipo_stats(cut, listing)
    # cut-off 2020-02-01 must not see 'b' (listed that same day) -> only 'a'
    assert s.loc["q", "recent_ipo_count_90d"] == 1 and s.loc["q", "recent_ipo_mean_gain_90d"] == 0.5
    assert s.loc["r", "recent_ipo_count_90d"] == 3


@pytest.mark.skipif(not (PROCESSED / "ipo_issue.parquet").exists(), reason="run the pipeline first")
def test_stage_a_has_no_post_open_information():
    t = {n: pd.read_parquet(PROCESSED / f"{n}.parquet") for n in
         ["ipo_issue", "ipo_listing", "ipo_subscription", "ipo_financials", "market_snapshot"]}
    fa, fb = features.build(t, "A"), features.build(t, "B")
    banned = ("sub_", "prev_week", "prev_day")
    assert not [c for c in fa.X.columns if any(b in c for b in banned)]
    assert any("sub_total_final" in c for c in fb.X.columns)
    # Month-straddling issues must not carry the (incomplete) previous-month market change in stage A.
    issue = t["ipo_issue"].set_index("ipo_id")
    straddle = issue.open_date.dt.to_period("M") != issue.close_date.dt.to_period("M")
    assert fa.X.loc[straddle[straddle].index, "nifty50_chg_prev_month"].isna().all()
    # Every IPO's momentum window ends before its own listing.
    assert (fa.meta.cutoff < fa.meta.listing_date).all()
