#!/usr/bin/env bash
# scripts/rpi_run_harvester.sh
# Stateless Raspberry Pi runner for the 104 Lead Edge Harvester (no Docker).
# - Loads secrets/overrides from ext4 ~/archon-harvester/.env (chmod 600; never store on exfat SSD).
# - Verifies /mnt/ssd mountpoint before writing logs there (avoids writing into SD card on nofail boot).
# - Auto-updates tracked sparse checkout via git fetch/reset before each run.
# - Uses flock to prevent overlapping cron executions.

set -euo pipefail

BASE_DIR="${HARVESTER_BASE_DIR:-$HOME/archon-harvester}"
ENV_FILE="${HARVESTER_ENV_FILE:-$BASE_DIR/.env}"

mkdir -p "$BASE_DIR"

# Load .env before expanding repo/branch/log defaults so overrides inside .env take effect.
if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
fi

REPO_DIR="${HARVESTER_REPO_DIR:-$BASE_DIR/repo}"
VENV_PY="${HARVESTER_VENV_PY:-$BASE_DIR/.venv/bin/python}"
REPO_URL="${HARVESTER_REPO_URL:-https://github.com/info-vin/Archon.git}"
BRANCH="${HARVESTER_BRANCH:-dev/twins}"
LOCK_FILE="${HARVESTER_LOCK_FILE:-/tmp/archon_harvester.lock}"
LOG_FILE="${HARVESTER_LOG_FILE:-/mnt/ssd/archon-harvester/logs/harvester.log}"

