"""Generate a launchd calendar entry, run one exclusive 104 harvest, or pass through audited admin ops on macOS."""

import argparse
import fcntl
import os
import plistlib
import re
import stat
import sys
from pathlib import Path

_RELEASE_ROOT = Path(__file__).resolve().parents[1]
if str(_RELEASE_ROOT) not in sys.path:
    sys.path.insert(0, str(_RELEASE_ROOT))

from scripts.harvester_schedule_ssot import (  # noqa: E402
    parse_hf_restart_schedule_taipei,
    scheduled_run_env_overrides,
)

FIXED_BATCH_SIZE = "10"
FIXED_INGEST_TIMEOUT = "180"
ALLOWED_ENV_KEYS = {
    "ARCHON_API_URL",
    "ARCHON_INTERNAL_TOKEN",
    "GROK_HARVESTER_KEYWORDS",
    "CRAWLER_104_AREA_CODES",
    "HARVESTER_MAX_TOTAL_JOBS",
    "HARVESTER_AUTO_REPLAY",
    "GITHUB_DISPATCH_TOKEN",
    "GITHUB_DISPATCH_REF",
}


def scheduled_run_env_defaults(argv: list[str]) -> dict[str, str]:
    """Return mandatory scheduled HF wait settings ONLY for LaunchAgent --run (never manual admin ops)."""
    return scheduled_run_env_overrides(argv)


def build_child_args(argv: list[str]) -> list[str]:
    """Validate allowed CLI modes and block any arbitrary path/destination/batch overrides."""
    if argv == ["--run"]:
        return [
            "scripts/grok_vm_lead_harvester.py",
            "--batch-size",
            FIXED_BATCH_SIZE,
            "--ingest-timeout",
            FIXED_INGEST_TIMEOUT,
        ]
    if argv[:1] == ["--isolate-pending"]:
        p = argparse.ArgumentParser(prog="mac_run_harvester.py --isolate-pending", add_help=False)
        p.add_argument("--isolate-pending", action="store_true")
        p.add_argument("--run-id", required=True)
        p.add_argument("--batch-id", required=True)
        p.add_argument("--audit-reason", required=True)
        try:
            ns, extra = p.parse_known_args(argv)
        except SystemExit as exc:
            raise SystemExit("Invalid --isolate-pending arguments") from exc
        if extra or not ns.run_id.strip() or not ns.batch_id.strip() or not ns.audit_reason.strip():
            raise SystemExit("Disallowed or missing arguments for --isolate-pending")
        return [
            "scripts/grok_vm_lead_harvester.py",
            "--isolate-pending",
            "--run-id",
            ns.run_id,
            "--batch-id",
            ns.batch_id,
            "--audit-reason",
            ns.audit_reason,
            "--ingest-timeout",
            FIXED_INGEST_TIMEOUT,
        ]
    if argv[:1] == ["--resume-unsent"]:
        p = argparse.ArgumentParser(prog="mac_run_harvester.py --resume-unsent", add_help=False)
        p.add_argument("--resume-unsent", action="store_true")
        p.add_argument("--run-id", required=True)
        try:
            ns, extra = p.parse_known_args(argv)
        except SystemExit as exc:
            raise SystemExit("Invalid --resume-unsent arguments") from exc
        if extra or not ns.run_id.strip():
            raise SystemExit("Disallowed or missing arguments for --resume-unsent")
        return [
            "scripts/grok_vm_lead_harvester.py",
            "--resume-unsent",
            "--run-id",
            ns.run_id,
            "--batch-size",
            FIXED_BATCH_SIZE,
            "--ingest-timeout",
            FIXED_INGEST_TIMEOUT,
        ]
    if argv[:1] == ["--close-isolated-batch"]:
        p = argparse.ArgumentParser(prog="mac_run_harvester.py --close-isolated-batch", add_help=False)
        p.add_argument("--close-isolated-batch", action="store_true")
        p.add_argument("--run-id", required=True)
        p.add_argument("--batch-id", required=True)
        p.add_argument("--audit-reason", required=True)
        try:
            ns, extra = p.parse_known_args(argv)
        except SystemExit as exc:
            raise SystemExit("Invalid --close-isolated-batch arguments") from exc
        if extra or not ns.run_id.strip() or not ns.batch_id.strip() or not ns.audit_reason.strip():
            raise SystemExit("Disallowed or missing arguments for --close-isolated-batch")
        return [
            "scripts/grok_vm_lead_harvester.py",
            "--close-isolated-batch",
            "--run-id",
            ns.run_id,
            "--batch-id",
            ns.batch_id,
            "--audit-reason",
            ns.audit_reason,
            "--ingest-timeout",
            FIXED_INGEST_TIMEOUT,
        ]
    raise SystemExit("Specify --plist, --run, --isolate-pending, --resume-unsent, or --close-isolated-batch")


base = Path.home() / "archon-harvester"
release = _RELEASE_ROOT
if __name__ == "__main__":
    os.chdir(release)
    os.umask(0o077)
    if sys.argv[1:] == ["--plist"]:
        sched_hour, sched_minute = parse_hf_restart_schedule_taipei(release)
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
                "StartCalendarInterval": {"Hour": sched_hour, "Minute": sched_minute},
                "StandardOutPath": str(base / "logs/launchd.log"),
                "StandardErrorPath": str(base / "logs/launchd.err"),
            },
            sys.stdout.buffer,
        )
        sys.exit(0)
    child_args = build_child_args(sys.argv[1:])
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
    os.environ["HARVESTER_LOCK_FD"] = str(lock)
    config = base / ".env"
    info = config.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SystemExit(f"Expected a private, owner-only file: {config}")
    for line in config.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in ALLOWED_ENV_KEYS:
            raise SystemExit("Expected an allowed KEY=value entry in the harvester config")
        os.environ[key] = value.strip()
    if "HARVESTER_MAX_TOTAL_JOBS" in os.environ:
        max_total_jobs = os.environ["HARVESTER_MAX_TOTAL_JOBS"]
        if not re.fullmatch(r"[0-9]+", max_total_jobs) or int(max_total_jobs) <= 0:
            raise SystemExit("HARVESTER_MAX_TOTAL_JOBS must be a positive integer")
    for env_key, env_val in scheduled_run_env_defaults(sys.argv[1:]).items():
        os.environ[env_key] = env_val
    os.environ["HARVESTER_STATE_DIR"] = str(state)
    os.execl(
        sys.executable,
        sys.executable,
        "-IB",
        *child_args,
    )
