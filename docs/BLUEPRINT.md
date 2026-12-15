# Indian IPO Intelligence Platform: Strategic Blueprint (v0.2)

*Status: M0 (blueprint) and M1 (data and methodology feasibility) are done. M1 evidence is cited inline as **[M1]**. Full results are in `docs/M1_REPORT.md`.*

---

## 1. Product vision

**An auditable research terminal for India's primary market. It answers three separate questions, and it never merges them into one number:**

| Axis | Question | Horizon | What drives it | How it is answered |
|---|---|---|---|---|
| **Business quality** | Is this a good business? | Years | Economics, moat, cash conversion, governance | Forensic reading of DRHP/RHP plus financial analysis (code-computed) |
| **Valuation** | Is the price justified? | Years | Price vs. peers, growth and returns | Multiples vs. the RHP's own peer set and sector history (code-computed) |
| **Listing outlook** | What happens on listing day? | Days | Demand, allocation mechanics, market mood | Calibrated probability *distribution*, staged by information cut-off |
| **Post-listing outlook** | Will it beat its benchmark? | 1M–12M | Mostly market and sector, then fundamentals | Base rates from historical analogues; model only where it beats them |

A highly subscribed IPO can still be expensive. A great business can list flat. The product makes those tensions visible instead of hiding them behind a single verdict.

**Who it is for:** serious individual investors, research analysts, educators. **What it is not:** an execution platform, a tipster, or a guaranteed-return machine.

**Design principle.** The platform shows every number with:
- where it came from (data class plus source plus page);
- when it was knowable (point-in-time);
- how uncertain it is.

Any number missing one of these is marked rather than hidden.

---

## 2. Critical assessment of the idea (where I'm pushing back)

**2.1 Listing gains cannot be predicted before subscription. They are moderately predictable after it, and a free market signal already does better.** [M1]

- **Before subscription opens** (issue structure, financial ratios, market context): in 2015–2023 walk-forward tests, every model and ensemble lost to "predict the historical average" on mean absolute error (MAE).
  - Ensemble MAE: 24.2% vs. 23.3% for the baseline.
  - Best out-of-sample R²: 0.03.
  - Rank correlation: 0.06.
  - Brier skill: −0.10.
- **After subscription closes:** rank correlation 0.78, out-of-sample R² 0.55, Brier skill 0.33 to 0.60 depending on threshold.
  - Still, a one-variable model on log(total subscription) captures about 90% of the improvement over the historical mean (MAE 15.4% vs. 14.6%).
- **On the same 151 IPOs, the grey-market premium (GMP) alone beat the post-subscription model:** MAE 10.5% vs. 16.9%, rank correlation 0.87 vs. 0.78.

**Implication.** The "predicted listing gain" headline is the least differentiated part of the product. The real value is elsewhere:
- (a) honest uncertainty and calibration;
- (b) allotment-adjusted expected value (2.3);
- (c) the fundamental, valuation and forensic axes, where GMP says nothing.

The pre-subscription screen shows *base rates for comparable IPOs*, not a point forecast. Before we give up on pre-subscription prediction, two inputs M1 lacked must be tested: valuation premium vs. peers and anchor-book quality (M6).

**2.2 Predicting 1-, 3-, 6- and 12-month returns per IPO is mostly noise. Frame it as a test against base rates.**
- Roughly 600–700 mainboard IPOs since 2010, heavily clustered in hot windows (2010, 2017, 2021, 2024). The effective sample is much smaller than the row count.
- Returns over overlapping windows are cross-correlated.
- A point forecast ("+14% in 6 months") would be false precision. Instead:
  - publish P(beat Nifty 500 over horizon h), scored by Brier skill vs. the base rate;
  - show the distribution of outcomes for historical analogues;
  - if Brier skill ≤ 0 out of sample, the UI shows base rates only and says so.
- The "do IPOs outperform?" question needs calendar-time portfolio tests with event-time BHARs as robustness. Per-IPO regression standard errors are badly overstated otherwise.

