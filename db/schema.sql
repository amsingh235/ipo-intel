-- GENERATED from backend/ipo_intel/db/models.py (SQLAlchemy ORM is the source of truth).
-- Regenerate: python -c 'see docs/RUNBOOK.md'.  Do not edit by hand.

CREATE TABLE company (
	id BIGSERIAL NOT NULL, 
	legal_name TEXT NOT NULL, 
	short_name TEXT, 
	nse_symbol VARCHAR(40), 
	bse_code VARCHAR(20), 
	isin VARCHAR(12), 
	cin VARCHAR(21), 
	sector TEXT, 
	industry TEXT, 
	website TEXT, 
	description TEXT, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_company_legal_name ON company (legal_name);
CREATE INDEX ix_company_nse_symbol ON company (nse_symbol);

CREATE TABLE model_version (
	model_id VARCHAR(80) NOT NULL, 
	task VARCHAR(40) NOT NULL, 
	stage VARCHAR(8) NOT NULL, 
	trained_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	train_start DATE, 
	train_end DATE, 
	feature_names JSONB NOT NULL, 
	metrics JSONB NOT NULL, 
	artifact_path TEXT, 
	role VARCHAR(12) NOT NULL, 
	card_markdown TEXT, 
	PRIMARY KEY (model_id)
);

CREATE TABLE source (
	source_id VARCHAR(120) NOT NULL, 
	name TEXT NOT NULL, 
	publisher TEXT NOT NULL, 
	url TEXT, 
	data_class VARCHAR(24) NOT NULL, 
	reliability VARCHAR(1) NOT NULL, 
	license TEXT NOT NULL, 
	published_at VARCHAR(40), 
	retrieved_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	sha256 VARCHAR(64), 
	upstream JSONB NOT NULL, 
	notes TEXT, 
	PRIMARY KEY (source_id)
);

CREATE TABLE ipo (
	id BIGSERIAL NOT NULL, 
	company_id BIGINT NOT NULL, 
	external_key VARCHAR(80), 
	board VARCHAR(12) NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	issue_type VARCHAR(16), 
	exchanges VARCHAR(40), 
	drhp_filed_on DATE, 
	rhp_filed_on DATE, 
	price_band_announced_on DATE, 
	anchor_on DATE, 
	open_date DATE, 
	close_date DATE, 
	allotment_date DATE, 
	listing_date DATE, 
	price_band_low FLOAT, 
	price_band_high FLOAT, 
	issue_price FLOAT, 
	lot_size INTEGER, 
	face_value FLOAT, 
	issue_size_cr FLOAT, 
	fresh_issue_cr FLOAT, 
	ofs_cr FLOAT, 
	ofs_fraction FLOAT, 
	pre_issue_shares BIGINT, 
	post_issue_shares BIGINT, 
	promoter_holding_pre FLOAT, 
	promoter_holding_post FLOAT, 
	retail_min_amount FLOAT, 
	lead_managers JSONB NOT NULL, 
	registrar TEXT, 
	sector TEXT, 
	industry TEXT, 
	prospectus_url TEXT, 
	source_id VARCHAR(120) NOT NULL, 
	data_class VARCHAR(24) NOT NULL, 
	quality_flags JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(company_id) REFERENCES company (id), 
	UNIQUE (external_key), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);
CREATE INDEX ix_ipo_close_date ON ipo (close_date);
CREATE INDEX ix_ipo_company_id ON ipo (company_id);
CREATE INDEX ix_ipo_listing_date ON ipo (listing_date);
CREATE INDEX ix_ipo_open_date ON ipo (open_date);
CREATE INDEX ix_ipo_status ON ipo (status);

CREATE TABLE market_series (
	series_id VARCHAR(60) NOT NULL, 
	obs_date DATE NOT NULL, 
	available_at DATE NOT NULL, 
	value FLOAT NOT NULL, 
	source_id VARCHAR(120) NOT NULL, 
	PRIMARY KEY (series_id, obs_date, available_at), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);

CREATE TABLE price_daily (
	symbol VARCHAR(40) NOT NULL, 
	trade_date DATE NOT NULL, 
	open FLOAT, 
	high FLOAT, 
	low FLOAT, 
	close FLOAT, 
	volume BIGINT, 
	adj_factor FLOAT NOT NULL, 
	source_id VARCHAR(120) NOT NULL, 
	PRIMARY KEY (symbol, trade_date), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);

CREATE TABLE anchor_allocation (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT NOT NULL, 
	investor TEXT NOT NULL, 
	investor_type VARCHAR(40), 
	shares BIGINT, 
	amount_cr FLOAT, 
	available_at DATE, 
	source_id VARCHAR(120) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);
CREATE INDEX ix_anchor_allocation_ipo_id ON anchor_allocation (ipo_id);

CREATE TABLE document (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT, 
	company_id BIGINT, 
	doc_type VARCHAR(30) NOT NULL, 
	title TEXT, 
	url TEXT, 
	published_on DATE, 
	retrieved_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	n_pages INTEGER, 
	storage_key TEXT, 
	status VARCHAR(20) NOT NULL, 
	source_id VARCHAR(120), 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(company_id) REFERENCES company (id), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);
CREATE INDEX ix_document_ipo_id ON document (ipo_id);
CREATE INDEX ix_document_sha256 ON document (sha256);

CREATE TABLE gmp_observation (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT, 
	company_name TEXT NOT NULL, 
	nse_symbol VARCHAR(40), 
	observed_on DATE, 
	timing VARCHAR(24) NOT NULL, 
	gmp_low FLOAT, 
	gmp_high FLOAT, 
	gmp_mid FLOAT, 
	issue_price_ref FLOAT, 
	tracker TEXT, 
	source_id VARCHAR(120) NOT NULL, 
	data_class VARCHAR(24) NOT NULL, 
	notes TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);
CREATE INDEX ix_gmp_observation_ipo_id ON gmp_observation (ipo_id);

CREATE TABLE listing_outcome (
	ipo_id BIGINT NOT NULL, 
	exchange VARCHAR(8) NOT NULL, 
	listing_price FLOAT, 
	open FLOAT, 
	high FLOAT, 
	low FLOAT, 
	close FLOAT, 
	volume BIGINT, 
	source_id VARCHAR(120) NOT NULL, 
	data_class VARCHAR(24) NOT NULL, 
	PRIMARY KEY (ipo_id, exchange), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);

CREATE TABLE peer_mapping (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT NOT NULL, 
	peer_name TEXT NOT NULL, 
	peer_symbol VARCHAR(40), 
	origin VARCHAR(30) NOT NULL, 
	metrics JSONB NOT NULL, 
	page INTEGER, 
	rationale TEXT, 
	source_id VARCHAR(120), 
	data_class VARCHAR(24) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);
CREATE INDEX ix_peer_mapping_ipo_id ON peer_mapping (ipo_id);

CREATE TABLE research_run (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT, 
	query TEXT NOT NULL, 
	mode VARCHAR(16) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	plan JSONB, 
	budget_usd FLOAT NOT NULL, 
	cost_usd FLOAT NOT NULL, 
	input_tokens BIGINT NOT NULL, 
	output_tokens BIGINT NOT NULL, 
	error TEXT, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id)
);
CREATE INDEX ix_research_run_ipo_id ON research_run (ipo_id);

