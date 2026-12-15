-- Indian IPO Intelligence Platform: target PostgreSQL 16 schema (+ pgvector).
-- Design rules
--  1. Point-in-time: every fact carries available_at (when it became public) so features can be
--     rebuilt "as of" any cut-off. retrieved_at is when *we* fetched it. They are different things.
--  2. Provenance: every fact carries source_id + data_class; document-derived facts carry page + quote.
--  3. Append-only for anything that feeds models or the audit trail (events, predictions, facts).
--     Corrections are new rows that supersede old ones (superseded_by), never in-place edits.
--  4. Derived numbers are recomputed by code (formula_version), never typed in by an LLM.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TYPE data_class AS ENUM ('official','third_party','derived','ai_interpretation','estimate','unverified');
CREATE TYPE reliability AS ENUM ('A','B','C','D');
CREATE TYPE board AS ENUM ('mainboard','sme');
CREATE TYPE ipo_status AS ENUM ('drhp_filed','sebi_observation','rhp_filed','open','closed','listed','withdrawn','lapsed');

-- ------------------------------------------------------------------ source registry
CREATE TABLE source (
  source_id      text PRIMARY KEY,
  name           text NOT NULL,
  publisher      text NOT NULL,
  url            text,
  data_class     data_class NOT NULL,
  reliability    reliability NOT NULL,
  license        text NOT NULL,
  published_at   timestamptz,
  retrieved_at   timestamptz NOT NULL,
  sha256         text,
  upstream       text[] DEFAULT '{}',
  notes          text
);

-- ------------------------------------------------------------------ entities
CREATE TABLE company (
  company_id     bigserial PRIMARY KEY,
  legal_name     text NOT NULL,
  cin            text UNIQUE,                 -- MCA corporate identity number
  isin           text UNIQUE,
  sector         text, industry text,
  incorporated_on date,
  promoter_group text,
  created_at     timestamptz DEFAULT now()
);

CREATE TABLE instrument (                       -- equities and indices share the price table
  instrument_id  bigserial PRIMARY KEY,
  kind           text NOT NULL CHECK (kind IN ('equity','index')),
  company_id     bigint REFERENCES company,
  name           text NOT NULL
);

CREATE TABLE symbol_history (                   -- renames / exchange moves; join prices by date
  instrument_id  bigint REFERENCES instrument,
  exchange       text NOT NULL CHECK (exchange IN ('NSE','BSE')),
  symbol         text NOT NULL,
  valid_from     date NOT NULL,
  valid_to       date,
  source_id      text REFERENCES source,
  PRIMARY KEY (instrument_id, exchange, valid_from)
);

CREATE TABLE ipo (
  ipo_id               bigserial PRIMARY KEY,
  company_id           bigint NOT NULL REFERENCES company,
  board                board NOT NULL,
  status               ipo_status NOT NULL,
  issue_type           text CHECK (issue_type IN ('book_built','fixed_price')),
  drhp_filed_on        date, sebi_observation_on date, rhp_filed_on date,
  price_band_announced_on date, anchor_on date,
  open_date            date, close_date date, allotment_date date, listing_date date,
  price_band_low       numeric, price_band_high numeric, issue_price numeric,
  employee_discount    numeric, lot_size int, face_value numeric,
  issue_size_cr        numeric, fresh_issue_cr numeric, ofs_cr numeric,
  pre_issue_shares     bigint, post_issue_shares bigint,
  promoter_holding_pre numeric, promoter_holding_post numeric,
  book_running_lead_managers text[], registrar text,
  source_id            text NOT NULL REFERENCES source,
  data_class           data_class NOT NULL
);
CREATE INDEX ON ipo (listing_date);

CREATE TABLE ipo_offer_category (               -- reservation by category (QIB/NII/bNII/sNII/retail/employee/shareholder)
  ipo_id bigint REFERENCES ipo, category text, reserved_pct numeric, shares_offered bigint,
  source_id text REFERENCES source, PRIMARY KEY (ipo_id, category)
);

