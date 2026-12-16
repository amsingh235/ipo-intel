# agents: research-run runtime (module #5)

This module plans, executes, verifies and reports a research run on one IPO. It does this with a code-defined task graph in which Claude does only the reading and judgement work. Every state the UI shows comes from rows this module writes (`research_run`, `agent_task`, `agent_event`, `llm_call`, `report`). It never runs a timer, writes canned text or invents numbers.

## Entry points (`runtime.py`, BUILD_PLAN §4.4)
```python
llm_configured() -> bool                    # the SDK can resolve credentials; never reveals them
start_run(query, *, ipo_id=None, mode="full"|"code_only"|"external", budget_usd=None, db_url=None) -> run_id
start_discovery(*, db_url=None) -> run_id   # web research for open/upcoming mainboard IPOs
cancel_run(run_id, *, db_url=None) -> "cancelling" | "cancelled" | <terminal status>
recover_stalled(db_url=None) -> int         # API startup: stale running tasks -> stalled; orphaned runs closed
join(run_id, timeout) / planner_of(plan) / create_run(...) / effective_mode(mode)   # helpers
events.emit(session, run_id, type, *, task_id=None, payload) ; events.events_after(session, run_id, after_id, limit)
```

## Architecture
| file | role |
|---|---|
| `catalogue.py` | Typed task catalogue covering the 10 Blueprint roles. Each entry gives: task_type, role, code or llm executor, model tier, params schema, weight, required and soft dependencies, tools, preloaded RHP sections, and the report sections it feeds. 30 research types plus 2 discovery-only types. The allowed-dependency graph is checked to be acyclic at import. |
| `planner.py` | The Opus planner uses structured output (`output_config.format`, with task_type as an enum of catalogue types). `validate_plan` rejects the following, each with a `plan.node_rejected` event: unknown or discovery-only types, invalid or duplicate keys or types, LLM tasks in code_only, unknown or disallowed dependencies, missing required dependency types, cycles (nodes on a cycle only), and nodes that depend on rejected nodes. It then adds the spine (resolve_ipo, verify, assemble_report) and normalises edges. The **rules planner** is used without an LLM, in code_only or external mode, or if the LLM planner fails (the reason is recorded). `run.plan["planner"]` is `"llm"` or `"rules"`. |
| `executor.py` | The DAG executor runs on a thread pool in a background thread; see "Honesty mechanics" below. |
| `context.py` | `RunState` and `TaskContext`: heartbeat, progress (real units), emit, stop checks, the LLM call scope and envelope helpers. |
| `client.py` + `pricing.py` | The Claude wrapper (routing, budget, retries, streaming, recording, refusal) and the single price table. |
| `tasks_code.py` | Deterministic tasks: resolve_ipo, load_documents, offer_terms, financial_extract, ratios, red_flags, valuation, historical_analogs, base_rates, subscription_demand, prediction (A/B/L), gmp_view (grade D), allotment_ev, axis_assessment and verify. They call `documents.service`, `analytics.*` and `ml.service.PredictionService` lazily; a missing function gives "dependency unavailable: module.func: error". |
| `tasks_llm.py` | The worker loop: tools, then a strict `submit_findings` call that becomes an AgentEnvelope. Also news (Sonnet with web_search, then Haiku classification) and discovery (Sonnet with web_search/web_fetch). `build_request` and `build_envelope` are shared with the external worker. |
| `tools.py` | Read-only tools: get_page, search_document, section_text, get_ipo_facts and base_rates. Server tools `web_search_20260318` and `web_fetch_20260318` are added only when `settings().enable_web_research` is set. All document and web text is wrapped in `<untrusted_document>` / `<untrusted_web>` tags, and workers can only read documents attached to the run's IPO. |
| `prompts/` | A common contract (envelope, evidence on every claim, fact / reported / opinion / inference, no invented numbers, untrusted data, research-only language), plus one file per role: planner, synthesis, adversarial reviewer, discovery and the news classifier. System prompts are static so they cache. |
| `verify.py` | The reviewer's code checks; see "Honesty mechanics". |
| `synthesis.py` | Builds the 16-section `Report` (sections JSON, markdown, html), emitting `report.section_ready` per section. |
| `discovery.py` | Upserts discovered IPOs with one Source per URL. Provenance is classified by domain in code. Fields the worker did not see stay null. |
| `external.py` | External-worker mode and its CLI; see below. |