**2.3 The average listing gain overstates what an applicant earns.**
- When an IPO is oversubscribed, retail allotment is a lottery for one lot. The hottest issues (largest gains) give the lowest allotment odds, and weak issues get you full allotment.
- This is Rock's (1986) winner's curse, and Indian allocation rules make it mechanical.
- The platform should compute **expected value per application** = P(allotment) × E[gain] − opportunity cost of blocked funds.
- This needs category-wise final subscription and registrar basis-of-allotment documents. It is a genuinely differentiated, decision-useful metric that nobody shows well.

**2.4 "Ten agents" is an org chart, not an architecture.**
- About half the listed agents should be deterministic code: historical retrieval, ratio computation, valuation maths, ML prediction.
- LLMs should do what only they can:
  - read 400–700-page offer documents;
  - judge qualitative risk;
  - reconcile conflicting evidence;
  - write.
- Free-form agent swarms are non-reproducible, expensive and hard to audit.
- Design (§7): a **code-defined task graph** that Opus *plans within* (choosing, parametrising and re-prioritising tasks from a typed catalogue), plus LLM workers for reading and judgement and deterministic verifiers. The live view stays honest because every node is a real, persisted task.

**2.5 One label ("Strong potential … Avoid") conflates things you asked me to keep separate.**
- Each axis gets its own rating, produced by a versioned rule table.
- The 5-level summary is derived from the axes by an explicit rule and labelled as such. For example, "Strong potential" requires business quality ≥ B, valuation not "Expensive", no governance red flag, and a listing outlook with P(gain>0) ≥ 0.7.
- Labels are back-tested: realised outcomes must be monotonic across labels, or the label is withdrawn.

**2.6 Data is the binding constraint, not models.** See §13. M1 used a third-party academic dataset because direct fetching from NSE's site API and Yahoo's unofficial endpoints was blocked in this environment, and both are grey under their terms for automated use anyway. A production-grade historical database needs either licensed data or a deliberate, terms-respecting official-source pipeline. **Decision D1.**

**2.7 Regulatory exposure (needs legal advice before anything is shown to other people).**
- For personal research, this is a tool.
- Once labels like "Avoid" or "Strong potential" are distributed to others, it is very likely "research"/"recommendation" under the **SEBI (Research Analysts) Regulations, 2014 (as amended)**. That brings registration, disclosure and record-keeping obligations, including around past-performance claims and the use of AI tools.
- **Decision D2.**

**2.8 "Use my own Claude account."**
- A claude.ai Pro/Max subscription does not authorise an application's API calls.
- The platform needs a Claude Console (API) organisation with its own billing: `ant auth login` for local development, or an API key stored in a secrets manager in deployment.
- Rough cost of a deep research run: §10.4. **Decision D3.**

---

## 3. Assumptions to validate

| # | Assumption | Status / how to test | Milestone |
|---|---|---|---|
| A1 | A complete official list of mainboard IPOs 2010–2026 (dates, prices, listing prices) can be obtained legally | Unverified. M1 dataset has 418 IPOs, ends 2023; completeness unknown | M2 (D1) |
| A2 | Subscription demand dominates listing outcome | **Confirmed for total subscription** [M1]: SHAP of log(final subscription) is 8× the next feature. QIB-final not testable yet (missing upstream) | M1 ✔ / M6 |
| A3 | Pre-subscription features predict listing gains | **Rejected on M1 features** (Brier skill ≤ 0). Re-test with valuation premium and anchor book | M6 |
| A4 | GMP carries information beyond subscription | **Supported** [M1]: GMP beats our post-subscription model head-to-head. Point-in-time quote not known | M1 ✔ (policy D5) |
| A5 | Post-listing excess returns are predictable beyond base rates | Untested: needs survivorship-free prices | M6 |
| A6 | RHP financials and key facts can be extracted at ≥98% field accuracy with page citations | Test on a 30-RHP hand-verified gold set | M4 |
| A7 | ~600 IPOs are enough for tree ensembles | Partly [M1]: trees ≈ ridge ≈ 1-variable OLS; equal-weight averaging beat inner-validation selection. Prefer simple models, no stacking | M1 ✔ |
| A8 | A deep research run costs ≤ US$10 and finishes in ≤ 15 minutes | Measure in M5 with real RHPs | M5 |
| A9 | Free price sources cover delisted/renamed stocks | Expected false; plan for licensed data or a delisting table | M2 |
| A10 | Users want a verdict more than evidence | Product test with 3–5 target users on the M5 build | M5 |

