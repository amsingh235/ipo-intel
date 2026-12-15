# Architecture and implementation audit (2026-12-15)

**Method.** Every claim below was checked by running code, tests or database queries during the audit. Nothing is taken from builder reports. "Fixed during audit" means the change is committed with a test, or was verified live against the API.

## 1. Requirements vs. what exists

| Requirement (original brief) | Status | Evidence |
|---|---|---|
| Historical IPO DB, ≥10 years | **Partial.** 418 mainboard IPOs, 2009–2023 (15 years) | Postgres `ipo` table. Source: third-party academic dataset (grade C), not an official feed |
| Survivorship-free | **Not verified.** See §3 | Cross-check found 5 IPOs missing |
| 2024–2026 coverage | **Missing.** 26 listings (Oct–Nov 2026) plus 39 GMP-only 2024 rows | Needs the licensed feed (D1) |
| Deep company intelligence / forensic DRHP-RHP with page citations | **Not working end to end.** Documents module is partial (no `service.py`); upload returns 503 | §7 |
| Market regime analysis | **Partial.** Rule-based classifier, tested out of sample (conditioning **not** adopted: it failed its gate). Not available for live IPOs (no market feed) | `ml/regime.py`, `ml_v2.json → stage_B.regime` |
| Listing-gain prediction with intervals and probabilities | **Done** for Stages A/B/L | §4 |
| 1M/3M/6M/12M returns | **Not implemented.** No post-listing price data | Requires a licensed EOD price source |
| Classification labels | **Partial.** Threshold probabilities; rule-based axis assessments (analytics) | Not yet produced by a research run (runtime missing) |
| Walk-forward, no leakage, SHAP, calibration, baselines | **Done** | §4 |
| Opus orchestrator + 10 delegated agents | **Not working.** Catalogue, client, task bodies and prompts exist; planner, executor and runtime are missing | §5 |
| Live agent workspace showing only real execution | **UI ready, backend missing.** `POST /api/runs` returns 503 | §6 |
| 13-section institutional UI | **Built**, and renders real DB and model output | §9, screenshots |
| 16-section research report | **Not working** (synthesis missing) | §5 |
| Source registry with data classes | **Done** | `source` table, provenance chips on every number |
| No fabricated data / no fake progress | **Holds** in all code that exists | §2, §6 |

## 2. Implemented vs. placeholder

- Scanned for `mock`, `fake`, `dummy`, `demo`, `placeholder`, `sample data`, `TODO`, `NotImplementedError`, `Math.random` and stray timers.
  - Backend matches are only:
    - docstrings for test-only fake transports;
    - an upstream-placeholder filter (`TBD`/`NA` → None);
    - a "[●] placeholder is not emitted" rule in offer-term extraction.
  - Frontend matches are only HTML input `placeholder=` hints.
- Frontend timers:
  - a 5 s clock that updates the "seconds since last real event" labels;
  - SSE polling fallback;
  - debounce.

  None of them advances progress. Progress is Σ weight of finished tasks ÷ Σ weight, from the API.
- **Missing features are reported honestly.** They return HTTP 503 with the missing module named, so nothing is shown as if it worked.

## 3. Historical dataset

| Check | Result |
|---|---|
| Rows | 418 mainboard IPOs, close years 2009–2023. Per year: 20, 56, 31, 9, 3, 5, 21, 26, 38, 24, 15, 14, 62, 37, 57 |
| Listing open price | 100% present |
| OFS split | ~0% before 2016; 33–66% for 2016–2019; ≥89% from 2020 |
| Final subscription | 100% total. **Category-wise final missing for almost all** (day-wise stops at day 2 for 413/418) |
| Financials | Revenue missing 92, PAT missing 91; units unknown (ratios with cancelling units only) |
| Completeness cross-check (GMP tracker list, Oct-2020→2023, 169 IPOs) | 151 linked automatically; +6 linked after the audit fix; **5 absent from the dataset**: CAMS (likely BSE-only), Zomato, Sula Vineyards, DCX Systems, Protean eGov. About 3% missing in the period checked, so the dataset is **not survivorship-free** |
| Suspect rows | 28 rows with open = issue price exactly; 4 OHLC inconsistencies; 6 NSE/BSE close divergences >5% |
| Source reliability | Academic compilation (CC BY-NC-SA, **non-commercial**), grade C. GMP from a single tracker, grade D. No official exchange data yet |
| Withdrawn / undersubscribed issues | Absent (they never listed). Listing-gain models are conditional on listing |