CREATE TABLE subscription_snapshot (             -- point-in-time demand; one row per publication
  ipo_id bigint REFERENCES ipo, as_of timestamptz NOT NULL, issue_day smallint,
  category text NOT NULL, times_subscribed numeric, shares_bid bigint, applications bigint,
  is_final boolean NOT NULL DEFAULT false,
  source_id text REFERENCES source, data_class data_class NOT NULL,
  PRIMARY KEY (ipo_id, category, as_of)
);

CREATE TABLE anchor_allocation (
  ipo_id bigint REFERENCES ipo, investor text, investor_type text, shares bigint, amount_cr numeric,
  available_at timestamptz NOT NULL, source_id text REFERENCES source
);

CREATE TABLE listing_outcome (
  ipo_id bigint REFERENCES ipo, exchange text, listing_price numeric,  -- special pre-open discovered price
  open numeric, high numeric, low numeric, close numeric, volume bigint,
  source_id text REFERENCES source, data_class data_class NOT NULL, PRIMARY KEY (ipo_id, exchange)
);

CREATE TABLE price_daily (
  instrument_id bigint REFERENCES instrument, trade_date date, open numeric, high numeric, low numeric,
  close numeric, volume bigint, adj_factor numeric DEFAULT 1, source_id text REFERENCES source,
  PRIMARY KEY (instrument_id, trade_date)
);

CREATE TABLE corporate_action (
  instrument_id bigint REFERENCES instrument, ex_date date, action text, ratio numeric, cash numeric,
  source_id text REFERENCES source
);

CREATE TABLE delisting_event (                  -- survivorship: returns end at the delisting value, not "missing"
  instrument_id bigint REFERENCES instrument, delisted_on date, reason text, terminal_price numeric,
  source_id text REFERENCES source
);

-- ------------------------------------------------------------------ documents & extracted facts
CREATE TABLE document (
  document_id bigserial PRIMARY KEY, company_id bigint REFERENCES company, ipo_id bigint REFERENCES ipo,
  doc_type text NOT NULL,          -- DRHP | RHP | prospectus | addendum | anchor | basis_of_allotment | annual_report | presentation
  url text, published_on date, retrieved_at timestamptz NOT NULL, sha256 text NOT NULL, n_pages int,
  storage_key text NOT NULL, source_id text REFERENCES source
);

CREATE TABLE document_page (
  document_id bigint REFERENCES document, page_no int, text text, ocr boolean DEFAULT false,
  PRIMARY KEY (document_id, page_no)
);

CREATE TABLE document_chunk (
  chunk_id bigserial PRIMARY KEY, document_id bigint REFERENCES document, section text,
  page_start int, page_end int, text text NOT NULL, embedding vector(1024)
);

CREATE TABLE financial_line (                   -- restated statements, one value per line item per period
  company_id bigint REFERENCES company, ipo_id bigint REFERENCES ipo, document_id bigint REFERENCES document,
  period_end date NOT NULL, period_months smallint NOT NULL, consolidated boolean NOT NULL, restated boolean,
  statement text CHECK (statement IN ('pl','bs','cf')), line_item text NOT NULL,   -- canonical taxonomy
  value numeric, unit text NOT NULL, page int, quote text,
  data_class data_class NOT NULL, extraction_method text, verified_by text, available_at date NOT NULL,
  superseded_by bigint
);

CREATE TABLE extracted_fact (                    -- anything an agent reads out of a document or page
  fact_id bigserial PRIMARY KEY, ipo_id bigint REFERENCES ipo, field text NOT NULL, value jsonb NOT NULL,
  unit text, document_id bigint REFERENCES document, page int, quote text,
  data_class data_class NOT NULL, confidence numeric, extracted_by text,           -- model id or parser
  verification text CHECK (verification IN ('unverified','quote_matched','recomputed','human_verified','failed')),
  run_id bigint, created_at timestamptz DEFAULT now(), superseded_by bigint
);

CREATE TABLE peer_mapping (
  ipo_id bigint REFERENCES ipo, peer_company_id bigint REFERENCES company,
  origin text CHECK (origin IN ('rhp_basis_for_issue_price','analyst','model')), rationale text
);

CREATE TABLE valuation_snapshot (
  ipo_id bigint REFERENCES ipo, as_of date, basis text,        -- 'upper_band' | 'issue_price' | 'listing_close'
  metric text, value numeric, peer_median numeric, premium_pct numeric, formula_version text,
  inputs jsonb, data_class data_class NOT NULL DEFAULT 'derived'
);