---

## 4. Research methodology

### 4.1 Universe
- **Mainboard only for v1.** SME IPOs are a different market: thin float, a history of price manipulation, and structurally different rules after the 2025 SME framework changes. They become a separate universe and model later (D4).
- Include *every* issue that opened: listed, withdrawn, lapsed or undersubscribed.
- Track companies after listing through renames, mergers and delisting. Delisted stocks get terminal returns, not dropped rows (no survivorship).

### 4.2 Information cut-offs (the backbone of point-in-time correctness)

| Stage | Cut-off | Newly available information |
|---|---|---|
| 0 | DRHP filed | Business, restated financials, risks, objects, promoters, litigation |
| A | Price band / RHP | Price band → valuation multiples; final issue size; peer table in "Basis for Issue Price" |
| A+ | Anchor allocation (day before open) | Anchor investors, quality and concentration |
| B | Subscription close | Final category-wise subscription (QIB, bNII, sNII, retail, employee) |
| L | Listing (T+3 since Dec 2023) | Listing price, day-1 path |
| P | Post-listing | Lock-in expiries (anchor 30/90 days, pre-IPO investors), first results, index inclusion |

Every feature row stores `available_at`. Every prediction stores its stage and cut-off. A test suite enforces that no feature has `available_at` ≥ cut-off (M1 has the first such tests).

### 4.3 Outcome definitions
- **Listing gain** = listing price (pre-open discovered price) / issue price − 1. Day-1 close return is reported separately.
- **Allottee return**, from the issue price, and **after-market return**, from the listing-day close. These answer different investor questions and are both reported at 1W/1M/3M/6M/12M/24M.
- **Abnormal return:**
  - BHAR vs. Nifty 500 (primary) and vs. the sector index;
  - plus a size-matched benchmark for small caps;
  - calendar-time portfolio alphas for aggregate claims.
- **Risk:** maximum drawdown from listing, realised volatility, and time below issue price.
- **Allotment-adjusted EV per application** (2.3).

### 4.4 Classification dimensions
- Sector; issue size bucket; age and profitability stage; fresh vs. OFS share; PE/VC-backed vs. promoter-led.
- Valuation premium bucket; anchor quality; subscription pattern (QIB-led vs. retail-led).
- Market regime (§4.6).
- Structural-break flags:
  - 2012 special pre-open listing session;
  - 2022 NII split into bNII/sNII and new anchor lock-in rules;
  - 2023 T+3 listing;
  - 2025 SME rules.

### 4.5 Hypothesis-testing protocol
Every "pattern" the platform asserts (e.g. "OFS-heavy IPOs underperform") is a pre-registered test with:
- effect size;
- bootstrap or calendar-time CI;
- year-by-year stability;
- a multiple-comparisons correction when many patterns are screened.

Correlation claims are labelled as such. The first test is done [M1, §M1 report 2]:
- 69% (95% CI 65–73%) of IPOs opened above issue price, but the median gain was only 4.9% (CI 4.0–7.0%).
- 32% closed listing day below issue price.
- "Most IPOs are profitable" is true only at listing and only for the median investor *who got allotment*. The long-run version is untested.

### 4.6 Market regime classifier
- **Inputs** (all point-in-time):
  - Nifty 50/500 and mid/small-cap trends (20/60/120-day);
  - India VIX level and percentile;
  - FII/DII net flows;
  - repo rate and the direction of its last change;
  - primary-market heat: count, mean listing gain and subscription of the last 90 days' IPOs;
  - pipeline size.
- **Method:** start with transparent rules (trend × volatility × IPO-heat → 6 regimes), then compare with a Gaussian-mixture/HMM.
- **Acceptance test:** keep a regime model only if conditioning on it improves out-of-sample calibration.
- M1 note: the naïve "recent IPO momentum" predictor was the *worst* baseline. Hot windows do not mean the next IPO will list higher.

