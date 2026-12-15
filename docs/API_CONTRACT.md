# API contract (v1): backend `ipo_intel.api.main:app` ↔ frontend

Base URL: `NEXT_PUBLIC_API_BASE` (default `http://localhost:8000`). All routes are under `/api`. JSON only, except the SSE and file routes.

The shared shapes (`PredictionOut`, `GMPView`, `AgentEnvelope`, `Finding`, `Evidence`, `RunEvent`, `AxisAssessment`) are defined exactly in `backend/ipo_intel/contracts.py`.

**Data rules:**
- Simple returns are fractions (`0.12` = +12%).
- Dates are ISO strings.
- Every record that carries a fact includes `data_class` and `source_id`.
- Missing data is `null`, never `0`.

## System
| Method | Path | Response |
|---|---|---|
| GET | `/api/health` | `{status, db: bool, llm_configured: bool, web_research_enabled: bool, models: {orchestrator, analyst, extractor}, version}` |
| GET | `/api/settings` | `{models, efforts, run_budget_usd, monthly_budget_usd, month_to_date_cost_usd, llm_configured, web_research_enabled}` |
| PUT | `/api/settings` | Body: any of `{run_budget_usd, monthly_budget_usd, web_research_enabled}`. **Secrets are never accepted over the API** |
| GET | `/api/sources` | `[{source_id, name, publisher, url, data_class, reliability, license, retrieved_at, published_at, notes, record_count}]` |

## Dashboard
`GET /api/dashboard` returns:
```
{ counts: {historical_ipos, with_listing_outcome, upcoming, documents, research_runs, reports},
  base_rates: {n, share_open_above_issue, median_listing_gain, mean_listing_gain, share_close_below_issue, period},
  model_summary: [{model_id, stage, role, headline_metric, value, baseline_value, gate_passed}],
  pipeline: [IPOSummary]            # status in (drhp_filed, rhp_filed, upcoming, open, closed)
  recent_runs: [RunSummary], recent_reports: [ReportSummary],
  by_year: [{year, n, share_open_above_issue, median_gain}],
  by_sector: [{sector, n, median_gain, share_open_above_issue}],
  data_warnings: [str] }
```

## IPOs
| Method | Path | Notes |
|---|---|---|
| GET | `/api/ipos` | Query: `q, status, year, sector, board, sort (listing_date\|listing_gain\|issue_size), order, page, page_size` → `{items: [IPOSummary], total}` |
| GET | `/api/ipos/{id}` | → `IPODetail` |
| POST | `/api/ipos` | Manual entry of an upcoming IPO → `IPODetail` (data_class `unverified`, source `manual_entry`) |
| PATCH | `/api/ipos/{id}` | Partial update of manual fields |
| POST | `/api/ipos/{id}/subscription` | `{as_of, issue_day, category, times_subscribed, applications?, is_final}` |
| POST | `/api/ipos/{id}/gmp` | `{observed_on, gmp_low, gmp_high?, tracker, timing}` → stored as grade-D unofficial |
| POST | `/api/ipos/{id}/documents` | multipart `file` (PDF) + `doc_type` → `{document_id, n_pages, sections: [SectionOut]}` |
| GET | `/api/ipos/{id}/predictions` | → `{A: PredictionOut, B: PredictionOut\|null, L: PredictionOut\|null}` (stages the data allows) |
| GET | `/api/ipos/{id}/valuation` | → `{metrics, peers: [PeerRow], comparison, assessment: AxisAssessment\|null, missing: [str]}` |
| GET | `/api/ipos/{id}/risk` | → `{flags: [RedFlag], findings: [Finding], run_id\|null}` |
| GET | `/api/ipos/{id}/financials` | → `{lines: [FinancialLineOut], ratios: {metric: {value, formula_ref, period}}, anomalies: [RedFlag]}` |
| GET | `/api/ipos/{id}/analogs` | → `[Analog]` with outcomes |

