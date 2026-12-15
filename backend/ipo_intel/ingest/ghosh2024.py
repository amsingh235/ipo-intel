"""Adapter: Ghosh et al. (2024) Indian IPO dataset -> canonical tables.

Upstream: https://huggingface.co/datasets/sohomghosh/Indian_IPO_datasets (CC BY-NC-SA 4.0)
Paper:    arXiv:2412.16174 "Experimenting with Multi-modal Information to Predict Success of Indian IPOs"
The authors compiled it largely from chittorgarh.com pages plus SEBI prospectus links, NSE/BSE
listing prices, investing.com index data and World Bank macro data.

Treatment: everything from this file is DataClass.THIRD_PARTY / Reliability.C. It is used to
develop and stress-test the methodology, and is meant to be superseded field-by-field by official
or licensed data (Blueprint decision D1). Licence is non-commercial: fine for research, not for a
commercial product.
"""
from __future__ import annotations

import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from ..provenance import DataClass, Reliability, Source, SourceRegistry, sha256_file, utc_now

warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")

HF_BASE = "https://huggingface.co/datasets/sohomghosh/Indian_IPO_datasets/resolve/main"
MAINBOARD_FILE = "ipo_mainline_final_data_v18.xlsx"
GMP_FILE = "GMP_Mainline_2019_2024YTD_Investorgrain_CLEAN.xlsx"
SOURCE_ID_MAIN = "ghosh2024_mainboard_v18"
SOURCE_ID_GMP = "ghosh2024_gmp_mainboard"

_NUM = re.compile(r"[-+]?\d[\d,]*\.?\d*")


# ----------------------------------------------------------------------------- parsing helpers
def to_float(x) -> float:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return np.nan
    if isinstance(x, (int, float, np.integer, np.floating)):
        return float(x)
    s = str(x).strip().replace("%", "")
    if s in {"", "-", "[.]", "nan", "None"}:
        return np.nan
    m = _NUM.search(s)
    return float(m.group(0).replace(",", "")) if m else np.nan


def parse_price_band(s) -> tuple[float, float]:
    if not isinstance(s, str):
        return (np.nan, np.nan)
    nums = [float(n.replace(",", "")) for n in _NUM.findall(s)]
    if len(nums) >= 2:
        return (min(nums[:2]), max(nums[:2]))
    if len(nums) == 1:
        return (nums[0], nums[0])
    return (np.nan, np.nan)


def parse_shares_and_amount(s) -> tuple[float, float]:
    """'18,326,227 shares (aggregating up to 2,800.00 Cr)' -> (18326227, 2800.0). '[.]' -> NaN."""
    if not isinstance(s, str):
        return (np.nan, np.nan)
    shares = np.nan
    m = re.match(r"\s*([\d,]+)\s+shares", s)
    if m:
        shares = float(m.group(1).replace(",", ""))
    amt = np.nan
    m = re.search(r"aggregating up to\s*([\d,]+\.?\d*)\s*Cr", s)
    if m:
        amt = float(m.group(1).replace(",", ""))
    return (shares, amt)


def parse_date(s) -> pd.Timestamp:
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return pd.NaT
    if isinstance(s, pd.Timestamp):
        return s.normalize()
    s = str(s).strip()
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%b-%Y", "%A, %B %d, %Y"):
        try:
            return pd.Timestamp(pd.to_datetime(s, format=fmt)).normalize()
        except (ValueError, TypeError):
            continue
    return pd.NaT


# ----------------------------------------------------------------------------- registry
def register_sources(raw_dir: Path, registry: SourceRegistry) -> None:
    common = dict(
        publisher="Sohom Ghosh et al. (Hugging Face dataset)",
        data_class=DataClass.THIRD_PARTY,
        reliability=Reliability.C,
        license="CC BY-NC-SA 4.0 (non-commercial)",
        retrieved_at=utc_now(),
        published_at="2024-12-27",
        upstream=("chittorgarh.com", "sebi.gov.in", "nseindia.com", "bseindia.com", "investing.com", "World Bank"),
    )
    registry.register(Source(
        source_id=SOURCE_ID_MAIN, name="Indian mainboard IPO dataset v18", url=f"{HF_BASE}/{MAINBOARD_FILE}",
        sha256=sha256_file(raw_dir / MAINBOARD_FILE),
        notes="418 mainboard IPOs, close dates 2009-2023. Day-wise category subscription mostly stops at day 2.",
        **common))
    registry.register(Source(
        source_id=SOURCE_ID_GMP, name="Mainboard grey market premium vs listing 2019-2024", url=f"{HF_BASE}/GMP_data/{GMP_FILE}",
        sha256=sha256_file(raw_dir / GMP_FILE),
        notes="GMP is an unofficial, unregulated indicator; observation time not recorded (assume last pre-listing quote).",
        **{**common, "reliability": Reliability.D, "data_class": DataClass.UNVERIFIED,
           "upstream": ("investorgain.com",)}))


