# Build plan: M2–M9 in one pass

This is the shared plan every builder works from, whether a model agent or a person. Read it fully before writing code.

Scope and methodology live in `docs/BLUEPRINT.md`; GMP treatment lives in `docs/GMP_STRATEGY.md`. The shared types are in:
- `backend/ipo_intel/contracts.py` (Pydantic)
- `backend/ipo_intel/db/models.py` (SQLAlchemy 2.0)
- `docs/API_CONTRACT.md` (REST + SSE)

**Do not change those three files.** If a contract is wrong or missing something, put it in your final report and work around it inside your own module. The integrator decides.

## 1. Non-negotiable rules
1. **No fabricated data.**
   - A missing number stays `None`/`null`, with a reason. Never use 0, a guess, or a placeholder.
   - The product never ships demo, seed, or mock rows.
   - Tests may use small fixtures, but only inside `backend/tests/` or `frontend/**/__tests__`. Each fixture must be clearly synthetic: a company name starting with `TEST_`.
2. **No simulated progress.**
   - Agent status, progress bars, and "thinking" indicators reflect real execution recorded in the database: task rows, heartbeats, and LLM call rows.
   - No timers that advance on their own, no canned narratives.
   - If an LLM task cannot run because no key or budget is available, its status is `blocked` with the reason. It is never `running`.
3. **Every fact carries provenance:** `source_id`, `data_class` (one of official, third_party, derived, ai_interpretation, estimate, unverified), and a page or quote where one exists.
   - GMP is always class `unverified`, grade D, and is labelled "unofficial grey-market quote".
4. **No secrets in code, config files, logs, or the database.**
   - The Anthropic SDK reads `ANTHROPIC_API_KEY` (or an `ant` profile) from the environment.
   - Never print, log, or persist it. Never accept it over the API.
5. **No trade execution, and no "buy/sell/guaranteed" language.**
   - Outputs are research labels as defined in the Blueprint (§5.6), each with an evidence status.
   - The disclaimer string is `ipo_intel.contracts.DISCLAIMER` and appears on every report and on the prediction UI.
6. **Respect site terms.**
   - No scraping behind logins, no cookie games, no spoofed user agents, no hitting exchange APIs.
   - Web research goes only through Claude's server-side `web_search`/`web_fetch` tools, which are subject to Anthropic's own controls, or through openly licensed datasets.
7. **No git operations.** Do not run `git commit`, `git add`, `git checkout`, `git stash`, or `git reset`. The integrator commits. Other agents are editing the same tree at the same time, so touch only the paths you own.
8. **Dependencies.**
   - Python packages already in `/home/user/.venv`: fastapi, uvicorn, sqlalchemy 2, psycopg 3, pydantic 2, pydantic-settings, anthropic, pymupdf, httpx, sse-starlette, python-multipart, jinja2, markdown, pandas, numpy, scikit-learn, lightgbm, xgboost, catboost, shap, scipy, duckdb, pyarrow, openpyxl, pytest.
   - If you need another package, install it into the venv and list it in your final report. **Do not edit `backend/pyproject.toml`.**
9. **Testing.**
   - Write pytest tests in `backend/tests/test_<module>.py`.
   - Use your own Postgres database, listed in §3, or SQLite in memory. **Never use `ipo_intel` (the product DB) or another module's DB in tests.**
   - Before you finish, run `cd /home/user/ipo-intel/backend && /home/user/.venv/bin/python -m pytest tests/test_<yours>*.py -q` and report the real pass/fail counts.

## 2. Environment
- Repo: `/home/user/ipo-intel`. Python: `/home/user/.venv/bin/python` (3.13). The package `ipo_intel` is installed editable from `backend/`.
- Postgres 16 runs on `localhost:5432`, user `ipo`, password `ipo`.
  - Product DB: `ipo_intel`.
  - If it is down: `su postgres -c "/usr/lib/postgresql/16/bin/pg_ctl -D /home/user/pgdata -l /home/user/pgdata/server.log -o '-p 5432 -k /tmp' start"`
- Create tables with `ipo_intel.db.create_all(url)`. Get a session with `with ipo_intel.db.session_scope(url) as s:`.
- Node 22 and npm are available. `registry.npmjs.org` is reachable.
  - Most other web hosts are not: `ui.shadcn.com` is not reachable, and Google Fonts should not be relied on at build time.
- Network: `huggingface.co`, github, pypi, and npm are reachable. Exchange and broker sites are out of bounds; see rule 6.
- **No `ANTHROPIC_API_KEY` is set in this container.** Code must work without it and say so honestly. Tests use a fake client injected through a parameter, in test code only.

## 3. Module ownership