CREATE TABLE news_item (
  news_id bigserial PRIMARY KEY, company_id bigint REFERENCES company, url text, publisher text,
  published_at timestamptz, retrieved_at timestamptz, title text, summary text,
  claim_type text CHECK (claim_type IN ('verified_fact','reported_claim','opinion','speculation')),
  sentiment numeric, source_id text REFERENCES source
);

-- ------------------------------------------------------------------ market context (point-in-time)
CREATE TABLE macro_series (
  series_id text, obs_date date, value numeric, available_at timestamptz NOT NULL,
  source_id text REFERENCES source, PRIMARY KEY (series_id, obs_date, available_at)   -- vintages kept
);

CREATE TABLE market_regime (
  as_of date, model_version text, regime text, probabilities jsonb, features jsonb,
  PRIMARY KEY (as_of, model_version)
);

-- ------------------------------------------------------------------ research runs & live agent trail
CREATE TABLE research_run (
  run_id bigserial PRIMARY KEY, ipo_id bigint REFERENCES ipo, requested_at timestamptz DEFAULT now(),
  status text NOT NULL, plan jsonb, budget_usd numeric, cost_usd numeric DEFAULT 0, finished_at timestamptz
);

CREATE TABLE agent_task (
  task_id bigserial PRIMARY KEY, run_id bigint REFERENCES research_run, role text NOT NULL,
  task_type text NOT NULL, objective text, depends_on bigint[] DEFAULT '{}', executor text NOT NULL,  -- model id or 'code'
  status text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','skipped','stalled','cancelled')),
  attempt smallint DEFAULT 1, started_at timestamptz, finished_at timestamptz, envelope jsonb   -- agent report
);

CREATE TABLE agent_event (                       -- the only thing the live UI renders from
  event_id bigserial PRIMARY KEY, run_id bigint REFERENCES research_run, task_id bigint REFERENCES agent_task,
  ts timestamptz DEFAULT clock_timestamp(), type text NOT NULL, payload jsonb NOT NULL
);
CREATE INDEX ON agent_event (run_id, event_id);

CREATE TABLE llm_call (
  call_id bigserial PRIMARY KEY, run_id bigint, task_id bigint, model text NOT NULL, effort text,
  input_tokens int, output_tokens int, cache_read_tokens int, cache_write_tokens int,
  cost_usd numeric, latency_ms int, stop_reason text, request_sha256 text, created_at timestamptz DEFAULT now()
);

-- ------------------------------------------------------------------ models, predictions, assessments
CREATE TABLE model_version (
  model_id text PRIMARY KEY, task text NOT NULL,          -- listing_gain_stage_A | listing_gain_stage_B | bhar_12m ...
  trained_at timestamptz, train_window daterange, feature_set_sha text, code_sha text,
  metrics jsonb, artifact_key text, role text CHECK (role IN ('champion','challenger','retired'))
);

CREATE TABLE prediction (
  prediction_id bigserial PRIMARY KEY, ipo_id bigint REFERENCES ipo, model_id text REFERENCES model_version,
  stage text NOT NULL, cutoff timestamptz NOT NULL, created_at timestamptz DEFAULT now(),
  point numeric, quantiles jsonb, probabilities jsonb, explanation jsonb, inputs_sha256 text,
  evidence_status text CHECK (evidence_status IN ('sufficient','insufficient'))
);

CREATE TABLE assessment (                        -- the separate axes; never collapsed into one number
  ipo_id bigint REFERENCES ipo, run_id bigint REFERENCES research_run,
  axis text CHECK (axis IN ('business_quality','valuation','governance_forensics','listing_outlook','post_listing_outlook')),
  score numeric, label text, rule_version text, rationale text, evidence_fact_ids bigint[],
  PRIMARY KEY (ipo_id, run_id, axis)
);

CREATE TABLE report (
  report_id bigserial PRIMARY KEY, run_id bigint REFERENCES research_run, version int, markdown text,
  pdf_key text, created_at timestamptz DEFAULT now()
);
