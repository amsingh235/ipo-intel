#!/usr/bin/env bash
# One-command local bring-up (tested): Postgres must be running and reachable via IPO_DATABASE_URL.
#   scripts/dev_up.sh            -> create tables, load open data, train models, start API (:8000) + web (:3000)
#   SKIP_LOAD=1 SKIP_TRAIN=1 scripts/dev_up.sh   -> just start the servers
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PY:-python}"
DB="${IPO_DATABASE_URL:-postgresql+psycopg://ipo:ipo@localhost:5432/ipo_intel}"
LOG="${LOG_DIR:-$ROOT/.run}"; mkdir -p "$LOG"

if [[ -z "${SKIP_LOAD:-}" ]]; then
  if [[ ! -f "$ROOT/data/processed/ipo_issue.parquet" ]]; then
    echo "[1/4] fetching + parsing the open historical dataset (Ghosh et al. 2024, CC BY-NC-SA 4.0)"
    "$PY" "$ROOT/scripts/fetch_open_data.py"
    (cd "$ROOT/backend" && "$PY" -m ipo_intel.pipeline)
  fi
  echo "[2/4] loading the database"
  "$PY" "$ROOT/scripts/load_db.py" --db-url "$DB" --create --ghosh --iposcouter
fi
if [[ -z "${SKIP_TRAIN:-}" ]]; then
  echo "[3/4] walk-forward study + model training (about 1-3 min)"
  (cd "$ROOT/backend" && "$PY" -m ipo_intel.ml.train --db-url "$DB")
fi
echo "[4/4] starting API on :8000 and web terminal on :3000 (logs in $LOG)"
(cd "$ROOT/backend" && IPO_DATABASE_URL="$DB" nohup "$PY" -m uvicorn ipo_intel.api.main:app --port 8000 > "$LOG/api.log" 2>&1 & echo $! > "$LOG/api.pid")
if [[ ! -d "$ROOT/frontend/.next" ]]; then (cd "$ROOT/frontend" && npm ci && npm run build); fi
(cd "$ROOT/frontend" && nohup npx next start -p 3000 > "$LOG/web.log" 2>&1 & echo $! > "$LOG/web.pid")
echo "API  http://localhost:8000/api/health"
echo "Web  http://localhost:3000"
echo "Stop: kill \$(cat $LOG/api.pid) \$(cat $LOG/web.pid)"
