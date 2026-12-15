"""ML v2 tests: conformal maths, leakage invariants, regime rules, prediction service honesty."""
from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from ipo_intel.ml.conformal import CPD, ScaleModel, conformal_quantile, fit_scale
from ipo_intel.ml.online import CPDConfig, online_cpd
from ipo_intel.ml import regime


# ----------------------------------------------------------------------------- conformal maths
def test_conformal_quantile_finite_sample_is_conservative():
    s = np.arange(1, 10, dtype=float)          # n = 9
    assert conformal_quantile(s, 0.9) == 9.0   # ceil(10*0.9)=9 -> 9th
    assert conformal_quantile(s, 0.1) == 1.0   # floor(10*0.1)=1 -> 1st
    assert conformal_quantile(s, 0.5) == 5.0


def test_cpd_coverage_on_exchangeable_data():
    rng = np.random.default_rng(0)
    hits = []
    for _ in range(300):
        cal = rng.normal(size=60)
        cpd = CPD.fit(cal, None, normalise=False)
        lo, hi = cpd.interval(0.0, None, 0.8)
        y = rng.normal()
        hits.append(lo <= y <= hi)
    assert 0.76 <= np.mean(hits) <= 0.90      # marginal guarantee >= 0.8 (up to MC noise)


def test_scale_model_positive_and_increasing():
    rng = np.random.default_rng(1)
    z = rng.uniform(0, 5, 400)
    r = rng.normal(size=400) * (0.05 + 0.05 * z)
    sm = fit_scale(r, z)
    assert sm.use_z and sm.b > 0
    s = sm.scale(np.array([0.0, 5.0]))
    assert (s > 0).all() and s[1] > s[0]


def test_scale_model_falls_back_when_slope_negative():
    z = np.linspace(0, 1, 100)
    r = 1.0 - z + 1e-3
    sm = fit_scale(r, z)
    assert not sm.use_z


def test_probabilities_monotone_and_bounded():
    cpd = CPD.fit(np.random.default_rng(2).normal(0, 0.2, 200), None, normalise=False)
    ps = [cpd.prob_gt(0.05, None, math.log1p(t)) for t in (0.0, 0.1, 0.2, 0.3)]
    assert all(0 < p < 1 for p in ps)
    assert ps == sorted(ps, reverse=True)
    assert abs(cpd.prob_gt(0.05, None, 0.0) + cpd.prob_lt(0.05, None, 0.0) - 1) < 0.02


def test_cpd_roundtrip():
    cpd = CPD.fit(np.random.default_rng(3).normal(size=50), np.linspace(0, 1, 50))
    back = CPD.from_dict(cpd.to_dict())
    assert back.quantile(0.1, 0.5, 0.9) == pytest.approx(cpd.quantile(0.1, 0.5, 0.9))


# ----------------------------------------------------------------------------- leakage invariant
def test_online_cpd_uses_only_previously_listed_ipos():
    """A calibration row that lists after the test cut-off must not influence the test interval."""
    days = pd.date_range("2015-01-01", periods=120, freq="7D")
    pts = pd.DataFrame({"ipo_id": [f"T{i}" for i in range(120)], "year": days.year, "pred": 0.0,
                        "y": np.random.default_rng(4).normal(0, 0.1, 120), "cutoff": days,
                        "listing_date": days + pd.Timedelta(days=10)})
    test_year = int(pts["year"].max())
    base = online_cpd(pts, None, [test_year], CPDConfig("t", normalise=False, min_cal=20))
    # poison: give every row listed on/after the earliest test cut-off a huge residual
    cut0 = pts.loc[pts.year == test_year, "cutoff"].min()
    poisoned = pts.copy()
    later = (poisoned.listing_date >= cut0) & (poisoned.year < test_year)
    poisoned.loc[later, "y"] = 50.0
    after = online_cpd(poisoned, None, [test_year], CPDConfig("t", normalise=False, min_cal=20))
    assert later.any()
    pd.testing.assert_series_equal(base["hi80"], after["hi80"])


# ----------------------------------------------------------------------------- regime
def test_regime_rules():
    assert regime.classify_row(0.02, 14.0, 0.2, 5) == "calm_up_hot"
    assert regime.classify_row(-0.01, 14.0, 0.05, 5) == "calm_down_cold"
    assert regime.classify_row(0.02, 25.0, 0.3, 5) == "stressed_hot"
    assert regime.classify_row(0.02, 14.0, 0.5, 1) == "calm_up_cold"     # thin primary market
    assert regime.classify_row(None, 14.0, 0.2, 5) == "unknown"
    assert regime.classify_row(float("nan"), 14.0, 0.2, 5) == "unknown"


# ----------------------------------------------------------------------------- service honesty
ART = __import__("ipo_intel.config", fromlist=["settings"]).settings().artifacts_dir
needs_artifacts = pytest.mark.skipif(not (ART / "listing_gain_B_lean_v2" / "model.joblib").exists(),
                                     reason="run `python -m ipo_intel.ml.train` first")


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from ipo_intel.db.models import Base, Source
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(Source(source_id="test_src", name="TEST source", publisher="TEST", license="test-only", data_class="unverified", reliability="D"))
        s.commit()
        yield s


def _ipo(s, **kw):
    from ipo_intel.db.models import IPO, Company
    c = Company(legal_name=kw.pop("name", "TEST_Co Ltd"))
    s.add(c)
    s.flush()
    ipo = IPO(company_id=c.id, status=kw.pop("status", "closed"), source_id="test_src", data_class="unverified", **kw)
    s.add(ipo)
    s.flush()
    return ipo