## Model routing and API usage
The tier comes from `settings()`; nothing is set inline:

| tier | model | effort | used for |
|---|---|---|---|
| orchestrator | `claude-opus-5-5` | high | planner, synthesis, independent review |
| analyst | `claude-sonnet-5-5` | medium | RHP sections, financial, industry, news, valuation, risk, discovery |
| extractor | `claude-haiku-5-5` | low | quant explanation, news classification |

How the requests are built:
- **Thinking and effort:** thinking is left at the model default (adaptive), and depth is set with `output_config.effort`. No `thinking.disabled` or `budget_tokens` is sent.
- **Tool choice:** no forced `tool_choice` is sent, because it returns 400 on Opus and Sonnet 5.5. Workers are steered to a `strict` submit tool, and the loop checks the call happened: one nudge, then an honest failure.
- **Ending conditions:** `pause_turn` is resumed (capped at 5). `max_tokens` and `model_context_window_exceeded` fail the task, and nothing partial is kept.
- **Refusals:** `stop_reason == "refusal"` produces a `warning` event and a failed task ("Claude declined …"). No fallback model is configured.
- **Caching:** the static system prompt carries `cache_control`, the preloaded RHP section text is a cached prefix block, and automatic caching covers the growing tool-loop tail. Tools are sorted by name.
- **Streaming:** calls stream when `max_tokens >= 16000`. Every stream event also counts as a heartbeat.
- **Retries:** the SDK retries are off (`max_retries=0`). The module retries 429, 529, 5xx and connection errors itself, with exponential backoff that honours `retry-after`, up to 5 attempts. Each retry is a `warning` event. Auth, permission and spend-limit errors are not retried; they block the remaining LLM tasks of the run.

## Budgets and cost
- Every call writes an `llm_call` row and an `llm.call` event: input, output, cache-read and cache-write tokens, web searches, latency, stop reason, request sha256, and cost from `pricing.py`. The run totals are updated atomically.
- **Before each call:** an estimate (prompt characters / 3 plus up to 8K output tokens) is checked against `budget_usd - cost_usd`. A call that would overrun is not sent, and the task is `blocked` with the reason.
- **After each call:** once the recorded cost reaches the budget, no further LLM task is started. A `budget_exhausted` warning is emitted, the remaining LLM tasks are `blocked`, and the reason goes into `run.error`.
- `monthly_budget_usd` is a soft cap: a warning event only.
- An unknown model is costed at the highest known rate and flagged; it is never costed at zero.

## Honesty mechanics
- **Task lifecycle:** queued → running → succeeded / failed / skipped / blocked / stalled / cancelled. Each change is persisted with a conditional UPDATE first, then an event. Every `task.*` event payload carries `status`, so cancellation, which uses `task.skipped` because there is no cancel event type, still shows `status: "cancelled"`.
- **No key:** every LLM task is `blocked` with "Claude API not configured (set ANTHROPIC_API_KEY)" and is never `running`. Code tasks still run for real.
- **Dependencies:** if a required dependency did not succeed, the task is `skipped` with "dependency '<key>' <status>: <reason>". Soft dependencies only order work.
- **Heartbeats:** these come only from live work: progress calls, tool calls and Claude stream events. The watchdog marks a running task `stalled` after `settings().task_stall_seconds` without one, asks it to stop, and discards any late result with a `late_result_discarded` warning.
- **Progress:** every progress event is in real units (pages, facts, model turns, findings checked, sections). Run progress is the weight of finished tasks over total weight; the API computes it.
- **Cancellation:** queued tasks are cancelled at once, and running tasks stop at their next checkpoint (stream events, tool calls, progress).
- **Verification (`verify.py`):**
  - Each quote is matched with `documents.service.verify_quote`. A mismatch makes the finding `unverified` (evidence `quote_mismatch`) and emits `review.challenge`. A quote found on a different page is corrected, with a challenge plus `review.resolved`.
  - A quote-matched fact or reported claim takes the document's data class.
  - Facts without evidence are dropped; other findings without evidence are downgraded.
  - URL evidence that the task never retrieved is downgraded.
  - Ratios and valuation are recomputed through `analytics` and compared with the stored values.
  - Same-named numbers across tasks (for example, the RHP price band against the IPO record) are compared at a 0.5% tolerance.