Each owner writes only inside its paths, plus its own test file and test DB.

| # | Module | Paths owned | Test DB | Builder |
|---|---|---|---|---|
| 2 | Frontend terminal | `frontend/**` | n/a | Sonnet agent |
| 3 | Document intelligence | `backend/ipo_intel/documents/**`, `backend/tests/test_documents*.py` | `ipo_intel_t_docs` | Sonnet agent |
| 4 | Analytics engines | `backend/ipo_intel/analytics/**`, `backend/tests/test_analytics*.py` | `ipo_intel_t_analytics` | Sonnet agent |
| 5 | Agent runtime | `backend/ipo_intel/agents/**`, `backend/tests/test_agents*.py` | `ipo_intel_t_agents` | Opus agent |
| 6 | API + SSE | `backend/ipo_intel/api/**`, `backend/tests/test_api*.py` | `ipo_intel_t_api` | Sonnet agent |
| 7 | Data adapters + loader | `backend/ipo_intel/ingest/**` (do not break `ghosh2024.py`), `scripts/load_db.py`, `docs/DATA_SPEC.md`, `backend/tests/test_ingest*.py` | `ipo_intel_t_data` | Haiku agent |
| 8 | ML v2, GMP, calibration, prediction service | `backend/ipo_intel/ml/**`, `backend/ipo_intel/analysis/**`, `backend/ipo_intel/features.py`, `backend/tests/test_ml*.py` | `ipo_intel_t_ml` | Integrator (Opus) |
| 9 | Integration, compose, runbook | everything else | n/a | Integrator |

## 4. Service interfaces (the seams between modules)

Implement these exact names and signatures. Each callee returns ORM objects or the Pydantic contracts. API routes and agent tools call these functions; they never reach into another module's internals.

### 4.1 Documents: `ipo_intel.documents.service`
```python
def ingest_pdf(session, *, ipo_id: int | None, path: Path, doc_type: str,
               url: str | None = None, source_id: str | None = None, title: str | None = None) -> Document
    # sha256 dedupe; copies file to settings().documents_dir/<sha256>.pdf; one DocumentPage per page (1-based),
    # text via pymupdf; then segment() and persist DocumentSection rows; status 'parsed' | 'failed:<reason>'.
def ingest_text_pages(session, *, ipo_id: int | None, pages: list[str], doc_type: str,
                      url: str | None = None, source_id: str | None = None, title: str | None = None) -> Document
    # same as above for already-extracted text (e.g. open datasets); n_pages = len(pages).
def segment(pages: list[str]) -> list[SectionSpan]       # SectionSpan(key, title, page_start, page_end, confidence)
def get_page_text(session, document_id: int, page_no: int) -> str | None
def search(session, document_id: int, query: str, k: int = 8) -> list[PageHit]   # PageHit(page_no, score, snippet)
def section_text(session, document_id: int, key: str, max_chars: int = 60_000) -> tuple[str, int, int] | None
    # (text with '[[page N]]' markers, page_start, page_end)
def verify_quote(session, document_id: int, page_no: int | None, quote: str) -> QuoteCheck
    # QuoteCheck(found: bool, page_no: int | None, score: float 0..1, method: 'exact'|'normalized'|'fuzzy')
def extract_offer_terms(session, document_id: int) -> list[ExtractedFact]
    # deterministic regex extraction (price band, lot size, face value, fresh/OFS size, lead managers, registrar,
    # dates, objects of the issue, promoter holding pre/post) with page + quote; data_class 'official';
    # extracted_by 'rules:v1'; verification 'quote_matched' only when verify_quote passes.
def extract_financial_tables(session, document_id: int) -> list[FinancialLine]
    # best-effort deterministic parse of the restated financial summary; unit detected (₹ million/lakh/crore) or None.
```
Canonical section keys (ICDR order):
`cover, definitions, risk_factors, summary, the_offer, capital_structure, objects_of_the_offer, basis_for_offer_price, industry_overview, our_business, key_regulations, history_corporate_structure, our_management, promoters, group_companies, dividend_policy, restated_financials, other_financial_information, capitalisation, mdna, financial_indebtedness, outstanding_litigation, government_approvals, other_regulatory_disclosures, offer_structure, offer_procedure, articles, material_contracts, declaration`.