MOUNT_WARN=""
if [[ "$LOG_FILE" == /mnt/ssd/* ]] && ! mountpoint -q /mnt/ssd; then
    LOG_FILE="$BASE_DIR/logs/harvester.log"
    MOUNT_WARN="$(date -Iseconds) [WARN] /mnt/ssd not mounted; falling back log to $LOG_FILE"
fi

mkdir -p "$(dirname "$LOG_FILE")"
if [[ -n "$MOUNT_WARN" ]]; then
    echo "$MOUNT_WARN" >> "$LOG_FILE"
fi

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "$(date -Iseconds) [WARN] Previous harvester run still active; skipping." >> "$LOG_FILE"
    exit 0
fi

SPARSE_PATHS=(
    /scripts/grok_vm_lead_harvester.py
    /scripts/rpi_run_harvester.sh
    /.github/workflows/hf-restart.yml
    /python/src/server/auth/internal_auth.py
    /python/src/server/auth/permissions.py
    /python/src/server/models/auth_models.py
    /python/src/server/schemas/settings.py
    /python/src/server/schemas/scheduler_settings.py
    /python/src/server/config/logfire_config.py
    /python/src/server/services/crawling/clients/job104_client.py
)

EXPECTED_SPARSE="$(printf '%s\n' "${SPARSE_PATHS[@]}")"
if [[ ! -d "$REPO_DIR/.git" ]]; then
    git clone --depth 1 --filter=blob:none --no-checkout --branch "$BRANCH" "$REPO_URL" "$REPO_DIR" >> "$LOG_FILE" 2>&1
    git -C "$REPO_DIR" sparse-checkout init --no-cone >> "$LOG_FILE" 2>&1
    git -C "$REPO_DIR" sparse-checkout set --no-cone "${SPARSE_PATHS[@]}" >> "$LOG_FILE" 2>&1
else
    CURRENT_SPARSE="$(git -C "$REPO_DIR" sparse-checkout list 2>/dev/null || true)"
    if [[ "$CURRENT_SPARSE" != "$EXPECTED_SPARSE" ]]; then
        if ! git -C "$REPO_DIR" sparse-checkout set --no-cone "${SPARSE_PATHS[@]}" >> "$LOG_FILE" 2>&1; then
            echo "$(date -Iseconds) [WARN] sparse-checkout sync failed; continuing with existing checkout." >> "$LOG_FILE"
        fi
    fi
fi

if ! (git -C "$REPO_DIR" fetch --depth 1 origin "$BRANCH" && git -C "$REPO_DIR" reset --hard "origin/$BRANCH") >> "$LOG_FILE" 2>&1; then
    echo "$(date -Iseconds) [WARN] git auto-update failed; continuing with existing checkout." >> "$LOG_FILE"
fi

if [[ ! -x "$VENV_PY" ]]; then
    echo "$(date -Iseconds) [ERROR] Python venv not found at $VENV_PY" >> "$LOG_FILE"
    exit 1
fi

# Keep local crontab schedule aligned with .github/workflows/hf-restart.yml (UTC -> Asia/Taipei, no hardcoded offset).
if ! "$VENV_PY" - "$REPO_DIR/.github/workflows/hf-restart.yml" "$REPO_DIR/scripts/rpi_run_harvester.sh" >> "$LOG_FILE" 2>&1 <<'PY'
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

wf_path = Path(sys.argv[1])
runner_marker = Path(sys.argv[2]).name
if not wf_path.exists():
    print(f"[WARN] Missing workflow SSOT: {wf_path}; keeping existing crontab.")
    sys.exit(0)

text = wf_path.read_text(encoding="utf-8")
m = re.search(r"^\s*-\s*cron:\s*['\"](\d+)\s+(\d+)\s+\*\s+\*\s+\*['\"]", text, re.MULTILINE)
if not m:
    print(f"[WARN] Could not parse daily UTC cron in {wf_path}; keeping existing crontab.")
    sys.exit(0)

utc_min, utc_hour = int(m.group(1)), int(m.group(2))
if not (0 <= utc_min <= 59 and 0 <= utc_hour <= 23):
    print(f"[WARN] Invalid UTC cron hour/minute ({utc_hour}:{utc_min}) in {wf_path}; keeping existing crontab.")
    sys.exit(0)
tpe = datetime(2026, 1, 1, utc_hour, utc_min, tzinfo=timezone.utc).astimezone(ZoneInfo("Asia/Taipei"))
target_expr = f"{tpe.minute} {tpe.hour} * * *"

res = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
lines = res.stdout.splitlines() if res.returncode == 0 else []
updated = False
new_lines = []
for line in lines:
    if runner_marker in line and not line.lstrip().startswith("#"):
        parts = line.split(None, 5)
        if len(parts) == 6:
            current_expr = " ".join(parts[:5])
            if current_expr != target_expr:
                new_lines.append(f"{target_expr} {parts[5]}")
                updated = True
                continue
    new_lines.append(line)

if updated:
    subprocess.run(["crontab", "-"], input="\n".join(new_lines) + "\n", text=True, check=True)
    print(f"[INFO] Synced harvester crontab schedule to {target_expr} (Asia/Taipei) from {wf_path.name}.")
PY
then
    echo "$(date -Iseconds) [WARN] crontab schedule sync failed; continuing with existing schedule." >> "$LOG_FILE"
fi

ARGS=(
    "$REPO_DIR/scripts/grok_vm_lead_harvester.py"
    "--log-file" "$LOG_FILE"
)

if [[ -n "${HARVESTER_LIMIT:-}" ]]; then
    ARGS+=("--limit" "$HARVESTER_LIMIT")
fi
if [[ -n "${HARVESTER_MAX_PAGES:-}" ]]; then
    ARGS+=("--max-pages" "$HARVESTER_MAX_PAGES")
fi
if [[ -n "${HARVESTER_BATCH_SIZE:-}" ]]; then
    ARGS+=("--batch-size" "$HARVESTER_BATCH_SIZE")
fi
if [[ -n "${HARVESTER_MAX_TOTAL_JOBS:-}" ]]; then
    ARGS+=("--max-total" "$HARVESTER_MAX_TOTAL_JOBS")
fi
if [[ -n "${HARVESTER_INGEST_TIMEOUT_SECS:-}" ]]; then
    ARGS+=("--ingest-timeout" "$HARVESTER_INGEST_TIMEOUT_SECS")
fi

# Pass through extra CLI flags (e.g. --dry-run)
if [[ $# -gt 0 ]]; then
    ARGS+=("$@")
fi

exec "$VENV_PY" "${ARGS[@]}" >> "$LOG_FILE" 2>&1