# ----------------------------------------------------------------------------- normalisation
def build_tables(raw_dir: Path) -> dict[str, pd.DataFrame]:
    df = pd.read_excel(raw_dir / MAINBOARD_FILE)
    df["ipo_id"] = "g24:" + df["mapping_key"].astype(str)

    # ---- issue master
    band = df["Price Band"].map(parse_price_band)
    tot = df["Total Issue Size"].map(parse_shares_and_amount)
    fresh = df["Fresh Issue"].map(parse_shares_and_amount)
    ofs = df["Offer for Sale"].map(parse_shares_and_amount)

    issue = pd.DataFrame({
        "ipo_id": df["ipo_id"],
        "company_name": df["Issuer Company"].str.replace(r"\s+IPO$", "", regex=True).str.strip(),
        "nse_symbol": df["NSE_symbol"].astype(str).str.strip().str.upper(),
        "board": "mainboard",
        "exchanges": df["Exchange"],
        "issue_type": np.where(df["Issue Type"].str.contains("Book", na=False), "book_built", "fixed_price"),
        "sector": df["Sector"],
        "industry": df["Industry"],
        "open_date": df["Open Date"].map(parse_date),
        "close_date": df["Close Date"].map(parse_date),
        "listing_date": df["Listing Date"].map(parse_date),
        "price_band_low": [b[0] for b in band],
        "price_band_high": [b[1] for b in band],
        "issue_price": df["Final_Issue_Price"].map(to_float),
        "issue_size_cr": df["Issue Size (Rs Cr.)"].map(to_float),
        "total_shares_offered": [t[0] for t in tot],
        "fresh_shares": [f[0] for f in fresh],
        "fresh_amount_cr": [f[1] for f in fresh],
        "ofs_shares": [o[0] for o in ofs],
        "ofs_amount_cr": [o[1] for o in ofs],
        "lot_size": df["Lot Size"].map(to_float),
        "face_value": df["Face Value per share"].map(to_float),
        "retail_min_amount": df["Retail (Min)_Amount"].map(to_float),
        "prospectus_url": df["most_relevant_link"],
        "source_id": SOURCE_ID_MAIN,
        "data_class": DataClass.THIRD_PARTY.value,
    })
    issue["ofs_fraction"] = _ofs_fraction(issue)
    issue["ofs_fraction_basis"] = _ofs_basis(issue)

    # ---- listing-day outcome (targets)
    listing = pd.DataFrame({
        "ipo_id": df["ipo_id"],
        "listing_date": issue["listing_date"],
        "issue_price": issue["issue_price"],
        "nse_open": df["NSE_Open"].map(to_float),
        "nse_high": df["NSE_High"].map(to_float),
        "nse_low": df["NSE_Low"].map(to_float),
        "nse_close": df["NSE_Last_Trade"].map(to_float),
        "bse_close": df["BSE_Last_Trade"].map(to_float),
        "source_id": SOURCE_ID_MAIN,
        "data_class": DataClass.THIRD_PARTY.value,
    })
    listing["listing_gain_open"] = listing["nse_open"] / listing["issue_price"] - 1
    listing["listing_day_return_close"] = listing["nse_close"] / listing["issue_price"] - 1

    # ---- subscription (long). Values are cumulative "times subscribed" at end of each day.
    rows = []
    for _, r in df.iterrows():
        for d in range(1, 7):
            for cat in ("qib", "nii", "retail", "total"):
                v = to_float(r.get(f"day_{d}_{cat}"))
                if not np.isnan(v):
                    rows.append((r["ipo_id"], d, cat, v, "daywise"))
        v = to_float(r.get("Total_subscriptions"))
        if not np.isnan(v):
            rows.append((r["ipo_id"], None, "total", v, "final"))
    subscription = pd.DataFrame(rows, columns=["ipo_id", "day", "category", "times", "kind"])
    subscription["source_id"] = SOURCE_ID_MAIN
    subscription["data_class"] = DataClass.THIRD_PARTY.value

    # ---- financials (long). period_index 0 = latest reported period in the offer document.
    # Units are not stated by the upstream; treat absolute levels as unit-uncertain and use ratios.
    frows = []
    metrics = {"assets": "total_assets", "revenue": "revenue", "profit after tax": "pat",
               "net worth": "net_worth", "total borrowing": "total_borrowing", "total income": "total_income",
               "reserves and surplus": "reserves_surplus"}
    for _, r in df.iterrows():
        for p in range(0, 6):
            for raw_m, m in metrics.items():
                col = f"{p}_{raw_m}"
                if col in df.columns:
                    v = to_float(r.get(col))
                    if not np.isnan(v):
                        frows.append((r["ipo_id"], p, m, v))
    financials = pd.DataFrame(frows, columns=["ipo_id", "period_index", "metric", "value"])
    financials["unit"] = "unknown (upstream: INR crore or lakh)"
    financials["source_id"] = SOURCE_ID_MAIN
    financials["data_class"] = DataClass.THIRD_PARTY.value

    # ---- market snapshot as supplied upstream (relative to close date)
    mkt = pd.DataFrame({"ipo_id": df["ipo_id"]})
    for c in ["nifty50", "vix"]:
        for w in ["daily", "weekly", "monthly"]:
            mkt[f"{c}_chg_{w}"] = df[f"Chg%_{c}_{w}"].map(to_float) / 100.0
            mkt[f"{c}_close_{w}"] = df[f"Price_{c}_{w}"].map(to_float)
    mkt["window_note"] = ("daily = session before close date; weekly = week before; "
                          "monthly = calendar month before the close-date month")
    mkt["source_id"] = SOURCE_ID_MAIN
    mkt["data_class"] = DataClass.THIRD_PARTY.value

    # ---- broker/member review counts: kept for reference but timestamp of collection unknown
    reviews = pd.DataFrame({
        "ipo_id": df["ipo_id"],
        **{c.lower(): df[c] for c in ["Brokers_Subscribe", "Brokers_Neutral", "Brokers_Avoid",
                                      "Members_Subscribe", "Members_Neutral", "Members_Avoid"]},
        "availability_note": "collection time unknown; excluded from point-in-time models",
        "source_id": SOURCE_ID_MAIN,
    })

    return {"ipo_issue": issue, "ipo_listing": listing, "ipo_subscription": subscription,
            "ipo_financials": financials, "market_snapshot": mkt, "ipo_reviews": reviews,
            "gmp_observation": build_gmp(raw_dir)}