---

## 5. Historical dataset schema

The full DDL is in `db/schema.sql` (PostgreSQL 16 + pgvector; it parses cleanly). Main entity groups:

| Group | Tables | Notes |
|---|---|---|
| Provenance | `source` | Registry: publisher, URL, licence, retrieval/publication time, SHA-256, reliability A–D, data class |
| Entities | `company`, `instrument`, `symbol_history`, `corporate_action`, `delisting_event` | Symbol history and delistings are what make returns survivorship-free |
| Issue | `ipo`, `ipo_offer_category`, `anchor_allocation`, `subscription_snapshot` | Subscription stored as time-stamped snapshots, not just finals |
| Outcomes | `listing_outcome`, `price_daily` | Equities and indices in one price table |
| Documents | `document`, `document_page`, `document_chunk` (embedding), `extracted_fact`, `financial_line` | Every fact: page + quote + extraction method + verification status |
| Analysis | `peer_mapping`, `valuation_snapshot`, `news_item`, `macro_series` (vintages), `market_regime` | `valuation_snapshot` records formula version and inputs |
| Runs | `research_run`, `agent_task`, `agent_event`, `llm_call`, `report` | The live UI renders from `agent_event` only |
| Models | `model_version`, `prediction`, `assessment` | Predictions immutable; `evidence_status = insufficient` is first-class |

Six data classes: `official | third_party | derived | ai_interpretation | estimate | unverified`. Reliability A–D. Unit and period length (stub periods!) are stored with every financial line.

---

## 6. ML prediction strategy and validation

### 6.1 Tasks and models

| Task | Target | Stages | Model family (start) | Promote only if… |
|---|---|---|---|---|
| A. Listing | log(listing price / issue) | 0, A, A+, B | Equal-weight ensemble of ridge + RF + ExtraTrees + CatBoost/LightGBM | Beats best baseline on MAE **and** Brier skill > 0 in walk-forward |
| A-prob | P(gain > 0, 10, 20, 30%), P(loss) | same | Conformal predictive distribution around the ensemble (monotone by construction) | ECE < 0.08, interval coverage within ±5pp of nominal |
| B. Post-listing | BHAR vs. Nifty 500 at 1/3/6/12M | L, P | Logistic / regularised models on P(BHAR > 0); analogue distributions | Brier skill > 0 out of sample, else show base rates |
| C. Labels | 5-level summary | Derived | Rule table over the axes | Realised outcomes monotone across labels |

**Why these choices [M1]:**
- Tree ensembles, ridge and a one-variable OLS landed within 1pp MAE of each other.
- Inner-validation "top-3 selection" was no better than averaging everything.
- With ~400–700 events, stacking and neural networks would mostly fit noise. Neural networks are out unless text embeddings of the RHP earn their keep in a pre-registered test.
- GMP: kept outside the core model, shown separately as an *unofficial* comparator, and evaluated (D5).

### 6.2 Validation protocol (implemented in M1: `backend/ipo_intel/ml/walkforward.py`)
- **Walk-forward:** expanding window by year; test year Y uses only IPOs that *listed* before the earliest cut-off in Y. Leakage is enforced by tests.
- **Inner selection:** model choice and residual collection come from held-out recent years *inside* the training window (≥ 40 IPOs).
- **Models frozen for the test year.** This is pessimistic; production retrains monthly.
- **Baselines** that every model must beat:
  - zero;
  - training mean (climatology);
  - recent-IPO momentum;
  - one-variable subscription OLS (stage B);
  - GMP (where available).
- **Metrics:**
  - MAE and RMSE on the simple-return scale;
  - out-of-sample R² vs. climatology;
  - Spearman;
  - directional accuracy;
  - top-minus-bottom quintile spread;
  - Brier and Brier skill;
  - ECE and reliability tables;
  - empirical interval coverage.