- **Report:**
  - Has 16 fixed sections. Any task that did not run produces "Not run: <task> — <status>: <reason>", or "not planned …" if it was never in the plan. No filler is ever inserted.
  - All untrusted text is HTML-escaped.
  - Numbers in the Opus narratives that appear in no task output are flagged as `untraced_number` challenges (a heuristic).
  - The verdict lists the axis ratings first and the rule-derived label last, followed by `contracts.DISCLAIMER`.

## Enabling real Claude runs
Set the key in your shell only, never in a file, `.env` or the database:
```bash
export ANTHROPIC_API_KEY=...        # or `ant auth login` (SDK profile); nothing here reads or logs the value
```
`llm_configured()` then returns True. Runs use the Opus planner and LLM workers, and discovery becomes available. Without a key the system still runs every code task and shows the LLM tasks as blocked.

## External worker (no API key: a Claude Code session does the LLM work)
Start an external run in either of two ways:
- `mode="external"`;
- `mode="full"` with no key configured and `IPO_EXTERNAL_WORKER=1` set.

How the run proceeds:
- Code tasks run for real.
- An LLM task whose dependencies are done becomes `blocked` with "awaiting external Claude Code worker". It turns `running` only when a worker claims it.
- The run status is `awaiting_worker`, or `running` while a task is claimed.
- `verify` runs by itself once the worker-task wave is resolved. `assemble_report` runs on `finish`.
```bash
X="python -m ipo_intel.agents.external [--db-url URL]"
$X start "<name or query>" [--ipo-id N]     # runs the code phase now; prints run_id
$X pending RUN_ID                          # JSON: claimable / running / waiting / deferred tasks with inputs,
                                           #   dependency outputs, document+section refs, envelope schema
$X context RUN_ID TASK_KEY [--json]        # full brief: same system prompt + task message as the API path
$X claim RUN_ID TASK_KEY [--retry]         # -> running, task.started {"executor": "claude_code"}
$X heartbeat RUN_ID TASK_KEY [--note T] [--done N --total M --unit U]
$X tool RUN_ID TASK_KEY get_page '{"document_id": 8, "page": 28}'   # the task's read-only tools (wrapped)
$X submit RUN_ID TASK_KEY ENVELOPE.json    # same pydantic schema + same verifier; '-' reads stdin
$X fail RUN_ID TASK_KEY --reason TEXT
$X finish RUN_ID [--force]                 # unsubmitted LLM tasks -> blocked "no worker submitted"; verify; report
$X status RUN_ID [--json]
```
How submissions and liveness are handled:
- **Envelope:** `ENVELOPE.json` follows the `submit_findings` schema shown by `pending` / `context`. It may also carry `sources: [{url, title}]` for web pages the worker read.
- **Model:** `Executor.model` is `"claude-code-session"`. With `claim --model sonnet|opus|haiku [--effort low|medium|high]` it is `"claude-code-session/<model>[@effort]"`, for example `claude-code-session/opus@low`. The worker reports this label itself; the platform cannot check it, and the workspace says so.
- **Usage is unknown, not zero:** no `llm_call` row is written, event `usage` is null and `envelope.output.usage_known` is false. `contracts.Usage` cannot hold null, so its zero counts mean only "no API calls by this system".
- **Stalls:** a claimed task with no heartbeat for `task_stall_seconds` becomes `stalled`. This is checked on every CLI call and by `recover_stalled()`. Use `claim --retry` to start a new attempt.
- **Errors:** errors are printed as JSON on stderr with exit code 2, and nothing is changed.

## Tests
```bash
cd /home/user/ipo-intel/backend && /home/user/.venv/bin/python -m pytest tests/test_agents*.py -q
```
The tests use the Postgres DB `ipo_intel_t_agents`. A fake Claude transport is injected in the test file only, and code tasks are monkeypatched where a test needs controlled behaviour.

## Known gaps / deliberately not done
- No server-side refusal fallbacks (`fallbacks` beta) and no Batches API: a refusal fails the task honestly.
- `eager_input_streaming` is not set on client tools, so that the API keeps validating strict tool inputs; partial tool input is not rendered.
- The market-regime classifier is not wired in (the report says so). Discovery has no external-worker variant yet.
- Settings overrides made through the API (`PUT /api/settings`) are not seen here; this module reads `config.settings()`.
- The heartbeat watchdog for external tasks runs on observation: on CLI calls and API startup. The API should also call `runtime.recover_stalled()` periodically or on `GET /runs/{id}`.
- Number tracing in narratives is a heuristic: small integers and years are not checked.