**IPOSummary:**
`{id, company_name, nse_symbol, board, status, sector, industry, open_date, close_date, listing_date, issue_price, price_band_low, price_band_high, issue_size_cr, ofs_fraction, subscription_total, listing_gain, day1_return, gmp_implied_gain, quality_flags: [str], data_class, source_id}`

**IPODetail:** `IPOSummary` plus
`{company: {id, legal_name, cin, isin, website, description}, lot_size, face_value, fresh_issue_cr, ofs_cr, lead_managers, registrar, prospectus_url, subscription: [SubscriptionOut], listing: [ListingOut], gmp_observations: [GMPObsOut], anchors: [...], documents: [DocumentOut], peers: [PeerRow], assessments: [AxisAssessment], latest_run: RunSummary|null, reports: [ReportSummary], sources: [SourceOut]}`

## Documents
`GET /api/documents/{id}` → `{id, ipo_id, doc_type, title, url, n_pages, sha256, retrieved_at, sections: [{key, title, page_start, page_end}]}`

`GET /api/documents/{id}/pages/{page_no}` → `{page_no, text}`

`GET /api/documents/{id}/file` → the PDF (if stored)

## Research runs (live agent workspace)
| Method | Path | Notes |
|---|---|---|
| POST | `/api/runs` | `{query: str, ipo_id?: int, mode?: "full"\|"code_only", budget_usd?: float}` → `{run_id}`. Starts immediately in a background worker |
| POST | `/api/discover/upcoming` | Starts a discovery run (web research for current/upcoming mainboard IPOs) → `{run_id}`. Returns 409 with reason if LLM not configured |
| GET | `/api/runs` | → `[RunSummary]` |
| GET | `/api/runs/{id}` | → `RunDetail` |
| GET | `/api/runs/{id}/events` | **SSE.** Each message: `id: <event_id>`, `event: <EventType>`, `data: <RunEvent JSON>`. Resumes with the `Last-Event-ID` header or `?after=<id>`. A comment `: ping` every 15 s. Closes after `run.completed`/`run.failed` |
| GET | `/api/runs/{id}/events.json?after=<id>` | Polling fallback → `[RunEvent]` |
| POST | `/api/runs/{id}/cancel` | → `{status}` |

- **RunSummary:** `{id, query, ipo_id, company_name, mode, status, created_at, started_at, finished_at, cost_usd, input_tokens, output_tokens, tasks_total, tasks_done, tasks_failed, report_id}`
- **RunDetail:** `RunSummary` plus `{plan: ResearchPlan|null, planner: "llm"|"rules", tasks: [TaskOut], usage_by_model: {model: {calls, input_tokens, output_tokens, cost_usd}}, budget_usd, error}`
- **TaskOut:** `{id, key, role, task_type, title, objective, depends_on: [key], executor: "code"|"llm", model, status, progress, weight, attempt, started_at, finished_at, error, envelope: AgentEnvelope|null}`

**Progress rules for the UI:**
- Overall progress = Σ weight of finished tasks / Σ weight.
- A task shows "running" only if its status is `running`.
- `stalled` and `blocked` are rendered as such, with the reason in `error`.

## Reports
`GET /api/reports?ipo_id=` → `[ReportSummary {id, run_id, ipo_id, company_name, title, created_at, version}]`

`GET /api/reports/{id}` → `{..., sections: [{key, title, markdown, status}], markdown, html}`

## Models
`GET /api/models/performance` returns:
```
{ models: [{model_id, task, stage, role, trained_at, train_start, train_end, gate: {passed, criteria: [{name, value, threshold, passed}]}, card_markdown}],
  backtests: {stage_A, stage_B, stage_L: {pooled: [...], by_year: [...], by_regime: [...], probabilities: [...], coverage: [...], reliability: [...]}},
  gmp_study: {...},           # contents of gmp_beat.json + v2 calibration results
  data_quality: {...} }
```

`GET /api/history/stats?group_by=year|sector|size_bucket|ofs_bucket|subscription_bucket` → `[{group, n, share_open_above_issue, median_gain, mean_gain, share_close_below_issue}]`