- **Slices:** by year, by regime (hot/cool primary market, VIX), by sector and size, plus sensitivity runs (suspect rows removed; close-price target).
- **Explainability:** SHAP for global and per-IPO explanations, labelled "what the model uses", not "what causes listing gains".
- **Uncertainty:** M1's intervals under-cover (75% vs. 80% nominal). Fix in M6 with a rolling conformal correction or more residual years; coverage is a release gate.
- **Insufficient evidence** fires when any of these holds:
  - more than 30% of the top-10 SHAP features are missing;
  - the 80% interval is wider than 60pp;
  - the IPO is out of distribution (novel sector, or issue size beyond the training range).

---

## 7. Multi-agent architecture

### 7.1 Shape
```
Orchestrator (Claude Opus 5.5)
   │ proposes a typed ResearchPlan (JSON, schema-validated) from a task catalogue
   ▼
DAG executor (Python, Postgres-backed queue) ── writes every state change to agent_event
   ├── code tasks   : retrieval, ratio engine, valuation engine, ML service, historical comps
   ├── LLM tasks    : workers on Sonnet 5.5 / Haiku 5.5 with narrow tools (doc pages, DB queries, web)
   └── verifier tasks: quote-match, recompute, cross-source reconciliation (code), then Opus review
   ▼
Synthesis (Opus 5.5) → report sections → Independent review (Opus 5.5, adversarial prompt) → final report
```

### 7.2 Role → executor mapping

| # | Role | Executor | LLM does | Code does |
|---|---|---|---|---|
| 1 | Chief Orchestrator | **Opus 5.5** (effort high) | Plan, resolve conflicts, synthesise | DAG run, budgets, retries |
| 2 | Historical IPO Researcher | **Code** + Haiku 5.5 | Narrative of analogues | Analogue search, base rates, SQL |
| 3 | Financial Statement Analyst | Haiku 5.5 (extract) + **Sonnet 5.5** (interpret) | Map lines to taxonomy, explain anomalies | Ratios, growth, cash conversion, anomaly rules |
| 4 | DRHP/RHP Forensic Analyst | **Sonnet 5.5** per section, Haiku first pass | Risks, objects, related-party transactions (RPTs), litigation, governance, with page cites | Section segmentation, table parsing |
| 5 | Industry Analyst | Sonnet 5.5 + web search | Total addressable market (TAM), competition, policy. Flags that the RHP industry report is issuer-commissioned | Peer financials |
| 6 | News Analyst | Haiku 5.5 classify + Sonnet 5.5 synthesise | Claim type (fact / reported / opinion / speculation), sentiment | Dedup, timestamps |
| 7 | Valuation Analyst | **Code** + Sonnet 5.5 | Narrative, peer-set critique | Multiples at upper band; premium vs. RHP peer set and sector history |
| 8 | Quant Analyst | **Code** (model service) | Plain-language explanation | Stage-appropriate prediction, SHAP, analogues |
| 9 | Risk Analyst | Sonnet 5.5 + rules | Downside scenarios | Red-flag rule engine (e.g. RPT revenue > 10%, contingent liabilities > net worth, auditor qualifications) |
| 10 | Independent Reviewer | **Opus 5.5** + verifiers | Challenge conclusions, find gaps | Quote match against the source page, recompute every number, contradiction scan |

**Why I'm not using Managed Agents or a free agent swarm here:**
- We need a per-step event stream into our own UI.
- Tools must hit our own database and document store.
- Runs must be replayable, with budgets.
- That is a code-orchestrated workflow on the Messages API with tool use.
- Managed Agents' multi-agent workflows remain an option for the open-ended web-research tasks (industry, news) later.

### 7.3 Agent report envelope (the communication protocol)

```json
{
  "task_id": "run42.t07", "role": "drhp_forensic", "objective": "Assess use of proceeds",
  "executor": {"model": "claude-sonnet-5-5", "effort": "medium"},
  "inputs": {"document_id": 311, "pages": [88, 104]},
  "findings": [{
     "claim": "41% of the fresh issue repays debt owed to a promoter-group NBFC",
     "type": "fact", "data_class": "ai_interpretation",
     "evidence": [{"document_id": 311, "page": 93, "quote": "…repayment of ₹412.6 crore…"}],
     "confidence": 0.8, "materiality": "high"}],
  "calculations": [{"name": "debt_repayment_share", "code_ref": "calc.objects.v1", "inputs": {...}, "result": 0.41}],
  "missing_information": ["Lender-wise breakdown not in RHP"],
  "contradictions": [{"with_task": "run42.t03", "detail": "Debt figure differs from restated BS by ₹18 cr"}],
  "recommendation_to_orchestrator": "Ask financial analyst to reconcile borrowings at 30-Sep",
  "usage": {"input_tokens": 61234, "output_tokens": 2210, "cost_usd": 0.15}
}
```