### 4.2 Analytics: `ipo_intel.analytics`
```python
# ratios.py
def compute_ratios(lines: Sequence[FinancialLineLike]) -> dict[str, RatioValue]
    # RatioValue(value: float|None, formula: str, inputs: dict, period: str|None, missing: list[str])
# valuation.py
def valuation_at_band(ipo: IPO, lines, *, shares_post_issue: float | None) -> ValuationResult
    # market cap at band low/high, P/E, P/B, EV/EBITDA, EV/Sales, PEG; each with formula + inputs; None if inputs missing
def peer_comparison(target: ValuationResult, peers: list[PeerRow]) -> PeerComparison  # premium/discount vs median
# red_flags.py
def evaluate(ctx: IssueContext) -> list[RedFlag]
    # RedFlag(rule_id, severity 'info'|'watch'|'concern'|'severe', title, detail, evidence: list[Evidence], data_class 'derived')
    # rule set versioned 'rf:v1' e.g. OFS>75%, promoter post-issue <35%, receivables days rising >30%,
    # CFO/EBITDA <0.5 three years, related-party revenue share, contingent liabilities/net worth, pre-IPO
    # placements at large discount within 12m, negative working capital trends, auditor changes, litigation counts...
# allotment.py
def retail_allotment_probability(retail_times_subscribed: float, *, lots_applied: int = 1) -> float | None
def expected_listing_value(pred: PredictionOut, *, lot_size: int, issue_price: float, p_allot: float | None) -> dict
# taxonomy.py
SECTORS: dict[str, list[str]]; def canonical_sector(raw: str | None) -> str | None
# assessments.py
def assess_axes(ctx: IssueContext, valuation: ValuationResult | None, flags: list[RedFlag]) -> list[AxisAssessment]
    # axes = contracts.AxisAssessment.axis literal: business_quality (incl. financial quality), valuation,
    # governance_forensics, listing_outlook (demand/subscription + prediction if given), post_listing_outlook
    # (insufficient_evidence until post-listing data exists), summary (derived last). Rule-based, rule_version.
```

### 4.3 ML: `ipo_intel.ml.service` (integrator)
```python
class PredictionService:
    def __init__(self, artifacts_dir: Path | None = None): ...
    def predict(self, session, ipo_id: int) -> dict[str, PredictionOut | None]   # keys 'A','B','L'
    def performance(self) -> dict                                                # /api/models/performance payload
    def base_rates(self, session) -> dict
```

### 4.4 Agent runtime: `ipo_intel.agents.runtime`
```python
def llm_configured() -> bool                      # True iff the SDK can find credentials; never reveals them
def start_run(query: str, *, ipo_id: int | None = None, mode: str = "full",
              budget_usd: float | None = None, db_url: str | None = None) -> int   # returns run_id, executes in a background thread
def start_discovery(*, db_url: str | None = None) -> int     # web-research run for upcoming/open mainboard IPOs
def cancel_run(run_id: int, *, db_url: str | None = None) -> str
def recover_stalled(db_url: str | None = None) -> int        # mark tasks with stale heartbeats 'stalled' (called on API startup)
# events.py
def emit(session, run_id: int, type: EventType, *, task_id: int | None = None, payload: dict) -> AgentEvent
def events_after(session, run_id: int, after_id: int, limit: int = 500) -> list[RunEvent]
```

### 4.5 Ingest: `ipo_intel.ingest`
```python
# load_db.py
def load_ghosh(session) -> dict          # parquet in data/processed -> Postgres (idempotent upsert on IPO.external_key)
def load_iposcouter(session, csv_path) -> dict
def import_vendor_csv(session, path, *, vendor: str, license_note: str) -> ImportReport   # spec in docs/DATA_SPEC.md
# manual.py
def create_upcoming(session, payload: dict) -> IPO        # status from dates; data_class 'unverified'; source 'manual_entry'
def add_subscription(session, ipo_id, payload) -> SubscriptionSnapshot
def add_gmp(session, ipo_id, payload) -> GMPObservation   # tracker required; class 'unverified'
```

## 5. Conventions
- Units:
  - Money in INR crore (`*_cr`). Prices are in ₹.
  - Returns are simple fractions.
  - The model target is `log(open/issue)`; convert with `expm1` for display.
- Dates are `date`. Timestamps are timezone-aware UTC.
- "Available at" means the moment a value became public. Features may use only values with `available_at <= cutoff`.
- Logging uses `logging.getLogger(__name__)`. No print statements in library code.
- Type-hint everything. Keep functions small and docstrings short.
- Every LLM-produced fact is `data_class='ai_interpretation'` unless quote-verified against a document, in which case it takes that document's class with verification `quote_matched`.

## 6. Definition of done for each module
- Code exists, imports cleanly, and the module's tests pass.
- No fabricated data, no simulated progress.
- A short `README.md` in the module directory. It covers what the module does, how to run it, what is known to be missing, and what is deliberately not done.
- A final report back to the integrator covering:
  - files created
  - test results (real counts)
  - deviations from this plan or from the contracts
  - extra packages installed
  - open problems