def _ofs_fraction(issue: pd.DataFrame) -> pd.Series:
    by_shares = issue["ofs_shares"] / issue["total_shares_offered"]
    by_amount = issue["ofs_amount_cr"] / issue["issue_size_cr"]
    out = by_shares.where(by_shares.between(0, 1.0001), by_amount.where(by_amount.between(0, 1.0001)))
    # Upstream lists an OFS line only when there is one. Fresh line present + no OFS line => 0% OFS.
    no_ofs = issue["ofs_shares"].isna() & issue["ofs_amount_cr"].isna() & (
        issue["fresh_shares"].notna() | issue["fresh_amount_cr"].notna())
    out = out.where(~no_ofs, 0.0)
    no_fresh = issue["fresh_shares"].isna() & issue["fresh_amount_cr"].isna() & (
        issue["ofs_shares"].notna() | issue["ofs_amount_cr"].notna())
    out = out.where(~(no_fresh & out.isna()), 1.0)
    return out.clip(0, 1)


def _ofs_basis(issue: pd.DataFrame) -> pd.Series:
    has_f = issue["fresh_shares"].notna() | issue["fresh_amount_cr"].notna()
    has_o = issue["ofs_shares"].notna() | issue["ofs_amount_cr"].notna()
    return pd.Series(np.select([has_f & has_o, has_f, has_o], ["both_lines", "fresh_only", "ofs_only"], "unknown"),
                     index=issue.index)


def build_gmp(raw_dir: Path) -> pd.DataFrame:
    g = pd.read_excel(raw_dir / GMP_FILE)
    sym = g["IPO"].astype(str).str.extract(r"\(([A-Z0-9&\-]+)\s*,")[0]
    out = pd.DataFrame({
        "name": g["IPO"].astype(str).str.replace(r"\s*IPO.*$", "", regex=True).str.strip(),
        "nse_symbol": sym.str.upper(),
        "listing_date": g["Listing Date"].map(parse_date),
        "issue_price": g["IPO Issue Price"].map(to_float),
        "gmp_rupees": g["GMP"].map(to_float),
        "subscription_total": g["Subscription"].map(to_float),
        "listing_price": g["IPO Listing Price"].map(to_float),
        "source_id": SOURCE_ID_GMP,
        "data_class": DataClass.UNVERIFIED.value,
    })
    out["gmp_implied_gain"] = out["gmp_rupees"] / out["issue_price"]
    out["listing_gain_actual"] = out["listing_price"] / out["issue_price"] - 1
    return out


def run(raw_dir: Path, out_dir: Path, registry: SourceRegistry) -> dict[str, pd.DataFrame]:
    register_sources(raw_dir, registry)
    tables = build_tables(raw_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, t in tables.items():
        t.to_parquet(out_dir / f"{name}.parquet", index=False)
    return tables
