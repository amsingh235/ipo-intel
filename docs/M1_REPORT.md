# Milestone 1: Data and methodology feasibility (report)

**Reproduce:**
```bash
cd backend && python -m ipo_intel.pipeline && pytest -q tests
```
Runtime is about 2 minutes. The generated tables are in `data/reports/m1_tables.md` and the raw numbers in `data/reports/m1_results.json`.

**Bottom line.** The research engine's core is built and leakage-tested. The data tells us where the product's value is and where it isn't:
1. Listing-day outcomes **cannot** be predicted before subscription with the features we have.
2. After subscription they are well ranked and well calibrated, but mostly by one variable.
3. The unofficial grey-market premium beats our model.
4. The open data available today is not good enough for production.

---

## 1. What was built

| Module | File | What it does |
|---|---|---|
| Provenance | `backend/ipo_intel/provenance.py` | Six data classes, A–D reliability, append-only source registry with SHA-256 |
| Ingestion | `backend/ipo_intel/ingest/ghosh2024.py` | Normalises the open dataset into canonical tables (issue, listing, subscription snapshots, financials, market, GMP), every row tagged with source and data class |
| Validation | `backend/ipo_intel/validate.py` | 15 per-IPO data-quality flags + summary |
| Features | `backend/ipo_intel/features.py` | Point-in-time features for stage A (pre-subscription) and stage B (post-subscription) |
| Backtest | `backend/ipo_intel/ml/walkforward.py` | Expanding-window walk-forward 2015–2023; inner-window model selection; conformal predictive distributions; baselines |
| Evaluation | `backend/ipo_intel/ml/evaluate.py`, `metrics.py`, `explain.py` | MAE/RMSE/R²_oos/Spearman/direction/quintile spread, Brier skill, ECE, reliability, coverage, slices, SHAP |
| Analyses | `backend/ipo_intel/analysis/` | Base-rate hypothesis test; GMP benchmark |
| Tests | `backend/tests/test_m1.py` | 18 tests: parsers + leakage invariants (train never contains an IPO listed after a test cut-off; stage A has no subscription or post-open market data; momentum uses only prior listings) |
| Target schema | `db/schema.sql` | Production PostgreSQL schema (37 statements, parses) |

**Data used:**
- Ghosh et al. (2024), *Experimenting with Multi-modal Information to Predict Success of Indian IPOs*, arXiv:2412.16174, Hugging Face `sohomghosh/Indian_IPO_datasets`.
- 418 mainboard IPOs, close dates 2009–2023.
- Licence: **CC BY-NC-SA 4.0 (non-commercial)**.
- Compiled mostly from an aggregator site (chittorgarh.com), so registered as `third_party`, reliability C.

---

## 2. Hypothesis test: "most Indian IPOs are profitable" (listing day only)

| Measure (n = 418) | Value | 95% bootstrap CI |
|---|---|---|
| Opened above issue price | **69.1%** | 64.6–73.4% |
| Opened below issue price | 24.2% | |
| Opened *exactly* at issue price | 6.7% | suspect data, see §5 |
| Closed listing day below issue price | **32.1%** | |
| Median listing gain (open) | **+4.9%** | +4.0% to +7.0% |
| Mean listing gain (open) | +16.6% | +13.7% to +19.7% |
| Issue-size-weighted mean gain | +11.4% | |
| Gain > 10% at open | 40.9% | |

**How to read it:**
- The *typical* IPO lists only about 5% up.
- The mean is pulled up by a minority of big winners.
- One in three ends day 1 below issue price.
- Large issues list lower.
- Results vary hugely by year: the median ranges from +1.4% (2018) to +43% (2020).

**What this cannot tell us yet:**
- What an *applicant* earns: allotment odds are worst in the hottest issues (Blueprint 2.3).
- Anything about 1–12-month returns: there is no price history yet.

Excluding the 28 suspect rows changes little: 74% open above issue, median +5.9%.

---

## 3. Listing-gain prediction: walk-forward 2015–2023 (294 out-of-sample IPOs)

Each test year is predicted using only IPOs that listed before it. Models are frozen for the year.

### Stage A: before subscription opens
**Features:**
- issue size, price, band width, OFS share;
- financial ratios (margins, growth, ROA, loss history);
- sector;
- previous-month Nifty and VIX;
- last 90 days' IPO listing statistics.

| Model | MAE | R²_oos vs. mean | Spearman |
|---|---|---|---|
| **Baseline: historical mean** | **23.3%** | 0.00 | 0.07 |
| Ridge | 23.7% | 0.03 | 0.08 |
| Random forest | 23.9% | 0.03 | 0.05 |
| Ensemble (top-3 by inner validation) | 24.2% | 0.02 | 0.06 |
| CatBoost | 24.4% | 0.01 | 0.08 |
| LightGBM | 24.9% | −0.03 | 0.07 |
| Baseline: recent-IPO momentum | 28.0% | −0.08 | 0.03 |

- P(gain > 0) Brier skill vs. base rate: **−0.10** (worse than always quoting the historical 67%).
- **Verdict: no pre-subscription skill with these features.** The product must not show a pre-subscription "predicted listing gain".
- The two untested inputs are valuation premium vs. peers and anchor-book quality (M6).

### Stage B: after subscription closes (before listing)
Adds final total subscription, day-1/day-2 category subscription, and last-day/last-week market moves.