## 4. ML pipeline

**Leakage checks:**

| Item | Result |
|---|---|
| Outer split | Train only on IPOs *listed* before the earliest cut-off of the test year (test `test_m1`) |
| Calibration residuals | Only from IPOs listed before the cut-off. Test `test_online_cpd_uses_only_previously_listed_ipos` poisons later rows; the intervals do not change |
| Market features | Upstream documentation: "day/week/month previous to the Close Date". Stage A drops daily and weekly (inside the subscription window) and monthly when the window straddles a month |
| Peer-IPO momentum | Uses listings before the cut-off only |
| GMP | Never a model feature. Stage L anchors on it. The 2026 holdout (26 rows, dated quotes) was never used for fitting |
| Hyper-parameters | Fixed a priori; no tuning on test folds |
| Selection on test data | Gates were written before results. **One exception is disclosed:** the trailing-5-year base-rate window was chosen after comparing 2 options on 2015–2023 (CRPS skill 0.033, CI 0.009–0.053) |
| Residual risk | Historical GMP has no timestamps. If the tracker updated quotes after listing, GMP accuracy would be inflated. The 2026 holdout with dated pre-listing quotes is *more* accurate (MAE 6.7% vs 9.3%), so there is no sign of this, but it cannot be ruled out |

**Calibration (online walk-forward 2015–2023, 294 IPOs):**

| Stage | 50% band | 80% band | 90% band | Brier skill, gain > 0 (vs base rates) | Verdict |
|---|---|---|---|---|---|
| A, ML model | 0.33 | 0.69 | 0.86 | −0.11 (CI −0.18, −0.04) | **Fails gate.** Base rates only, no point forecast |
| B, served | **0.43** | 0.78 | 0.91 | 0.25 (CI 0.16, 0.33) | Passes. The centre is too narrow (50% band under-covers). Weak years: 2018 0.67, 2020 0.50 (n = 14) |
| L, GMP-anchored (2022–24, n = 135) | 0.66 | 0.86 | 0.96 | 0.33 (CI 0.21, 0.44) | Passes. Slightly too wide. 2026 holdout coverage 0.83 (n = 12) |

**Further findings:**
- Stage B point accuracy is **not** significantly better than subscription-only OLS: MAE gain 0.1 pp, CI (−0.5, +0.7). The skill is the subscription number.
- The GMP error-correction challenger failed its gate. At listing eve, GMP beats Stage B on the same 91 IPOs: Brier 0.089 vs 0.133, CI excludes 0.

## 5. Orchestrator and agents

The runtime builder stopped at a usage limit. It was resumed after this audit.

| Component | State at audit |
|---|---|
| Present and importable | `client.py` (Claude client, cost accounting, budget, retries), `catalogue.py` (typed task catalogue, acyclic check), `tasks_code.py` (deterministic tasks calling analytics/ML/DB), `tasks_llm.py` (structured-output worker tasks, prompt caching), `tools.py` (read-only tools; untrusted-text wrapping), `events.py`, prompts |
| Missing | `planner.py`, `executor.py` (DAG, heartbeats, stall watchdog, budget cut, cancellation), `runtime.py` (`start_run`/`cancel_run`/`recover_stalled`), `verify.py`, `synthesis.py`, `discovery.py`, tests |
| Can agents execute independent tasks and communicate through the runtime? | **No, not yet.** No executor exists, so no task has ever run. **No `ANTHROPIC_API_KEY` exists in this environment, so LLM execution can only be verified with an injected fake client. A real Claude run needs your key (D3).** |
| Unreviewed-code check | No outbound calls besides the SDK. The key is never read or logged. Document and web text is wrapped as untrusted data, and prompts tell the model not to follow embedded instructions |