@needs_artifacts
def test_stage_a_never_shows_point_forecast(session):
    from ipo_intel.ml.service import PredictionService
    ipo = _ipo(session, open_date=date.today(), price_band_low=95, price_band_high=100, issue_size_cr=500)
    out = PredictionService().predict(session, ipo.id)
    a = out["A"]
    assert a.point_forecast_shown is False and a.median_gain is None
    assert a.evidence_status == "insufficient" and a.insufficient_reasons
    assert 0 < a.probabilities["gain_gt_0"] < 1
    assert out["B"] is None and out["L"] is None          # no subscription, no GMP -> no B/L


@needs_artifacts
def test_stage_b_requires_subscription_and_is_calibrated(session):
    from ipo_intel.db.models import SubscriptionSnapshot
    from ipo_intel.ml.service import PredictionService
    ipo = _ipo(session, open_date=date.today() - timedelta(days=3), close_date=date.today() - timedelta(days=1),
               price_band_low=95, price_band_high=100, issue_price=100, issue_size_cr=500, ofs_fraction=0.4)
    session.add(SubscriptionSnapshot(ipo_id=ipo.id, category="total", times_subscribed=60.0, is_final=True,
                                     source_id="test_src", data_class="unverified"))
    session.flush()
    b = PredictionService().predict(session, ipo.id)["B"]
    assert b is not None and b.interval80 is not None
    assert b.interval80.lo < b.quantiles["q50"] < b.interval80.hi
    assert abs(sum(x.prob for x in b.distribution) - 1) < 1e-6
    assert any("unverified" in w for w in b.warnings)      # manual subscription figure is flagged
    hot = b.quantiles["q50"]
    # monotonic sanity: weaker demand -> lower median
    session.query(SubscriptionSnapshot).filter_by(ipo_id=ipo.id).update({"times_subscribed": 1.2})
    session.flush()
    cold = PredictionService().predict(session, ipo.id)["B"].quantiles["q50"]
    assert cold < hot


@needs_artifacts
def test_stage_l_gmp_is_grade_d_and_widens_with_gmp(session):
    from ipo_intel.db.models import GMPObservation
    from ipo_intel.ml.service import PredictionService
    ipo = _ipo(session, issue_price=100, issue_size_cr=500, listing_date=date.today() + timedelta(days=1))
    session.add(GMPObservation(ipo_id=ipo.id, company_name="TEST_Co", observed_on=date.today(), timing="listing_eve",
                               gmp_mid=50.0, issue_price_ref=100, tracker="TEST tracker", source_id="test_src"))
    session.flush()
    svc = PredictionService()
    l_hot = svc.predict(session, ipo.id)["L"]
    assert l_hot.gmp.grade == "D" and l_hot.gmp.available
    assert any("Unofficial" in w for w in l_hot.warnings)
    session.query(GMPObservation).filter_by(ipo_id=ipo.id).update({"gmp_mid": 2.0})
    session.flush()
    l_cold = svc.predict(session, ipo.id)["L"]
    w_hot = l_hot.interval80.hi - l_hot.interval80.lo
    w_cold = l_cold.interval80.hi - l_cold.interval80.lo
    assert w_hot > w_cold                                  # hot GMP -> wider calibrated band


@needs_artifacts
def test_listed_ipo_without_oos_forecast_is_insufficient(session):
    from ipo_intel.db.models import ListingOutcome, SubscriptionSnapshot
    from ipo_intel.ml.service import PredictionService
    ipo = _ipo(session, status="listed", issue_price=100, issue_size_cr=300, listing_date=date(2010, 5, 1),
               open_date=date(2010, 4, 20), close_date=date(2010, 4, 22), external_key="TEST:none")
    session.add(SubscriptionSnapshot(ipo_id=ipo.id, category="total", times_subscribed=5.0, is_final=True,
                                     source_id="test_src", data_class="unverified"))
    session.add(ListingOutcome(ipo_id=ipo.id, exchange="NSE", open=110.0, source_id="test_src", data_class="unverified"))
    session.flush()
    b = PredictionService().predict(session, ipo.id)["B"]
    assert b.evidence_status == "insufficient" and b.median_gain is None
    assert "in-sample" in b.insufficient_reasons[0]


@needs_artifacts
def test_stage_l_pre_open_quote_is_not_a_forecast(session):
    """A grey-market quote taken before bidding is outside the listing-eve calibration: shown, never forecast."""
    from ipo_intel.db.models import GMPObservation
    from ipo_intel.ml.service import PredictionService
    ipo = _ipo(session, open_date=date.today() + timedelta(days=2), close_date=date.today() + timedelta(days=6),
               listing_date=date.today() + timedelta(days=9), price_band_low=95, price_band_high=100, issue_size_cr=500)
    session.add(GMPObservation(ipo_id=ipo.id, company_name="TEST_Co", observed_on=date.today(), timing="pre_open",
                               gmp_mid=20.0, issue_price_ref=100, tracker="TEST tracker", source_id="test_src"))
    session.flush()
    lp = PredictionService().predict(session, ipo.id)["L"]
    assert lp.evidence_status == "insufficient" and lp.point_forecast_shown is False
    assert any("pre_open" in r for r in lp.insufficient_reasons)
    assert lp.gmp.available and lp.gmp.grade == "D"          # the quote itself is still shown, labelled
