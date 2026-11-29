import time
from pathlib import Path

from src.server.services.scheduler.jobs import script_audit_helper


def test_find_unreferenced_scripts_uses_git_log_and_keeps_referenced(tmp_path: Path, monkeypatch):
    (tmp_path / "scripts" / "archive").mkdir(parents=True)
    (tmp_path / "Makefile").write_text("run:\n\tpython scripts/active_tool.py\n\tpython scripts/archive/keep_archived.py\n")

    active = tmp_path / "scripts" / "active_tool.py"
    stale_unused = tmp_path / "scripts" / "old_oneoff.py"
    keep_archived = tmp_path / "scripts" / "archive" / "keep_archived.py"
    prune_archived = tmp_path / "scripts" / "archive" / "dead_archived.py"

    for p in (active, stale_unused, keep_archived, prune_archived):
        p.write_text("# script\n")

    old_ts = time.time() - (45 * 86400)
    monkeypatch.setattr(script_audit_helper, "_get_git_last_commit_ts", lambda _root, _rel: old_ts)

    stale_root, prunable_archive = script_audit_helper.find_unreferenced_scripts(tmp_path)

    assert stale_root == ["scripts/old_oneoff.py"]
    assert prunable_archive == ["scripts/archive/dead_archived.py"]