| Model | MAE | R²_oos | Spearman | Direction | Top-quintile mean gain | Bottom-quintile |
|---|---|---|---|---|---|---|
| Ensemble (equal-weight, all 7) | **14.4%** | 0.55 | 0.78 | 77% | +66.8% | −3.7% |
| Random forest | 14.4% | 0.56 | 0.77 | 74% | +67.1% | −3.5% |
| Ensemble (top-3 inner) | 14.6% | 0.55 | 0.78 | 77% | +65.9% | −3.8% |
| **Baseline: OLS on log(1 + total subscription)** | **15.4%** | 0.51 | 0.77 | 77% | +69.9% | −2.5% |
| Ridge | 15.5% | 0.51 | 0.73 | 76% | | |
| Baseline: historical mean | 23.3% | 0.00 | 0.07 | 67% | | |

**Probabilities** (conformal predictive distribution around the ensemble):

| Event | Base rate | Brier skill vs. base rate | ECE |
|---|---|---|---|
| Gain > 0 | 67% | **0.33** | 0.056 |
| Gain > 10% | 46% | **0.55** | 0.076 |
| Gain > 20% | 35% | **0.60** | 0.052 |
| Gain > 30% | 27% | **0.56** | 0.056 |
| Gain > 0, direct logistic | | 0.23 | 0.111 |

- **80% interval coverage: 75%** (under-covers by 5pp). Median interval width is 35pp. Fix in M6.
- **The edge holds in every regime:**
  - cool primary market: MAE 12.3%, vs. 12.4% for the subscription-only OLS;
  - hot primary market: 15.9% vs. 16.9%;
  - VIX ≥ 18: 13.6% vs. 15.0%.
  - The ensemble's gain over one variable is small everywhere.
- **SHAP:** log(final total subscription) dominates (0.123 mean |SHAP|). Next come day-2 total and day-2 QIB subscription (~0.015 each). Financial ratios barely register.

**Verdict:**
- Stage B is useful: calibrated probabilities with Brier skill 0.33–0.60, and a strong ranking.
- But about 90% of the improvement over the historical mean comes from one public number: total subscription.
- Final-day QIB/NII/retail subscription, missing from this dataset, is the obvious next feature.

### Sensitivity
- **Dropping the 28 suspect rows:** ensemble MAE 15.2% vs. 15.8% (OLS baseline); Brier skill 0.34. Same conclusion.
- **Listing-day *close* as the target:** the ensemble (17.5%) **loses** to the subscription OLS (16.8%). Day-1 drift after the open is harder to predict, and complex models overfit it.

### Model selection lesson
Choosing the top 3 models on recent in-window data was *no better* than averaging all seven. At this sample size:
- prefer equal-weight averaging;
- no stacking;
- no hyper-parameter search without nested time-splits.

---

## 4. Grey-market premium (GMP) benchmark

- **Data:** 207 mainboard IPOs, 2019–2024; GMP-implied gain = GMP / issue price.
- **Caveats:** the source is unofficial, and the time of the quote is unknown, probably the last quote before listing.

| | n | MAE | Spearman | Direction |
|---|---|---|---|---|
| GMP alone (2019–2024) | 207 | 10.9% | 0.88 | 83% |
| **Head-to-head on the same IPOs:** our stage B | 151 | 16.9% | 0.78 | 77% |
| GMP | 151 | **10.5%** | **0.87** | 82% |

**GMP is a far better listing-day forecast than our model.** It likely carries information we lack: final category demand, unofficial book colour, and later timing.

This changes the product strategy:
- **Listing outlook:** show GMP as an unofficial comparator with its measured track record, and test whether our model adds anything *on top of* it.
- **Our differentiation:** fundamentals, valuation, forensics, allotment-adjusted EV, and post-listing analysis, the places GMP is silent.

---

## 5. Data-quality findings (why this dataset can't be the production foundation)

| Issue | Count (of 418) |
|---|---|
| Day-wise category subscription stops before the final day | **413** (final total exists for all) |
| Fresh/OFS split unknown | 199 |
| Revenue / PAT missing | 92 / 91 |
| Listing open exactly equal to issue price (suspected fill) | 28 |
| NSE vs. BSE close differ > 5% | 6 |
| OHLC inconsistent | 4 |
| Listing > 30 days after close | 3 |
| Issue price outside band | 1 |

**Structural gaps:**
- no 2024–2026 IPOs;
- universe completeness unverified;
- no shares outstanding, so no market cap or valuation multiples;
- no post-listing prices;
- financial units not stated.

**Licence:** non-commercial only. These gaps define Milestone 2.

---

## 6. What this changes in the plan
1. **Pre-subscription screen:** comparable-IPO base rates plus fundamentals and valuation. No point forecast unless M6 features flip Brier skill positive.
2. **Post-subscription screen:**
   - calibrated distribution and threshold probabilities;
   - the subscription-only baseline shown alongside;
   - GMP shown separately as unofficial.
3. **New first-class metric:** allotment-adjusted expected value per application (needs category subscription + basis-of-allotment data → M2/M4).
4. **M2 priority:** official/licensed master list, final category-wise subscription and survivorship-free prices outrank everything else.
5. **Modelling defaults:** equal-weight ensembles, conformal intervals with a coverage gate, baselines always displayed.
