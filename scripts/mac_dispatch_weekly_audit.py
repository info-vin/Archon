#!/usr/bin/env python3
"""Stdlib-only Mac mini dispatcher for weekly-tech-debt-audit.yml (workflow_dispatch)."""

from __future__ import annotations

import json
import os
import stat
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
DEFAULT_ENV_PATH = Path.home() / "archon-harvester" / ".env"
DEFAULT_REPO = "info-vin/Archon"
DEFAULT_WORKFLOW = "weekly-tech-debt-audit.yml"
DEFAULT_REF = "dev/twins"
ALLOWED_KEYS = frozenset({"GITHUB_DISPATCH_TOKEN", "GITHUB_DISPATCH_REF"})


def load_dispatch_config(env_path: Path) -> tuple[str, str]:
    """Read GITHUB_DISPATCH_TOKEN and optional GITHUB_DISPATCH_REF from a private owner-only file."""
    info = env_path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SystemExit(f"Expected a private, owner-only file: {env_path}")
    values: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, sep, value = stripped.partition("=")
        if sep and key in ALLOWED_KEYS:
            values[key] = value.strip()
    token = values.get("GITHUB_DISPATCH_TOKEN", "")
    if not token:
        raise SystemExit(f"Missing GITHUB_DISPATCH_TOKEN in {env_path}")
    ref = values.get("GITHUB_DISPATCH_REF") or DEFAULT_REF
    return token, ref


def dispatch_workflow(*, repo: str, workflow: str, ref: str, token: str) -> int:
    """Trigger workflow_dispatch without inputs (weekly-tech-debt-audit.yml defines no inputs)."""
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches"
    body = json.dumps({"ref": ref}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Archon-Mini-Weekly-Audit-Dispatch",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"GitHub workflow_dispatch failed (HTTP {exc.code})") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"GitHub workflow_dispatch network error: {type(exc.reason).__name__}") from None


def main() -> int:
    env_path = Path(os.environ.get("ARCHON_DISPATCH_ENV", str(DEFAULT_ENV_PATH)))
    token, ref = load_dispatch_config(env_path)
    ts = datetime.now(TAIPEI_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")
    try:
        status = dispatch_workflow(
            repo=DEFAULT_REPO,
            workflow=DEFAULT_WORKFLOW,
            ref=ref,
            token=token,
        )
    except RuntimeError as exc:
        print(f"[{ts}] ERROR: {exc}", file=sys.stderr)
        return 1
    if status != 204:
        print(f"[{ts}] ERROR: Unexpected HTTP {status} from GitHub workflow_dispatch", file=sys.stderr)
        return 1
    print(f"[{ts}] Dispatched {DEFAULT_WORKFLOW} on ref={ref} (HTTP {status})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
