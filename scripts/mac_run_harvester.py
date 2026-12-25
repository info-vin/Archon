"""Generate a launchd calendar entry or run one exclusive 104 harvest on macOS."""

import fcntl
import os
import stat
import sys
from pathlib import Path

import plistlib
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

base = Path.home() / "archon-harvester"
release = Path(__file__).resolve().parents[1]
os.chdir(release)
os.umask(0o077)
if sys.argv[1:] == ["--plist"]:
    workflow = (release / ".github/workflows/hf-restart.yml").read_text()
    [(minute, hour)] = re.findall(
        r"""^\s*- cron: ['"](\d+) (\d+) [*] [*] [*]['"]""", workflow, re.M
    )
    local = datetime(
        2026, 1, 1, int(hour), int(minute), tzinfo=timezone.utc
    ).astimezone(ZoneInfo("Asia/Taipei"))
    label = "local.archon.harvester"
    plistlib.dump(
        {
            "Label": label,
            "ProgramArguments": [
                str(base / "env/bin/python"),
                "-IB",
                str(Path(__file__).resolve()),
                "--run",
            ],
            "StartCalendarInterval": {"Hour": local.hour, "Minute": local.minute},
            "StandardOutPath": str(base / "logs/launchd.log"),
            "StandardErrorPath": str(base / "logs/launchd.err"),
        },
        sys.stdout.buffer,
    )
    sys.exit(0)
if sys.argv[1:] != ["--run"]:
    raise SystemExit("Specify --plist or --run")
state = base / "state"
if (
    state.is_symlink()
    or not state.is_dir()
    or state.stat().st_dev != Path.home().stat().st_dev
    or not os.access(state, os.W_OK)
    or (state / "harvest.sqlite3").is_symlink()
):
    raise SystemExit(f"Unsafe or unavailable harvester storage: {state}")
lock = os.open(
    state / "harvester.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600
)
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    raise SystemExit("Another harvest is running")
os.set_inheritable(lock, True)
config = base / ".env"
info = config.lstat()
if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
    raise SystemExit(f"Expected a private, owner-only file: {config}")
for line in config.read_text().splitlines():
    if not line.strip() or line.lstrip().startswith("#"):
        continue
    key, sep, value = line.partition("=")
    if not sep or key not in {
        "ARCHON_API_URL",
        "ARCHON_INTERNAL_TOKEN",
        "GROK_HARVESTER_KEYWORDS",
        "CRAWLER_104_AREA_CODES",
        "HARVESTER_MAX_TOTAL_JOBS",
        "HARVESTER_AUTO_REPLAY",
    }:
        raise SystemExit("Expected an allowed KEY=value entry in the harvester config")
    os.environ[key] = value.strip()
if "HARVESTER_MAX_TOTAL_JOBS" in os.environ:
    max_total_jobs = os.environ["HARVESTER_MAX_TOTAL_JOBS"]
    if not re.fullmatch(r"[0-9]+", max_total_jobs) or int(max_total_jobs) <= 0:
        raise SystemExit("HARVESTER_MAX_TOTAL_JOBS must be a positive integer")
os.environ["HARVESTER_STATE_DIR"] = str(state)
os.execl(
    sys.executable,
    sys.executable,
    "-IB",
    "scripts/grok_vm_lead_harvester.py",
    "--batch-size",
    "10",
    "--ingest-timeout",
    "180",
)
