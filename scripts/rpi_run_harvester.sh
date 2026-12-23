#!/usr/bin/env bash
# scripts/rpi_run_harvester.sh
# Raspberry Pi runner for the 104 Lead Edge Harvester (no Docker).
# - Loads secrets/overrides from ext4 ~/archon-harvester/.env (chmod 600; never store on exfat SSD).
# - Verifies /mnt/ssd mountpoint before writing logs there (avoids writing into SD card on nofail boot).
# - Runs a pre-provisioned checkout under the deployment lock.
# - Uses flock to prevent overlapping cron executions.

set -euo pipefail

BASE_DIR="${HARVESTER_BASE_DIR:-$HOME/archon-harvester}"
ENV_FILE="${HARVESTER_ENV_FILE:-$BASE_DIR/.env}"

export PYTHONDONTWRITEBYTECODE=1

# Load .env before expanding repo/branch/log defaults so overrides inside .env take effect.
if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
fi

REPO_DIR="${HARVESTER_REPO_DIR:-$BASE_DIR/repo}"
VENV_PY="${HARVESTER_VENV_PY:-$BASE_DIR/.venv/bin/python}"
SSD_MOUNT="${HARVESTER_SSD_MOUNT:-/mnt/ssd}"
LOCK_FILE="${HARVESTER_LOCK_FILE:-/tmp/archon_harvester.lock}"
LOG_FILE="${HARVESTER_LOG_FILE:-$SSD_MOUNT/archon-harvester/logs/harvester.log}"

if ! mountpoint -q "$SSD_MOUNT" || ! python3 - "$SSD_MOUNT" "$LOG_FILE" <<'CHECK_STORAGE'
from pathlib import Path
import sys
root, log = (Path(arg).resolve() for arg in sys.argv[1:])
sys.exit(0 if root in log.parents and root != Path("/") else 1)
CHECK_STORAGE
then
    echo "[ERROR] Harvester needs mounted SSD storage for logs: $SSD_MOUNT" >&2
    exit 1
fi

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "$(date -Iseconds) [WARN] Previous harvester run still active; skipping." >&2
    exit 0
fi

# State must survive a reboot on a dedicated Linux filesystem, never the SD root.
STATE_DIR="${HARVESTER_STATE_DIR:-}"
if [[ -z "$STATE_DIR" || ! -d "$STATE_DIR" || ! -w "$STATE_DIR" ||
      "$(findmnt -n -T "$STATE_DIR" -o FSTYPE)" != ext4 ||
      "$(findmnt -n -T "$STATE_DIR" -o MAJ:MIN)" == "$(findmnt -n -T / -o MAJ:MIN)" ||
      -L "$STATE_DIR/harvest.sqlite3" ]]; then
    echo "[ERROR] HARVESTER_STATE_DIR requires writable independent ext4 storage" >&2
    exit 1
fi
export HARVESTER_STATE_DIR="$STATE_DIR"
REPO_DIR="$(cd "$REPO_DIR" && pwd -P)"
RELEASE_SHA="$(git -C "$REPO_DIR" rev-parse HEAD)"
if [[ ! "$RELEASE_SHA" =~ ^[0-9a-f]{40}$ || "$RELEASE_SHA" != "${HARVESTER_RELEASE_SHA:-}" ]] ||
    ! git -C "$REPO_DIR" diff --quiet HEAD --; then
    echo "[ERROR] Checkout differs from HARVESTER_RELEASE_SHA or contains tracked edits" >&2
    exit 1
fi
if [[ ! -f "$REPO_DIR/scripts/harvest_journal.py" ]]; then
    echo "[ERROR] Release missing scripts/harvest_journal.py; verify sparse checkout" >&2
    exit 1
fi
mkdir -p "$(dirname "$LOG_FILE")"
echo "$(date -Iseconds) [INFO] release=$RELEASE_SHA" >> "$LOG_FILE"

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