**Trust rules:**
1. A claim without evidence is dropped or downgraded to `unverified`.
2. Every quote is string-matched against the stored page text by code. A failed match is a hallucination flag shown in the UI.
3. LLMs never produce final numbers. They extract inputs; the ratio and valuation engines compute; the reviewer re-runs the computation.
4. All document and web text is treated as *data*. Workers have no write or outbound tools, which limits prompt injection from documents and news.

### 7.4 Model routing and cost controls
- **Haiku 5.5:**
  - bulk extraction, classification and cleaning;
  - chunks ≤ 100K tokens, which keeps it in the lower price tier.
- **Sonnet 5.5:**
  - section-level analysis;
  - narrative work.
- **Opus 5.5:**
  - plan, conflict resolution, synthesis and review;
  - its effort level is set explicitly, because Opus 5.5 defaults to medium.
- **Cost and latency levers:**
  - **Prompt caching:** the RHP section prefix is shared across questions.
  - **Batches API:** 50% cost for historical back-fills.
  - **Per-run budget:** the executor stops spawning tasks when the budget is hit and records why.
- **Rough estimate for one deep run on a 500-page RHP:** US$3–8 and 8–15 minutes. To be measured in M5.

---

## 8. Live execution workflow

1. `POST /runs {company}` creates a `research_run`, emits `run.created` and resolves the company to an `ipo`.
2. Opus proposes a plan (`plan.proposed`, with the DAG of typed tasks). The executor validates it against the catalogue; invalid nodes are rejected and shown as such.
3. Tasks run when their dependencies finish. Each emits a stream of events:
   - status changes: `task.queued`, `task.started`, `task.completed | failed | stalled`;
   - progress: `task.progress` (real units, e.g. "page 140/512");
   - data: `source.fetched`, `fact.extracted`, `finding.emitted`;
   - problems: `warning`;
   - cost: `llm.call` (model, tokens, cache hits, cost, latency).
4. Verifiers and the reviewer emit `review.challenge` and `review.resolved`. Unresolved challenges appear in the final report.
5. `report.section_ready` streams sections as they finish. `run.completed` carries total cost and time.

**Mechanics:**
- **Transport:** SSE (`GET /runs/{id}/events`, resumable with `Last-Event-ID`) backed by the append-only `agent_event` table plus Postgres `LISTEN/NOTIFY`.
- **Progress %** = completed task weight / planned task weight. It is never time-based.
- **Heartbeats come only from live workers.** A task with no heartbeat for 60 s is marked `stalled`, never shown as "working".
- Every event links to its artefacts (page image, extracted table, LLM transcript), so any card in the UI can be expanded to the raw evidence.

---

## 9. UI/UX information architecture

**Navigation.** Your 13 items grouped so the nav stays scannable:
- **Home:** Overview Dashboard.
- **Research:** Research New IPO, Live Agent Workspace, Company Intelligence, Research Reports.
- **Markets:** IPO Pipeline (upcoming/current), Historical IPO Database.
- **Analytics:** Prediction Centre, Peer Comparison, Valuation Lab, Risk Intelligence.
- **System:** Model Performance, Data Sources, Settings.

**Research workspace tabs.** Overview · Business · Financials · DRHP/RHP · Valuation · Industry · News · Historical Comparables · Predictions · Risk · Final Verdict.
- The *Final Verdict* tab shows the four axis ratings first and the derived summary label last.

