# Runbook: run the platform and study upcoming IPOs

> Research and education only. Not investment advice. The platform never executes trades.

## 0. Cloud sessions (Claude Code on the web)
Start sessions on the personal cloud environment **`ipo-intel`**. Its setup script runs `scripts/session_up.sh --prepare`, which:
- installs the pinned dependencies;
- loads the vendored open data into a local Postgres;
- trains the models;
- builds the web app.

Its network also allows `www.sebi.gov.in`, for official RHP PDFs.

Then type `/research-ipo <company name>` (`.claude/skills/research-ipo/SKILL.md`). The research is done by that Claude Code session on your own account, so no API key is needed, and the report is committed to `research/`.

**Launcher page (name in, research out).** A private claude.ai page, "IPO Intel launcher", has one name box.
- **What Start does:** it fires the scheduled task "IPO Intel: research an IPO" through the Claude Code Remote connector. That task starts a fresh session on this environment, on Sonnet 5.5. The task is fire-only (no schedule) and sends a push notification when the run ends.
- **What the session does:**
  - clones the repo itself, because scheduled sessions start without a checkout, so the environment's setup script has nothing to prepare;
  - runs the skill;
  - pushes the report to a `research/<company>-<date>` branch.
- **Pushing is blocked for now.** Verified by the self-test of 2026-12-16: the git proxy refuses the push because the repository is not in the scheduled session's sources, and `add_repo` is not callable there. Until the repo is attached to the scheduled task, the session keeps the report another way: the whole report goes in its final reply, plus a private page if it can publish one.
- **Models:** the skill escalates to Opus 5.5 at low effort only in the cases listed under "Models" in the skill.
- **Visual page:** `python -m ipo_intel.agents.external visual <run_id>` writes `.run/visual/run<id>.html`. It shows:
  - the verdict with a probability meter;
  - base rates and analogs;
  - RHP financials, valuation, axis ratings and red flags;
  - the agent workspace timeline;
  - the full report.

  Sessions publish it as a private page at the start, after each wave and at the end, so the run can be watched as it builds.
- **Verdict line:** every report, page and final reply ends with the verdict line, which code builds by `synthesis.verdict`:
  - the summary axis label;
  - P(listing-day open above the issue price), from the latest stage that passed its gate, else the stage A base rate, labelled as such.
- **Self-test:** type `selftest` instead of a name. The session then only checks clone, bring-up, health and push access.
- **Model labels:** each worker task records the model that did it, `claude-code-session/<model>[@effort]`. The worker reports this label itself.


## 1. Start everything

**Prerequisites:**
- Python 3.13 venv with the backend installed: `pip install -e "backend[dev]"` plus the packages in `deploy/backend.Dockerfile`.
- Node 22.
- Postgres 16 with user `ipo` / password `ipo` and a database `ipo_intel`. Override the connection with `IPO_DATABASE_URL`.

```bash
scripts/dev_up.sh
```
On the first run this fetches the open dataset, loads Postgres, runs the walk-forward study and trains the models (about 1–3 minutes). It then starts:
- the API on **:8000**
- the web terminal on **:3000**

To start only the servers on later runs:
```bash
SKIP_LOAD=1 SKIP_TRAIN=1 scripts/dev_up.sh
```

**Docker** (`docker compose up --build`): `docker-compose.yml` is provided but was not tested in the build container, because no Docker daemon was available there.

## 2. Turn on the AI agents (Claude API)
Agents run only with a key from your own Anthropic Console account. Export it in the shell that starts the API:
```bash
export ANTHROPIC_API_KEY=...   # never put it in a file in the repo, never paste it into the UI
```
- **Without a key:** every LLM task is shown as **blocked** with that reason. Code tasks still run for real: ratios, red flags, valuation, predictions and analogues.
- **Budgets:** Settings page, or `IPO_RUN_BUDGET_USD` (default $10/run) and `IPO_MONTHLY_BUDGET_USD`.
- **Model routing** (env `IPO_MODEL_*`):

| Role | Model |
|---|---|
| Orchestrator, synthesis, review | claude-opus-5-5 |
| Section analysis | claude-sonnet-5-5 |
| Bulk extraction and classification | claude-haiku-5-5 |

## 3. Study an upcoming IPO (the workflow)
1. **Get it into the pipeline.**
   - *Automatic (needs key):* Pipeline → **Discover upcoming IPOs**. A web-research agent lists current and upcoming NSE/BSE mainboard issues and cites a source URL for every field. Fields it cannot source stay empty.
   - *Manual:* Pipeline → **Add upcoming IPO**. Enter dates, price band, lot size and issue size. Manual rows are tagged `unverified`.
2. **Attach the RHP.** On the company page, open the **Add data** tab and upload the PDF. The platform:
   - splits it into ICDR sections;
   - extracts offer terms with page-cited quotes;
   - attempts the restated-financials table.

   Download the RHP yourself from the SEBI, exchange or BRLM website; the platform does not scrape those sites.
3. **Run research.** Click "research this IPO", or go to Research New IPO. Watch the **Live Agent Workspace**:
   - every node is a real task;
   - progress is the share of finished task weight;
   - stalled, blocked and failed tasks are shown with their reasons.
4. **During and after the subscription window**, add subscription snapshots on the company page → **Add data** (category-wise; the exchange's end-of-issue figure is the *final* reading, entered without a day number). **Stage B** (post-subscription distribution) appears once the final total is present.
5. **Listing eve.** Add GMP quotes on **Add data**. Include tracker, date and timing, and record each tracker separately.
   - **Stage L** appears: a GMP-anchored distribution calibrated on GMP's historical errors.
   - GMP is always shown as an unofficial grade-D quote, with staleness and tracker-count warnings.
6. **Read the report** (16 sections). Sections whose tasks did not run say "Not run: reason".

## 4. What each prediction stage means (from the out-of-sample walk-forward)

| Stage | When | What you get | Why |
|---|---|---|---|
| A | Before subscription opens | Base rates (trailing 5 years) and analogues. No point forecast | No pre-subscription model beat base rates (CRPS and Brier CIs). Trailing-5y base rates beat all-history ones |
| B | After the final subscription | Median, 80% band and probabilities from issue terms plus final subscription | Brier skill vs base rates 0.25 (CI 0.16–0.33). 80% band covered 77.6% |
| L | Listing eve, GMP known | GMP-anchored distribution | It beats Stage B on the same IPOs. A GMP error-correction model failed its gate, so GMP stays the anchor |

The full tables, gates and model cards are on the Model Performance page and in `data/reports/ml_v2.json`.

## 5. Retrain
```bash
cd backend
python -m ipo_intel.ml.train --db-url "$IPO_DATABASE_URL"
```
Retraining reruns every gate mechanically and re-registers the models. Retrain after loading more data, especially licensed 2024+ history.

## 6. Load licensed data (decision D1)
Map the vendor export to the canonical CSVs in `docs/DATA_SPEC.md`, then run:
```bash
python scripts/load_db.py --vendor /path/to/export --vendor-name "<vendor>" --license-note "<licence ref>"
```
Invalid rows are rejected with reasons; nothing invalid is inserted.

## 7. Tests
```bash
cd backend
python -m pytest -q
```

## 8. Regenerate `db/schema.sql`
It is generated from the ORM (`backend/ipo_intel/db/models.py`). Edit the ORM, then rerun the generator snippet in the integration commit, or compile the models with `sqlalchemy.schema.CreateTable`.
