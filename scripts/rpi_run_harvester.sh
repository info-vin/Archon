#!/usr/bin/env bash
# scripts/rpi_run_harvester.sh
# Stateless Raspberry Pi runner for the 104 Lead Edge Harvester (no Docker).
# - Loads secrets from ext4 ~/archon-harvester/.env (chmod 600; never store on exfat SSD).
# - Auto-updates tracked sparse checkout via git pull before each run.
# - Uses flock to prevent overlapping cron executions.
# - Writes persistent logs to /mnt/ssd/archon-harvester/logs (configurable via HARVESTER_LOG_FILE).

set -euo pipefail

BASE_DIR="${HARVESTER_BASE_DIR:-$HOME/archon-harvester}"
ENV_FILE="${HARVESTER_ENV_FILE:-$BASE_DIR/.env}"
REPO_DIR="${HARVESTER_REPO_DIR:-$BASE_DIR/repo}"
VENV_PY="${HARVESTER_VENV_PY:-$BASE_DIR/.venv/bin/python}"
REPO_URL="${HARVESTER_REPO_URL:-https://github.com/info-vin/Archon.git}"
BRANCH="${HARVESTER_BRANCH:-dev/twins}"
LOG_FILE="${HARVESTER_LOG_FILE:-/mnt/ssd/archon-harvester/logs/harvester.log}"
LOCK_FILE="${HARVESTER_LOCK_FILE:-/tmp/archon_harvester.lock}"

mkdir -p "$BASE_DIR" "$(dirname "$LOG_FILE")"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "$(date -Iseconds) [WARN] Previous harvester run still active; skipping." >> "$LOG_FILE"
    exit 0
fi

if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
fi

if [[ ! -d "$REPO_DIR/.git" ]]; then
    git clone --depth 1 --filter=blob:none --sparse --branch "$BRANCH" "$REPO_URL" "$REPO_DIR" >> "$LOG_FILE" 2>&1
    git -C "$REPO_DIR" sparse-checkout set scripts python/src/server/auth python/src/server/models python/src/server/schemas python/src/server/config python/src/server/services/crawling/clients >> "$LOG_FILE" 2>&1
else
    if ! (git -C "$REPO_DIR" fetch --depth 1 origin "$BRANCH" && git -C "$REPO_DIR" reset --hard "origin/$BRANCH") >> "$LOG_FILE" 2>&1; then
        echo "$(date -Iseconds) [WARN] git auto-update failed; continuing with existing checkout." >> "$LOG_FILE"
    fi
fi

if [[ ! -x "$VENV_PY" ]]; then
    echo "$(date -Iseconds) [ERROR] Python venv not found at $VENV_PY" >> "$LOG_FILE"
    exit 1
fi

ARGS=(
    "$REPO_DIR/scripts/grok_vm_lead_harvester.py"
    "--limit" "${HARVESTER_LIMIT:-10}"
    "--max-pages" "${HARVESTER_MAX_PAGES:-1}"
    "--batch-size" "${HARVESTER_BATCH_SIZE:-25}"
    "--log-file" "$LOG_FILE"
)

if [[ -n "${HARVESTER_MAX_TOTAL_JOBS:-}" ]]; then
    ARGS+=("--max-total" "$HARVESTER_MAX_TOTAL_JOBS")
fi

# Pass through extra CLI flags (e.g. --dry-run)
if [[ $# -gt 0 ]]; then
    ARGS+=("$@")
fi

exec "$VENV_PY" "${ARGS[@]}"
