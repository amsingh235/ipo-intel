# analytics: pure-function engines

Research and education only. Everything here is deterministic code over plain inputs (no DB session, no LLM).
Missing data is `None` with a reason (`RatioValue.missing`/`note`, `ValuationResult.reasons`, `RedFlagReport.not_evaluated`).

| File | What |
|---|---|
| `taxonomy.py` | canonical line items, RHP/Ind-AS alias map, unit conversion to INR crore, `canonical_sector` |
| `ratios.py` | `compute_ratios(lines)` -> 22 `RatioValue`s (growth, CAGR, margins, ROE, ROCE, D/E, cover, days, cash conversion, working-capital trend, asset turnover), version `rat:v1` |
| `valuation.py` | `valuation_at_band` (mcap, P/E, P/B, EV/EBITDA, EV/Sales, PEG), `peer_comparison` |
| `red_flags.py` | rule set `rf:v1`: `evaluate(ctx)` -> flags; `evaluate_report(ctx)` -> flags + `not_evaluated` + `passed` |
| `allotment.py` | `retail_allotment_probability` / `estimate_retail_allotment` (data_class `estimate`), `expected_listing_value` |
| `assessments.py` | `assess_axes` -> contract `AxisAssessment` per axis, rule version `ax:v1` |
| `context.py` | optional ORM helper: `build_issue_context`, `load_issue_context(session, ipo_id)` |
| `realdata_check.py` | `python -m ipo_intel.analytics.realdata_check` computability over `data/processed` (computed at run time) |

## Conventions
* Money in INR crore. Unit known -> converted; unknown -> absolute amounts None. Unit-cancelling ratios are still computed
  when all inputs share one (even unknown) unit string; mixed units give None.
* Only annual periods (12 months or months unknown) are used; stubs are ignored. `period_index` 0 = latest. Growth/CAGR assume
  consecutive annual periods (the Ghosh data has no period dates, so this is an assumption).
* If revenue from operations is absent, `total_income` is the denominator and the note says so. EBITDA is derived as
  PBT + finance costs + depreciation only when all three exist.
* Valuation: market cap = post-issue shares x price; earnings/net worth are the issuer's pre-issue restated figures.
  PEG uses historical PAT CAGR (not a forecast). Issuer RHP peer sets are flagged as issuer-selected, and cap the valuation axis at adequate.
* Allotment: an approximation, see `allotment.py` docstring. Expected value is listing-open vs issue price, before costs.
* Axes follow `contracts.AxisAssessment`: business_quality (incl. financial quality), valuation, governance_forensics
  (incl. issue structure + red flags), listing_outlook (demand + prediction if given), post_listing_outlook
  (always insufficient_evidence: no post-listing rules exist yet), summary. Labels strong >= 0.67, adequate >= 0.40, else weak;
  too few computable checks -> `insufficient_evidence`.

## Red-flag rules (`rf:v1`)
| Rule | Title | Default severity | Threshold | Rationale |
|---|---|---|---|---|
| `OFS_SHARE_HIGH` | Offer for sale dominates the issue | watch | OFS / (fresh + OFS) > 75% | Proceeds go to existing holders rather than the business; weaker growth-funding case. Severity concern above 90%. |
| `PROMOTER_POST_LOW` | Low promoter holding after the issue | watch | promoter post-issue holding < 35% | Thin promoter skin in the game after listing; also near levels where control and takeover issues arise. |
| `RECEIVABLE_DAYS_UP` | Receivable days rising sharply | watch | receivable days up > 30% from oldest to latest annual period | Revenue recognised faster than cash is collected can signal aggressive recognition or weaker customers. |
| `CFO_EBITDA_LOW_3Y` | Weak cash conversion over three years | concern | sum(CFO)/sum(EBITDA) over 3 latest years < 0.5 | Persistently low cash conversion questions earnings quality. Needs three annual periods. |
| `RPT_REVENUE_HIGH` | High related-party revenue | concern | related-party revenue / revenue > 10% (concern > 25%) | Revenue dependent on group entities is harder to verify and may not be arm's length. |
| `CONTINGENT_LIAB_HIGH` | Contingent liabilities large vs net worth | concern | contingent liabilities / net worth > 50% (severe > 100%) | Potential claims could consume a large share of book equity. |
| `PREIPO_DISCOUNT` | Pre-IPO allotment at deep discount | concern | allotment within 12 months before opening at > 30% below band low | Insiders/favoured investors buying far below the IPO price shortly before listing; raises fairness questions. Compared with band low (conservative). |
| `CFO_NEG_PROFITABLE` | Negative operating cash flow despite profit | concern | latest CFO < 0 and latest PAT > 0 | Reported profits not backed by cash in the latest year. |
| `REVENUE_CONCENTRATION` | Customer concentration | watch | top customer > 25% or top five > 60% of revenue | Loss of a few customers could materially hit revenue. Needs document-extracted shares. |
| `DEBT_REPAYMENT_USE` | Large share of fresh issue repays debt | watch | debt repayment / fresh issue > 50% | Proceeds de-lever the balance sheet rather than fund growth; benefit accrues partly to lenders. |
| `SMALL_FRESH_LARGE_OFS` | Small fresh issue, large exit | watch | fresh <= Rs 100 cr, OFS >= Rs 200 cr and OFS >= 3x fresh | Mainly an exit for existing holders with little new capital for the business. |
| `MARGIN_JUMP` | Sharp margin jump in the latest year | watch | EBITDA or PAT margin up > 8 percentage points year on year | Abrupt improvement just before an IPO can reflect window dressing or one-offs; check notes. |
| `AUDITOR_ISSUE` | Auditor change or qualification | watch | auditor changed (watch) or report qualified (severe) | Auditor exits and qualifications are classic warning signs about reporting quality. Needs document extraction. |
| `LITIGATION_COUNT_HIGH` | High number of litigations | watch | outstanding proceedings > 50 | Large litigation load can imply regulatory/operational friction; count alone is crude. Needs document extraction. |
| `LITIGATION_AMOUNT_HIGH` | Litigation exposure large vs net worth | concern | disclosed litigation amount / net worth > 25% | Exposure could erode book equity if adverse. |
| `LOSS_MAKING` | Loss-making in latest period | info | latest restated PAT < 0 | Valuation on earnings multiples is not meaningful; relies on a growth story. |
| `HIGH_LEVERAGE` | High debt/equity (non-financials) | watch | total borrowings / net worth > 2.0 (skipped for financial sector) | Heavily leveraged balance sheets are fragile to rate and demand shocks. |
| `LOW_INTEREST_COVER` | Thin interest cover | concern | (PBT + finance costs) / finance costs < 1.5 | Little earnings buffer to service debt. |
| `REVENUE_DECLINE` | Revenue declined in latest year | watch | latest revenue growth < 0 | Shrinking top line at IPO time contradicts a growth narrative. |

Thresholds are judgement calls, not fitted to outcomes and not regulatory limits. A flag is a prompt to look closer.
Rules needing document extraction (auditor, litigation, customer concentration, use of proceeds, pre-IPO placements,
contingent liabilities, related-party revenue) are `not_evaluated` until those facts are supplied.

## Not done
No forecasting of earnings, no sector-relative thresholds, no post-listing assessment, no peer financial fetching,
no unit inference from magnitudes, no weighting of axes in the summary.