**Interaction principles:**
- **Provenance chip on every number:** Official / Third-party / Derived / AI / Estimate / Unverified. Click it to open the evidence drawer (source, page image, quote, retrieved/available dates).
- **Uncertainty first:**
  - predictions render as distributions (fan chart and histogram with the 80% band), never a lone number;
  - pre-subscription screens show base rates and say why there is no point forecast.
- **Live workspace:**
  - execution graph (nodes = tasks; colour = state; edge = dependency);
  - side panel per agent with current task, sources, findings, tokens and cost;
  - a timeline of events;
  - failures are loud.
- **Model Performance:** walk-forward tables, reliability diagrams, coverage, baseline comparisons, by year and regime. It is generated from the same artefacts as the backtest, so the two cannot drift apart.
- **Visual language:**
  - dense, terminal-like layout with tabular numerals;
  - dark and light themes;
  - colour reserved for meaning (state, gain/loss, data class);
  - keyboard-first command palette.

---

## 10. Recommended technology stack

| Layer | Choice | Why |
|---|---|---|
| Frontend | Next.js (App Router) + TypeScript + Tailwind + shadcn/ui; TanStack Table; ECharts for financial charts; React Flow for the execution graph | Mature, fast tables/charts, first-class streaming |
| API | FastAPI (Python 3.12+) with SSE | Same language as the ML and document stack; typed with Pydantic |
| Workers | Postgres-backed job queue (`SKIP LOCKED`, e.g. Procrastinate) | One less moving part than Redis/Celery for v1. Redis only if we need it |
| Database | PostgreSQL 16 + pgvector | Relational truth + vector search in one place |
| Analytics | Parquet + DuckDB for research datasets and training | Reproducible snapshots; fast; already used in M1 |
| Objects | S3-compatible storage (MinIO locally; R2/S3 in production) | Prospectus PDFs, page images, model artefacts |
| ML | scikit-learn, LightGBM, XGBoost, CatBoost, SHAP; conformal intervals (own code, M1) | Validated in M1 |
| Documents | PyMuPDF (text + page map), pdfplumber/camelot (tables), Claude PDF input for hard table pages, OCR fallback only | Most RHPs are digital PDFs |
| LLM | Anthropic Python SDK on the Messages API: Opus 5.5 / Sonnet 5.5 / Haiku 5.5; structured outputs; prompt caching; Batches | §7.4 |
| Ops | Docker Compose → managed hosting; OpenTelemetry + structured logs; Sentry; pytest + Playwright | Standard; nothing exotic |

### 10.4 Running costs (indicative)
- **LLM:** US$3–8 per deep run (to be measured); historical back-fill via Batches at half price.
- **Hosting:** a small VM plus managed Postgres, roughly US$30–80/month for single-user use.
- **Data licences:** the big unknown (D1).

---

## 11. Phased roadmap (each milestone ships something you can open and inspect)

| M | Phase | Deliverable | Exit criteria |
|---|---|---|---|
| **M0** ✔ | Discovery | This blueprint | You approve D1–D10 |
| **M1** ✔ | Methodology feasibility | Ingestion, validation, leakage-tested walk-forward, honest results (`docs/M1_REPORT.md`) | Done: results reproducible with one command |
| **M2** | Data foundation | Postgres + official/licensed mainboard master list 2010–2026; price history with corporate actions and delistings; indices; final category subscription; source registry; DQ report | ≥ 98% reconciliation vs. exchange master list; zero untracked delistings |
| **M3** | Platform shell | Next.js app: design system, Overview, Historical IPO Database, Model Performance on real data; FastAPI read API | Runs locally with `docker compose up`; pages show provenance chips |
| **M4** | Document intelligence | RHP ingestion → sections → financials / objects / basis-for-issue-price / litigation / RPT extraction with page cites; 30-RHP gold set | ≥ 98% numeric-field accuracy; 100% of quotes match their pages |
| **M5** | Agent runtime + Live Workspace | Orchestrator, DAG executor, event store, SSE, 4 workers (financial, forensic, valuation, reviewer), budgets; live graph UI; first end-to-end report | Real run on 3 recent IPOs; cost and time measured; no fake progress |
| **M6** | Models v2 | Valuation and anchor features (stage A+); QIB-final stage B; post-listing BHAR study (calendar-time); regime classifier; coverage fix; model cards | Promotion gates in §6.1 |
| **M7** | Full research | Industry, news and risk agents; research workspace tabs; PDF report; peer comparison and valuation lab | Report checklist (16 sections) complete with citations |
| **M8** | Hardening | Agent eval suite (gold RHPs), prompt-injection red-team, UI e2e, failure-mode catalogue | Evals green in CI |
| **M9** | Deploy | Auth, secrets, monitoring, cost dashboard, backups | Deployed; alerting live |

