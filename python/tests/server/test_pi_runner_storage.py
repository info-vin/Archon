"""Exercise the real cron entry point with isolated filesystem and command doubles."""

import os
import subprocess
from pathlib import Path

import pytest

RUNNER = Path(__file__).resolve().parents[3] / "scripts/rpi_run_harvester.sh"


@pytest.mark.parametrize("mounted,locked,expected", [(False, False, 1), (True, True, 0), (True, False, 0)])
def test_storage_and_lock(tmp_path, mounted, locked, expected):
    root = tmp_path / "ssd"
    if mounted:
        root.mkdir()
    log = root / "logs" / "run.log"
    marker = tmp_path / "started"
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts/grok_vm_lead_harvester.py").touch()
    (repo / "scripts/harvest_journal.py").touch()
    for tool, body in {
        "findmnt": 'case "$5" in FSTYPE) echo "$FS";; *) if [ "$3" = "/" ]; then echo root; else echo "$DEVICE"; fi;; esac',
        "mountpoint": f"exit {int(not mounted)}",
        "flock": f"exit {int(locked)}",
        "git": 'case "$3" in rev-parse) echo "$ACTUAL";; diff) exit 0;; *) exit 99;; esac',
        "python": 'if [ "$1" != "-" ]; then echo "$PYTHONDONTWRITEBYTECODE" >> "$MARKER"; fi',
    }.items():
        path = tmp_path / tool
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "FS": "ext4",
        "DEVICE": "external",
        "HARVESTER_STATE_DIR": str(tmp_path),
        "HOME": str(tmp_path),
        "MARKER": str(marker),
        "HARVESTER_SSD_MOUNT": str(root),
        "HARVESTER_LOG_FILE": str(log),
        "HARVESTER_LOCK_FILE": str(tmp_path / "lock"),
        "HARVESTER_REPO_DIR": str(repo),
        "ACTUAL": "a" * 40,
        "HARVESTER_RELEASE_SHA": "a" * 40,
        "HARVESTER_VENV_PY": str(tmp_path / "python"),
    }
    result = subprocess.run(["bash", str(RUNNER)], env=env, capture_output=True, text=True)
    assert result.returncode == expected, result.stderr
    assert marker.exists() == (mounted and not locked)
    if marker.exists():
        assert marker.read_text() == "1\n"
    if not mounted:
        assert not root.exists()
        assert not (tmp_path / "archon-harvester").exists()
    if mounted and not locked:
        for override in ({"FS": "exfat"}, {"DEVICE": "root"}, {"HARVESTER_STATE_DIR": ""}):
            failed = subprocess.run(["bash", str(RUNNER)], env=env | override, capture_output=True, text=True)
            assert failed.returncode == 1 and "HARVESTER_STATE_DIR" in failed.stderr
            assert marker.read_text() == "1\n"
        env["ACTUAL"] = "b" * 40
        rejected = subprocess.run(["bash", str(RUNNER)], env=env, capture_output=True, text=True)
        assert rejected.returncode == 1
        assert "HARVESTER_RELEASE_SHA" in rejected.stderr
        assert marker.read_text() == "1\n"
