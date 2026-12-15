"""Typed task catalogue: the only work the planner may schedule (Blueprint §7.1-7.2).

Each entry fixes the role, executor (code | llm), model tier, parameter schema, weight, which task types it
may depend on (required vs soft), the read-only tools an LLM worker gets, and the report sections it feeds.
Required dependency not succeeded -> the task is skipped with the reason. Soft dependencies only order work.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from ..contracts import AgentRole

R = AgentRole

FOCUS_SCHEMA = {"type": "object", "properties": {"focus": {"type": ["string", "null"]}},
                "additionalProperties": False}
NO_PARAMS = {"type": "object", "properties": {}, "additionalProperties": False}

DOC_TOOLS = ("get_page", "search_document", "section_text", "get_ipo_facts")


@dataclass(frozen=True)
class TaskSpec:
    task_type: str
    role: AgentRole
    executor: Literal["code", "llm"]
    title: str
    objective: str
    fn: str                                   # "module:function" executed by the DAG executor
    tier: Literal["orchestrator", "analyst", "extractor"] | None = None
    weight: float = 1.0
    requires: tuple[str, ...] = ()            # required dependency task types
    soft: tuple[str, ...] = ()                # ordering-only dependency task types
    inputs_schema: dict = field(default_factory=lambda: NO_PARAMS)
    tools: tuple[str, ...] = ()               # client tools (tools.py)
    web: bool = False                         # server tools web_search / web_fetch (if settings allow)
    sections: tuple[str, ...] = ()            # canonical RHP section keys preloaded as a cached prefix
    prompt: str | None = None                 # prompts/<name>.md for llm tasks
    max_tokens: int = 32_000
    max_turns: int = 10
    report_sections: tuple[str, ...] = ()
    discovery_only: bool = False

    @property
    def allowed_deps(self) -> frozenset[str]:
        return frozenset(self.requires) | frozenset(self.soft)


CODE = "ipo_intel.agents.tasks_code"
LLM = "ipo_intel.agents.tasks_llm"

_WORKER_LLM = ("drhp_business", "drhp_risk_factors", "drhp_objects", "drhp_rpt", "drhp_litigation",
               "drhp_governance", "financial_interpretation", "industry_analysis", "news_scan",
               "valuation_narrative", "risk_scenarios", "quant_explanation")
_CODE_OUTPUTS = ("resolve_ipo", "load_documents", "offer_terms", "financial_extract", "ratios", "red_flags",
                 "valuation", "historical_analogs", "base_rates", "subscription_demand", "prediction",
                 "gmp_view", "allotment_ev", "axis_assessment")

_SPECS: list[TaskSpec] = [
    # ------------------------------------------------------------------ code tasks
    TaskSpec("resolve_ipo", R.ORCHESTRATOR, "code", "Resolve the IPO",
             "Resolve the query to one IPO row and load its issue facts with provenance.",
             f"{CODE}:resolve_ipo", report_sections=("issue_snapshot",)),
    TaskSpec("load_documents", R.FORENSIC, "code", "Load offer documents",
             "List the ingested DRHP/RHP documents and their segmented sections.",
             f"{CODE}:load_documents", requires=("resolve_ipo",)),
    TaskSpec("offer_terms", R.FORENSIC, "code", "Extract offer terms",
             "Deterministically extract offer terms (price band, lot, sizes, dates, managers) with page quotes.",
             f"{CODE}:offer_terms", requires=("load_documents",), report_sections=("issue_snapshot", "objects")),
    TaskSpec("financial_extract", R.FINANCIAL, "code", "Extract restated financials",
             "Parse the restated financial summary into canonical lines (unit and period recorded).",
             f"{CODE}:financial_extract", requires=("resolve_ipo",), soft=("load_documents",),
             report_sections=("financials",)),
    TaskSpec("ratios", R.FINANCIAL, "code", "Compute financial ratios",
             "Compute ratios with formulas and inputs via the analytics engine.",
             f"{CODE}:ratios", requires=("financial_extract",), report_sections=("financials",)),
    TaskSpec("red_flags", R.RISK, "code", "Evaluate red-flag rules",
             "Run the versioned red-flag rule set over the issue context.",
             f"{CODE}:red_flags", requires=("resolve_ipo",),
             soft=("load_documents", "offer_terms", "financial_extract"), report_sections=("risks",)),
    TaskSpec("valuation", R.VALUATION, "code", "Valuation at the price band",
             "Compute market cap and multiples at the band and compare with the RHP peer set.",
             f"{CODE}:valuation", requires=("financial_extract",), soft=("offer_terms",),
             report_sections=("valuation",)),
    TaskSpec("historical_analogs", R.HISTORICAL, "code", "Find historical analogues",
             "Find comparable past mainboard IPOs (sector, size, era) and their listing outcomes.",
             f"{CODE}:historical_analogs", requires=("resolve_ipo",), report_sections=("historical",)),
    TaskSpec("base_rates", R.HISTORICAL, "code", "Listing base rates",
             "Load historical listing-day base rates from the prediction service.",
             f"{CODE}:base_rates", requires=("resolve_ipo",), report_sections=("historical",)),
    TaskSpec("subscription_demand", R.QUANT, "code", "Subscription demand",
             "Load category-wise subscription snapshots recorded for this IPO.",
             f"{CODE}:subscription_demand", requires=("resolve_ipo",), report_sections=("market_demand",)),
    TaskSpec("prediction", R.QUANT, "code", "Stage-appropriate prediction",
             "Run the prediction service (stages A/B/L) for this IPO.",
             f"{CODE}:prediction", requires=("resolve_ipo",), soft=("subscription_demand",),
             report_sections=("prediction",)),
    TaskSpec("gmp_view", R.QUANT, "code", "Grey-market view (grade D)",
             "Summarise recorded unofficial grey-market quotes, labelled grade D.",
             f"{CODE}:gmp_view", requires=("resolve_ipo",), soft=("prediction",), report_sections=("gmp",)),
    TaskSpec("allotment_ev", R.QUANT, "code", "Allotment-adjusted expected value",
             "Compute retail allotment probability and expected listing value per application.",
             f"{CODE}:allotment_ev", requires=("prediction", "subscription_demand"),
             report_sections=("prediction",)),
    TaskSpec("axis_assessment", R.ORCHESTRATOR, "code", "Axis ratings (rule table)",
             "Rate business quality, valuation, governance and listing outlook with the versioned rule table.",
             f"{CODE}:axis_assessment", requires=("resolve_ipo",),
             soft=("valuation", "red_flags", "prediction", "ratios", "subscription_demand", "financial_extract"),
             report_sections=("verdict",)),
    # ------------------------------------------------------------------ LLM workers (Sonnet / Haiku)
    TaskSpec("drhp_business", R.FORENSIC, "llm", "Business overview (RHP)",
             "Describe the business model, segments, customers and dependencies from the 'Our Business' section.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("load_documents",), soft=("resolve_ipo",),
             inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS, sections=("our_business",), prompt="forensic",
             report_sections=("business",)),
    TaskSpec("drhp_risk_factors", R.FORENSIC, "llm", "Risk factors (RHP)",
             "Identify the material, issuer-specific risk factors (not boilerplate) with page citations.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("load_documents",), soft=("resolve_ipo",),
             inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS, sections=("risk_factors",), prompt="forensic",
             report_sections=("forensic",)),
    TaskSpec("drhp_objects", R.FORENSIC, "llm", "Objects of the issue (RHP)",
             "Assess the use of proceeds: debt repayment, capex, promoter exits, general corporate purposes.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("load_documents",),
             soft=("resolve_ipo", "offer_terms"), inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS,
             sections=("objects_of_the_offer",), prompt="forensic", report_sections=("objects",)),
    TaskSpec("drhp_rpt", R.FORENSIC, "llm", "Related-party transactions (RHP)",
             "Find related-party transactions and their materiality relative to revenue and net worth.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("load_documents",), soft=("resolve_ipo",),
             inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS, sections=("summary",), prompt="forensic",
             report_sections=("forensic",)),
    TaskSpec("drhp_litigation", R.FORENSIC, "llm", "Outstanding litigation (RHP)",
             "Summarise outstanding litigation against the company, promoters and directors, with amounts.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("load_documents",), soft=("resolve_ipo",),
             inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS, sections=("outstanding_litigation",), prompt="forensic",
             report_sections=("forensic",)),
    TaskSpec("drhp_governance", R.FORENSIC, "llm", "Promoters, management & governance (RHP)",
             "Assess promoter background, board independence, management depth and governance concerns.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("load_documents",), soft=("resolve_ipo",),
             inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS, sections=("our_management", "promoters"),
             prompt="forensic", report_sections=("governance",)),
    TaskSpec("financial_interpretation", R.FINANCIAL, "llm", "Financial interpretation",
             "Explain the drivers behind the computed ratios and anomalies using MD&A; do not compute numbers.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("ratios",),
             soft=("load_documents", "red_flags", "financial_extract"), inputs_schema=FOCUS_SCHEMA,
             tools=DOC_TOOLS, sections=("mdna",), prompt="financial", report_sections=("financials",)),
    TaskSpec("industry_analysis", R.INDUSTRY, "llm", "Industry & competition",
             "Assess market size, competition and policy; flag that the RHP industry report is issuer-commissioned.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("resolve_ipo",), soft=("load_documents",),
             inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS, web=True, sections=("industry_overview",),
             prompt="industry", report_sections=("industry",)),
    TaskSpec("news_scan", R.NEWS, "llm", "News scan & claim classification",
             "Find recent news about the issuer and issue; classify each item (fact/reported/opinion/speculation).",
             f"{LLM}:run_news", tier="analyst", weight=3, requires=("resolve_ipo",), inputs_schema=FOCUS_SCHEMA,
             tools=("get_ipo_facts",), web=True, prompt="news", report_sections=("market_demand",)),
    TaskSpec("valuation_narrative", R.VALUATION, "llm", "Valuation narrative & peer critique",
             "Explain the computed multiples versus the RHP peer set and critique the peer selection.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("valuation",),
             soft=("load_documents", "ratios"), inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS,
             sections=("basis_for_offer_price",), prompt="valuation", report_sections=("valuation",)),
    TaskSpec("risk_scenarios", R.RISK, "llm", "Downside scenarios",
             "Build downside scenarios from the red flags and forensic findings, with evidence.",
             f"{LLM}:run_worker", tier="analyst", weight=3, requires=("red_flags",),
             soft=("load_documents", "drhp_risk_factors", "drhp_litigation", "drhp_rpt", "drhp_governance",
                   "drhp_objects", "ratios", "valuation"),
             inputs_schema=FOCUS_SCHEMA, tools=DOC_TOOLS, prompt="risk", report_sections=("risks",)),
    TaskSpec("quant_explanation", R.QUANT, "llm", "Prediction explained",
             "Explain the stage-appropriate prediction, its uncertainty and base rates in plain language.",
             f"{LLM}:run_worker", tier="extractor", weight=2, requires=("prediction",),
             soft=("gmp_view", "allotment_ev", "base_rates", "historical_analogs", "subscription_demand"),
             inputs_schema=FOCUS_SCHEMA, tools=("get_ipo_facts", "base_rates"), prompt="quant", max_tokens=12_000,
             max_turns=6, report_sections=("prediction",)),
    # ------------------------------------------------------------------ verification, synthesis, review
    TaskSpec("verify", R.REVIEWER, "code", "Verify quotes, recompute numbers",
             "Quote-match every cited passage, recompute calculations and flag numbers that disagree.",
             f"{CODE}:verify", weight=2, requires=("resolve_ipo",), soft=_WORKER_LLM + _CODE_OUTPUTS[1:],
             report_sections=("review",)),
    TaskSpec("synthesis", R.ORCHESTRATOR, "llm", "Synthesis (Opus)",
             "Synthesise the verified findings into the executive summary and research verdict narrative.",
             f"{LLM}:run_worker", tier="orchestrator", weight=4, requires=("resolve_ipo",),
             soft=("verify",) + _WORKER_LLM + _CODE_OUTPUTS[1:], inputs_schema=FOCUS_SCHEMA,
             tools=DOC_TOOLS, prompt="synthesis", max_turns=8, report_sections=("executive_summary", "verdict")),
    TaskSpec("independent_review", R.REVIEWER, "llm", "Independent review (Opus, adversarial)",
             "Challenge the synthesis and findings: unsupported claims, gaps, contradictions, overconfidence.",
             f"{LLM}:run_worker", tier="orchestrator", weight=3, requires=("resolve_ipo",),
             soft=("synthesis", "verify") + _WORKER_LLM + _CODE_OUTPUTS[1:], inputs_schema=FOCUS_SCHEMA,
             tools=DOC_TOOLS + ("base_rates",), prompt="reviewer", max_turns=8, report_sections=("review",)),
    TaskSpec("assemble_report", R.ORCHESTRATOR, "code", "Assemble report",
             "Build the 16-section report from task results; sections without results say why.",
             f"{CODE}:assemble_report", requires=("resolve_ipo",),
             soft=("verify", "synthesis", "independent_review") + _WORKER_LLM + _CODE_OUTPUTS[1:]),
    # ------------------------------------------------------------------ discovery run only
    TaskSpec("discover_ipos", R.NEWS, "llm", "Discover open & upcoming mainboard IPOs",
             "Use web search to list currently open and upcoming NSE/BSE mainboard IPOs with sources.",
             f"{LLM}:run_discovery", tier="analyst", weight=4, web=True, prompt="discovery", max_turns=12,
             discovery_only=True),
    TaskSpec("upsert_discovered", R.NEWS, "code", "Record discovered IPOs",
             "Upsert discovered IPOs and their sources; missing fields stay null.",
             f"{CODE}:upsert_discovered", requires=("discover_ipos",), discovery_only=True),
]

CATALOGUE: dict[str, TaskSpec] = {s.task_type: s for s in _SPECS}

# Report section keys (fixed order, 16 sections) -> title.
REPORT_SECTIONS: list[tuple[str, str]] = [
    ("executive_summary", "Executive summary"),
    ("issue_snapshot", "Issue snapshot"),
    ("business", "Business overview"),
    ("industry", "Industry & competition"),
    ("financials", "Financial analysis"),
    ("forensic", "DRHP/RHP forensic findings"),
    ("governance", "Promoters, management & governance"),
    ("objects", "Objects of the issue & offer structure"),
    ("valuation", "Valuation & peers"),
    ("historical", "Historical comparables & base rates"),
    ("market_demand", "Market regime & demand (subscription)"),
    ("gmp", "Grey-market view (unofficial, grade D)"),
    ("prediction", "Prediction & probabilities"),
    ("risks", "Risks & red flags"),
    ("review", "Independent review: unresolved challenges & data gaps"),
    ("verdict", "Research verdict & disclaimer"),
]


def spec(task_type: str) -> TaskSpec:
    try:
        return CATALOGUE[task_type]
    except KeyError:
        raise KeyError(f"unknown task type {task_type!r}") from None


def research_types(mode: str = "full") -> list[str]:
    """Task types a research run may contain, in catalogue order."""
    return [s.task_type for s in _SPECS
            if not s.discovery_only and (mode != "code_only" or s.executor == "code")]


def sections_fed_by(section_key: str) -> list[str]:
    return [s.task_type for s in _SPECS if section_key in s.report_sections]


def describe_for_planner() -> str:
    """Deterministic text description of the catalogue (static, so it caches)."""
    lines = []
    for s in _SPECS:
        if s.discovery_only:
            continue
        lines.append(f"- {s.task_type} [{s.executor}{'/' + s.tier if s.tier else ''}; role={s.role.value}; "
                     f"weight={s.weight:g}] {s.objective} requires={list(s.requires)} "
                     f"may_also_follow={list(s.soft)}")
    return "\n".join(lines)


def _check_acyclic() -> None:
    """The catalogue's allowed-dependency graph must itself be a DAG (so valid plans cannot cycle)."""
    state: dict[str, int] = {}

    def visit(t: str) -> None:
        if state.get(t) == 1:
            raise RuntimeError(f"catalogue dependency cycle through {t}")
        if state.get(t) == 2:
            return
        state[t] = 1
        for d in CATALOGUE[t].allowed_deps:
            if d not in CATALOGUE:
                raise RuntimeError(f"{t} references unknown task type {d}")
            visit(d)
        state[t] = 2

    for t in CATALOGUE:
        visit(t)


_check_acyclic()