---

## 12. MVP definition (M1–M5)

> **"Mainboard IPO Research Terminal v0.1"**: paste a company name or upload its RHP. Watch real agents read it live. Get a cited report with four axis ratings, a stage-appropriate listing distribution, and historical analogues. Behind it sits a browsable historical database and an honest model-performance page.

- **In:**
  - mainboard IPOs;
  - historical DB;
  - stage A base rates and stage B listing distribution;
  - RHP forensic, financial, valuation and reviewer agents;
  - live workspace;
  - Markdown/HTML report.
- **Out until later:**
  - SME;
  - news and industry agents (M7);
  - post-listing predictions (until survivorship-free prices exist);
  - GMP ingestion (D5);
  - multi-user features.

---

## 13. Biggest challenges

**Data**
- No free, official, bulk API for historical IPO details, category subscription or prices.
- The NSE/BSE websites discourage automated access.
- Licensed sources (Prime Database for primary markets, CMIE Prowess, ACE Equity, Capitaline, NSE Data & Analytics) cost money and carry redistribution limits.
- Delisted and renamed companies break free price sources.
- RHP financials have stub periods, restatements, consolidated vs. standalone figures, and units in lakhs vs. crores.
- [M1] Even the best open dataset is missing:
  - final category-wise subscription for 413/418 IPOs;
  - the OFS/fresh split for 199;
  - financials for ~90;
  - and it has 28 suspicious "open = issue price" rows.

**Modelling**
- Small, clustered samples and regime breaks (T+3, NII split, the 2012 pre-open session).
- Heavy-tailed targets.
- GMP is the strongest listing signal but unofficial, manipulable and not point-in-time.
- Pre-subscription signal is weak.
- Post-listing prediction is likely near base rate.
- Interval calibration drifts in hot markets.

**Agents**
- 400–700-page documents with dense tables.
- Hallucinated citations.
- Prompt injection inside documents and news.
- Cost and latency blow-ups from unbounded agent loops.
- Non-determinism, which needs replayable runs.

**Product and regulation**
- Users read point forecasts as promises.
- SEBI RA regulations once outputs are shared (D2).

---

## 14. Decisions I need from you

| ID | Decision | My recommendation |
|---|---|---|
| **D1** | **Data access route** for the historical master list, prices, subscription and documents | Phase 1: SEBI-hosted DRHP/RHP PDFs (fetched individually, politely) + open academic data for research only. Phase 2: **license** a primary-market database (Prime Database or CMIE Prowess) + NSE official historical data. Avoid scraping exchange site APIs |
| **D2** | Personal research tool vs. product shared with others | Personal/private until a SEBI RA legal review is done; architecture is the same either way |
| **D3** | Claude Console API account + monthly LLM budget cap | Separate Console org, US$100/month cap during M4–M5, per-run cap US$10 |
| **D4** | SME IPOs | Exclude from v1; separate universe later |
| **D5** | GMP policy | Never scraped into the core model; optional manual entry, shown as "Unofficial – D-grade" next to our model, with its measured track record |
| **D6** | Hosting | Local Docker for M2–M5, decide cloud at M9 |
| **D7** | Infra simplicity | Postgres-only (queue + events + vectors) until load proves otherwise |
| **D8** | History start | 2010 (pre-2012 kept but flagged due to the listing-mechanism change) |
| **D9** | Label wording | Rename "Strong potential / Avoid" to research-neutral wording ("Favourable / Unfavourable evidence balance") until D2 is settled |
| **D10** | Code home | Create a private GitHub repo now. This environment is ephemeral and the work exists only here until pushed |