CREATE TABLE subscription_snapshot (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT NOT NULL, 
	as_of TIMESTAMP WITH TIME ZONE, 
	issue_day INTEGER, 
	category VARCHAR(16) NOT NULL, 
	times_subscribed FLOAT, 
	applications BIGINT, 
	is_final BOOLEAN NOT NULL, 
	source_id VARCHAR(120) NOT NULL, 
	data_class VARCHAR(24) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);
CREATE INDEX ix_subscription_snapshot_ipo_id ON subscription_snapshot (ipo_id);

CREATE TABLE agent_task (
	id BIGSERIAL NOT NULL, 
	run_id BIGINT NOT NULL, 
	key VARCHAR(40) NOT NULL, 
	role VARCHAR(40) NOT NULL, 
	task_type VARCHAR(60) NOT NULL, 
	title TEXT NOT NULL, 
	objective TEXT, 
	depends_on JSONB NOT NULL, 
	executor VARCHAR(20) NOT NULL, 
	model VARCHAR(60), 
	status VARCHAR(16) NOT NULL, 
	progress FLOAT NOT NULL, 
	weight FLOAT NOT NULL, 
	attempt INTEGER NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	last_heartbeat_at TIMESTAMP WITH TIME ZONE, 
	envelope JSONB, 
	error TEXT, 
	PRIMARY KEY (id), 
	UNIQUE (run_id, key), 
	FOREIGN KEY(run_id) REFERENCES research_run (id)
);
CREATE INDEX ix_agent_task_run_id ON agent_task (run_id);

CREATE TABLE assessment (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT NOT NULL, 
	run_id BIGINT, 
	axis VARCHAR(30) NOT NULL, 
	score FLOAT, 
	label VARCHAR(40) NOT NULL, 
	rule_version VARCHAR(20) NOT NULL, 
	rationale TEXT, 
	evidence JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id)
);
CREATE INDEX ix_assessment_ipo_id ON assessment (ipo_id);

CREATE TABLE document_page (
	document_id BIGINT NOT NULL, 
	page_no INTEGER NOT NULL, 
	text TEXT NOT NULL, 
	ocr BOOLEAN NOT NULL, 
	PRIMARY KEY (document_id, page_no), 
	FOREIGN KEY(document_id) REFERENCES document (id)
);

CREATE TABLE document_section (
	id BIGSERIAL NOT NULL, 
	document_id BIGINT NOT NULL, 
	key VARCHAR(60) NOT NULL, 
	title TEXT NOT NULL, 
	page_start INTEGER NOT NULL, 
	page_end INTEGER NOT NULL, 
	confidence FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(document_id) REFERENCES document (id)
);
CREATE INDEX ix_document_section_document_id ON document_section (document_id);

