# Indian IPO Intelligence Platform

A research and education platform for Indian mainboard IPOs (NSE/BSE). It is not investment advice and does not execute trades.

| Doc | What |
|---|---|
| `docs/BLUEPRINT.md` | Strategy, methodology, architecture, roadmap, decisions D1–D10 |
| `docs/M1_REPORT.md` | Milestone 1 results: what the data can and cannot predict |
| `db/schema.sql` | Target PostgreSQL schema (point-in-time, provenance on every fact) |

## Run Milestone 1

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e "backend[dev]"
python scripts/fetch_open_data.py          # downloads the open research dataset (CC BY-NC-SA 4.0)
cd backend && python -m ipo_intel.pipeline  # ingest → validate → features → walk-forward → reports
pytest -q tests
```

Outputs:
- `data/processed/`: canonical Parquet tables and the source registry.
- `data/reports/`: data-quality report, backtest tables, out-of-sample predictions.

## Layout

```
backend/ipo_intel/
  provenance.py        data classes, reliability, source registry
  ingest/ghosh2024.py  open-dataset adapter → canonical tables
  validate.py          data-quality flags
  features.py          point-in-time features (stage A pre-subscription, stage B post-subscription)
  ml/                  models, walk-forward backtest, metrics, conformal probabilities, SHAP
  analysis/            base-rate hypothesis tests, GMP benchmark
  pipeline.py          one-command M1 run
backend/tests/         parser + leakage-invariant tests
db/schema.sql          production schema
frontend/              (M3) Next.js terminal UI
```

## Data licence note
The M1 dataset (Ghosh et al. 2024, arXiv:2412.16174) is **non-commercial** (CC BY-NC-SA 4.0) and third-party (reliability C). It is used to develop the methodology and will be replaced by official or licensed sources (decision D1).