### 5a. Resolution (after the audit)
- **The runtime is complete:**
  - planner: LLM, with a deterministic rules fallback;
  - DAG executor: heartbeats, stall watchdog, budget cut-off, cancellation, skip-on-failed-dependency;
  - `runtime.py`, `verify.py` (quote match plus recompute), `synthesis.py` (16 sections), discovery;
  - **external-worker mode**: a Claude Code session on the user's own account does the LLM tasks through `python -m ipo_intel.agents.external`, so no API key is needed.
- **Tests:** 29 runtime tests; 180 backend tests in total.
- **Integrator end-to-end check on the product DB, Dreamfolks Services (2022, real RHP text, 347 pages):**
  - 13 code tasks succeeded with real outputs:
    - offer terms: 15 quote-matched facts; price band ₹308–326, lot 46 and face value ₹2 match the record;
    - forecasts: A (base rates), B, L;
    - red flags: OFS share;
    - plus GMP view, allotment EV and axis ratings.
  - The financial-table tasks were `skipped` with the reason: no table was parsed and the dataset has no lines for this issue.
  - I then acted as the external worker on `drhp_objects`: 6 findings, **7/7 quotes matched verbatim**, recorded with executor `claude-code-session`.
  - The other LLM tasks were failed with an explicit reason. `finish` assembled a 16-section report whose section statuses (complete / partial / not_run) match what actually ran.
- **Integrator fixes:**
  - External workers get a 15-minute stall window (`external_stall_seconds`). Before, 90 s risked discarding real work.
  - The API accepts `mode="external"`.
  - A `blocked` run is terminal for SSE.
  - Viewing an external run sweeps its stalled tasks.

## 6. Live progress events
- **Transport — verified.** SSE reads the append-only `agent_event` table, with `Last-Event-ID` resume, ping, and close on `run.completed` / `run.failed`. 36 API tests insert real rows and read the stream.
- **No event producer exists yet** (executor missing), so the workspace cannot show a run today. Nothing is simulated in its place.

## 7. Document intelligence

| Component | State at audit |
|---|---|
| Present | ICDR section segmenter (TOC + heading scan + ordering), offer-term regex extraction with page + quote, quote verifier (exact / normalised / fuzzy), BM25 page search |
| Missing | `service.py` (the interface the API and agents call: `ingest_pdf`, `segment`, `search`, `verify_quote`, `extract_*`), real-document validation, tests |
| Upload path | `POST /api/ipos/{id}/documents` returns 503. **There was no upload control in the UI (fixed during audit).** |

### 7a. Resolution (after the audit)
- **`service.py` is complete (the BUILD_PLAN §4.1 interface). 17 tests.**
- **Measured by the builder on 207 real offer documents:**
  - Section detection: risk factors 206, objects 206, restated financials 207, basis of offer price 207.
  - Offer terms against dataset ground truth (158 documents):

    | Field | Present | Extracted | Correct |
    |---|---|---|---|
    | Price band | 157 | 83 | 81 |
    | Lot size | 158 | 58 | 58 |
    | Face value | 158 | 155 | 154 |
    | Offer size | 158 | 54 | 50 |

    Precision is high. Recall is low wherever the document prints `[●]`, and those values correctly stay null.
- **Integrator re-test through the API:** a real 2022 RHP, rebuilt as a PDF with every character kept (test-only).
  - Upload: 201. Pages stored: 401.
  - Sections found: risk factors p27–63, objects p85–100, basis of price p101–103, restated financials p217–271.
  - Upload now also runs the deterministic extraction and reports how many facts were quote-matched.