CREATE TABLE financial_line (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT, 
	company_id BIGINT, 
	document_id BIGINT, 
	period_label VARCHAR(160), 
	period_end DATE, 
	period_months INTEGER, 
	period_index INTEGER, 
	consolidated BOOLEAN, 
	statement VARCHAR(4), 
	line_item VARCHAR(200) NOT NULL, 
	value FLOAT, 
	unit VARCHAR(80) NOT NULL, 
	page INTEGER, 
	quote TEXT, 
	data_class VARCHAR(24) NOT NULL, 
	extraction_method VARCHAR(60), 
	verification VARCHAR(20) NOT NULL, 
	available_at DATE, 
	source_id VARCHAR(120), 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(company_id) REFERENCES company (id), 
	FOREIGN KEY(document_id) REFERENCES document (id), 
	FOREIGN KEY(source_id) REFERENCES source (source_id)
);
CREATE INDEX ix_financial_line_ipo_id ON financial_line (ipo_id);

CREATE TABLE news_item (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT, 
	run_id BIGINT, 
	url TEXT NOT NULL, 
	publisher TEXT, 
	published_at VARCHAR(40), 
	retrieved_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	title TEXT, 
	summary TEXT, 
	claim_type VARCHAR(20), 
	sentiment FLOAT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id)
);
CREATE INDEX ix_news_item_ipo_id ON news_item (ipo_id);

CREATE TABLE prediction (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT NOT NULL, 
	run_id BIGINT, 
	model_id VARCHAR(80) NOT NULL, 
	stage VARCHAR(8) NOT NULL, 
	cutoff TIMESTAMP WITH TIME ZONE, 
	payload JSONB NOT NULL, 
	evidence_status VARCHAR(14) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id)
);
CREATE INDEX ix_prediction_ipo_id ON prediction (ipo_id);

CREATE TABLE report (
	id BIGSERIAL NOT NULL, 
	run_id BIGINT, 
	ipo_id BIGINT, 
	version INTEGER NOT NULL, 
	title TEXT NOT NULL, 
	sections JSONB NOT NULL, 
	markdown TEXT, 
	html TEXT, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id)
);
CREATE INDEX ix_report_ipo_id ON report (ipo_id);
CREATE INDEX ix_report_run_id ON report (run_id);

CREATE TABLE valuation_snapshot (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT NOT NULL, 
	run_id BIGINT, 
	basis VARCHAR(20) NOT NULL, 
	metric VARCHAR(20) NOT NULL, 
	value FLOAT, 
	peer_median FLOAT, 
	premium_pct FLOAT, 
	formula_version VARCHAR(20) NOT NULL, 
	inputs JSONB NOT NULL, 
	data_class VARCHAR(24) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id)
);
CREATE INDEX ix_valuation_snapshot_ipo_id ON valuation_snapshot (ipo_id);

CREATE TABLE agent_event (
	id BIGSERIAL NOT NULL, 
	run_id BIGINT NOT NULL, 
	task_id BIGINT, 
	ts TIMESTAMP WITH TIME ZONE NOT NULL, 
	type VARCHAR(40) NOT NULL, 
	payload JSONB NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id), 
	FOREIGN KEY(task_id) REFERENCES agent_task (id)
);
CREATE INDEX ix_agent_event_run_id_id ON agent_event (run_id, id);

CREATE TABLE extracted_fact (
	id BIGSERIAL NOT NULL, 
	ipo_id BIGINT, 
	run_id BIGINT, 
	task_id BIGINT, 
	field VARCHAR(80) NOT NULL, 
	value JSONB, 
	unit VARCHAR(40), 
	document_id BIGINT, 
	page INTEGER, 
	quote TEXT, 
	data_class VARCHAR(24) NOT NULL, 
	confidence FLOAT, 
	extracted_by VARCHAR(60) NOT NULL, 
	verification VARCHAR(20) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	superseded_by BIGINT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(ipo_id) REFERENCES ipo (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id), 
	FOREIGN KEY(task_id) REFERENCES agent_task (id), 
	FOREIGN KEY(document_id) REFERENCES document (id)
);
CREATE INDEX ix_extracted_fact_ipo_id ON extracted_fact (ipo_id);
CREATE INDEX ix_extracted_fact_run_id ON extracted_fact (run_id);

CREATE TABLE llm_call (
	id BIGSERIAL NOT NULL, 
	run_id BIGINT, 
	task_id BIGINT, 
	model VARCHAR(60) NOT NULL, 
	effort VARCHAR(10), 
	input_tokens INTEGER NOT NULL, 
	output_tokens INTEGER NOT NULL, 
	cache_read_tokens INTEGER NOT NULL, 
	cache_write_tokens INTEGER NOT NULL, 
	web_search_requests INTEGER NOT NULL, 
	cost_usd FLOAT NOT NULL, 
	latency_ms INTEGER, 
	stop_reason VARCHAR(30), 
	request_sha256 VARCHAR(64), 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES research_run (id), 
	FOREIGN KEY(task_id) REFERENCES agent_task (id)
);
CREATE INDEX ix_llm_call_run_id ON llm_call (run_id);
