#!/usr/bin/env bash
# Idempotent bring-up for a fresh (or warm) machine. Each step is skipped when already done.
#
#   scripts/session_up.sh --prepare   install deps, init + load Postgres, train models, build web; then STOP
#                                     Postgres (used by the cloud setup script: no daemons left behind)
#   scripts/session_up.sh             same checks, then start Postgres, API (:8000) and web (:3000)
#   scripts/session_up.sh --api-only  start Postgres + API, no web server
#
# Overrides (mainly for testing): IPO_VENV, IPO_PGDATA, IPO_PGPORT, IPO_SKIP_WEB=1
# No secrets are read or written here. ANTHROPIC_API_KEY is optional and only ever comes from the environment.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-}"
VENV="${IPO_VENV:-$ROOT/.venv}"
# Outside the checkout: the postgres user must be able to traverse every parent directory.
PGDATA="${IPO_PGDATA:-/var/lib/postgresql/ipo-intel}"
PGPORT="${IPO_PGPORT:-5432}"
PGBIN="$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1 || true)"
DB_URL="postgresql+psycopg://ipo:ipo@localhost:${PGPORT}/ipo_intel"
RUN="$ROOT/.run"; mkdir -p "$RUN"
log() { printf '[session_up] %s\n' "$*"; }

# ---- 1. Python environment (pinned)
if [[ ! -x "$VENV/bin/python" ]]; then
  log "creating venv $VENV"
  python3 -m venv "$VENV"
fi
if ! "$VENV/bin/python" -c "import ipo_intel, lightgbm, catboost, fastapi, pymupdf" 2>/dev/null; then
  log "installing pinned Python packages"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q -r "$ROOT/backend/requirements.lock"
  "$VENV/bin/pip" install -q --no-deps -e "$ROOT/backend[dev]"
fi
PY="$VENV/bin/python"

# ---- 2. Postgres (local, trust auth on localhost; development only)
if [[ -z "$PGBIN" ]]; then
  log "installing postgresql"
  apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq postgresql >/dev/null
  PGBIN="$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -1)"
fi
id postgres >/dev/null 2>&1 || useradd -r -m postgres
as_pg() { if [[ "$(id -un)" == "postgres" ]]; then bash -c "$1"; else su postgres -c "$1"; fi; }
if [[ ! -f "$PGDATA/PG_VERSION" ]]; then
  log "initdb $PGDATA"
  mkdir -p "$PGDATA" && chown postgres "$(dirname "$PGDATA")" "$PGDATA"
  as_pg "$PGBIN/initdb -D '$PGDATA' -U postgres --auth=trust >/dev/null"
fi
pg_running() { "$PGBIN/pg_isready" -h localhost -p "$PGPORT" >/dev/null 2>&1; }
if ! pg_running; then
  log "starting postgres on :$PGPORT"
  as_pg "$PGBIN/pg_ctl -D '$PGDATA' -l '$PGDATA/server.log' -o '-p $PGPORT -k /tmp' -w start >/dev/null"
fi
psql_pg() { as_pg "psql -h /tmp -p $PGPORT -U postgres -Atc \"$1\""; }
[[ "$(psql_pg "select 1 from pg_roles where rolname='ipo'")" == "1" ]] || psql_pg "create role ipo login password 'ipo' createdb"
[[ "$(psql_pg "select 1 from pg_database where datname='ipo_intel'")" == "1" ]] || psql_pg "create database ipo_intel owner ipo"

# ---- 3. Data (vendored open datasets -> Postgres), idempotent
n_ipo="$(psql_pg "select count(*) from ipo" 2>/dev/null || echo 0)"
if [[ "${n_ipo:-0}" -lt 400 ]]; then
  log "loading open datasets into Postgres"
  "$PY" "$ROOT/scripts/load_db.py" --db-url "$DB_URL" --create --ghosh --iposcouter >/dev/null
fi

# ---- 4. Models (walk-forward study + production fit + registry), when artefacts or registry rows are missing
if [[ ! -f "$ROOT/data/models/listing_gain_B_lean_v2/model.joblib" || ! -f "$ROOT/data/reports/ml_v2.json" \
      || "$(psql_pg "select count(*) from model_version" 2>/dev/null || echo 0)" == "0" ]]; then
  log "training models (walk-forward study, ~1-3 min)"
  (cd "$ROOT/backend" && "$PY" -m ipo_intel.ml.train --db-url "$DB_URL" > "$RUN/train.log" 2>&1)
fi

# ---- 5. Web terminal build
if [[ -z "${IPO_SKIP_WEB:-}" ]]; then
  if [[ ! -d "$ROOT/frontend/node_modules" ]]; then log "npm ci"; (cd "$ROOT/frontend" && npm ci --silent --no-audit --no-fund); fi
  if [[ ! -f "$ROOT/frontend/.next/BUILD_ID" ]]; then log "building web terminal"; (cd "$ROOT/frontend" && npm run build --silent >/dev/null); fi
fi

if [[ "$MODE" == "--prepare" ]]; then
  as_pg "$PGBIN/pg_ctl -D '$PGDATA' -m fast stop >/dev/null" || true
  log "prepared (postgres stopped; run scripts/session_up.sh to start services)"
  exit 0
fi

# ---- 6. Services
port_up() { curl -s -o /dev/null "http://127.0.0.1:$1" 2>/dev/null; }
if ! port_up 8000; then
  log "starting API on :8000"
  # exec + redirect on the subshell itself: the server inherits no caller stdout (a `| tail` would never end)
  # and the pid file holds the server's own pid.
  (cd "$ROOT/backend" && export IPO_DATABASE_URL="$DB_URL" \
     && exec nohup "$PY" -m uvicorn ipo_intel.api.main:app --host 127.0.0.1 --port 8000) \
     > "$RUN/api.log" 2>&1 < /dev/null &
  echo $! > "$RUN/api.pid"
  for _ in $(seq 1 60); do curl -sf http://127.0.0.1:8000/api/health >/dev/null && break; sleep 1; done
fi
if [[ "$MODE" != "--api-only" && -z "${IPO_SKIP_WEB:-}" ]] && ! port_up 3000; then
  log "starting web terminal on :3000"
  (cd "$ROOT/frontend" && exec nohup npx next start -p 3000) > "$RUN/web.log" 2>&1 < /dev/null &
  echo $! > "$RUN/web.pid"
fi
log "API $(curl -sf http://127.0.0.1:8000/api/health >/dev/null && echo up || echo DOWN) http://127.0.0.1:8000  | logs: $RUN"