- **Defect found by the integrator.** The registrar was mis-assigned to a lead manager, because two-column cover tables interleave in text extraction. Quote matching cannot catch this: the text exists, it is just the wrong field.
  - Fix: anchor on the SEBI registration number (`INR…` = Registrar to an Issue, `INM…` = merchant banker), and never accept a lead-manager name as the registrar.
  - Results on 413 open-dataset documents:

    | Measure | Before the fix | After the fix |
    |---|---|---|
    | Registrar extracted | 392 | 395 |
    | Known registrar firm | 329 | **362** |
    | Identical to a lead manager | **35** | **0** |
- **Still open:**
  - Financial-table extraction from PDFs yielded 0 lines in the integrator test (layout-dependent). Real SEBI PDFs have not been tested in this environment.
  - No OCR, so scanned PDFs return `failed:no_text_layer`.

## 8. Integrations and tests
- **Tests at audit:** 133 passed, 0 failed (M1 18, analytics 42, API 36, ingest 25, ML 12). There are no tests for agents or documents, because their modules were incomplete.

**Integration bugs found and fixed during the audit:**

| Bug | Fix |
|---|---|
| "Add upcoming IPO" form always failed (HTTP 422: the UI sent `status`, which the server derives) | Form fixed. Status is shown as automatic |
| Manual entries never derived the OFS share, so Stage B treated OFS as unknown for every live IPO | `derive_ofs_fraction` added (never guesses), with a test |
| No UI to upload an RHP, enter subscription snapshots or enter GMP quotes, so the "study an upcoming IPO" workflow existed only as raw API calls | "Add data" tab added on the company page |
| "Research this IPO" link did not pass the IPO | Fixed |
| 2026 listings showed no listing gain (exchange stored as `NSE/BSE`) | Fixed |
| Dashboard base rates mixed in 13 SME listings | Mainboard only now |
| 6 GMP rows unlinked because trackers use brand names | Strict third matching tier added: date ±3 days, price ±2%, name prefix; unique match or nothing |
| GMP quotes could not carry their reference price | API accepts `issue_price_ref` |
| API risk/peer routes built analytics inputs by introspection | Now use `analytics.context` |

**Open:**
- `TaskOut` has no heartbeat timestamp; the UI approximates from events.
- `docker-compose.yml` is untested (no Docker daemon here).

## 9. Dashboard data
- Verified live: every dashboard figure (counts, base rates, model gates, year and sector charts) matches SQL on the product DB and `ml_v2.json`. There are no literals in the frontend.
- With the backend down, pages show "backend unreachable" and no numbers (screenshots).

## 10. Prioritised issues before deployment
| # | Priority | Issue | Plan |
|---|---|---|---|
| 1 | **P0** | Agent runtime missing (no runs, no live workspace, no reports) | Builder resumed. Acceptance: a real code-only run on Dreamfolks with LLM tasks honestly `blocked` |
| 2 | **P0** | Documents `service.py` missing (no RHP ingestion or citations) | Builder resumed. Acceptance: hit rates on ≥30 real RHP texts plus a real PDF round trip |
| 3 | **P0** | Work exists only in this ephemeral container (local git) | **You:** provide a GitHub repo (D10) |
| 4 | **P0** | No Claude API key, so LLM agents cannot be verified for real | **You:** Console key in the API's environment (D3); then a live run on one IPO |
| 5 | P1 | Historical data is third-party, non-commercial licence, has gaps, ends 2023 | Licensed feed (D1) → `scripts/load_db.py --vendor` → retrain |
| 6 | P1 | Stage B 50% band under-covers (0.43) | Candidate fix: recency-weighted calibration (ablation 0.46/0.79/0.91). Adopt only after a forward check on new data |
| 7 | P1 | Category-wise final subscription absent in history | Licensed data; then add QIB/NII/retail finals to Stage B |
| 8 | P2 | No post-listing prices, so no 1M–12M returns | Licensed EOD prices |
| 9 | P2 | Regime is unavailable for live IPOs | Licensed index feed |
| 10 | P2 | Docker path untested; no frontend automated tests | Test where a Docker daemon exists; add Playwright smoke tests |
| 11 | P2 | Analytics rules needing document facts (litigation, auditor, customer concentration, pre-IPO placements) never fire | Wire after #2 |
