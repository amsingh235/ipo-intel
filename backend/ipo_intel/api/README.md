# API (module #6)

FastAPI + SSE backend implementing `docs/API_CONTRACT.md`. Research and education only: no trade execution.

Run (from `backend/`): `uvicorn ipo_intel.api.main:app --port 8000`. DB from `IPO_DATABASE_URL` (or settings); CORS from `IPO_CORS_ORIGINS` (comma-separated).
Tests: `python -m pytest tests/test_api*.py -q` (uses DB `ipo_intel_t_api`; drops its tables afterwards).

## Layout
- `main.py` app, CORS, startup `recover_stalled()` (skipped with a warning if the agents module is absent).
- `deps.py` DB session dependency (`get_db_url` is overridable), lazy imports (503 `"<module> not available: <error>"`), runtime-settings file.
- `queries.py` SQL for IPO summaries, base rates and history groups. `schemas.py` response models. `routers/*` one file per area.

## Behaviour notes
- `listing_gain = open/issue_price - 1`; `day1_return = close/issue_price - 1`. Both use the NSE row if it has an open price, else BSE. Null when inputs are missing (never 0).
- `subscription_total` = latest `total` snapshot (final beats non-final). `gmp_implied_gain` = latest GMP mid / (issue price, else band high); GMP is always shown as unofficial, grade D.
- Dashboard `data_warnings` are real gaps: no outcomes, stale latest listing date (>60 days), count of IPOs with quality flags, empty pipeline, no models, LLM not configured.
- `model_summary` reads `model_version.metrics` keys `headline_metric`, `value`, `baseline_value`, `gate.passed` (null if absent).
- Settings PUT persists only `run_budget_usd`, `monthly_budget_usd`, `web_research_enabled` to `data/runtime_settings.json`. Secret-looking keys: 400; other unknown keys: 422.
- SSE: polls `agents.events.events_after` every 0.5 s with a fresh session, honours `Last-Event-ID` (wins) and `?after=`, `: ping` every 15 s, closes after `run.completed`/`run.failed` (nothing after it is sent) or when the run is terminal and drained.
- PATCH only edits IPOs whose source is `manual_entry` (409 otherwise).

## Extensions beyond the contract
`disclaimer` on health/dashboard/report detail; `status` on documents; `anomalies_unavailable_reason` (financials) and `flags_unavailable_reason` (risk); extra `inputs`/`missing` in each financial ratio; `implied_gain` on GMP observations; `GET /api/runs?limit=`.

## Not done / known gaps
- Valuation/risk/financials adapt to analytics classes by introspection (`IssueContext.from_db`, else constructor kwargs it declares); verify against the real analytics module on integration.
- The agent runtime reads `settings()`, not `runtime_settings.json`; the API passes the run-budget override to `start_run` but monthly budget / web-research toggles are advisory until the runtime reads the file.
- No auth, rate limiting or pagination on runs/reports lists (capped lists).
