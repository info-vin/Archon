"""Regression tests ensuring dotenv loading never overrides explicit process env vars."""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _read_dotenv_override_lines(rel_path: str) -> list[str]:
    text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if "load_dotenv(" in line and "override=True" in line]


def test_entrypoints_do_not_use_override_true() -> None:
    targets = [
        "python/src/server/main.py",
        "python/src/mcp_server/mcp_server.py",
        "scripts/vision_judge.py",
    ]
    offenders = {path: _read_dotenv_override_lines(path) for path in targets if _read_dotenv_override_lines(path)}
    assert offenders == {}, f"load_dotenv(..., override=True) found: {offenders}"


def test_dotenv_override_false_preserves_explicit_env(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("SUPABASE_URL=https://cloud-should-not-win.example.supabase.co\n", encoding="utf-8")
    code = (
        "import os; from dotenv import load_dotenv; "
        f"load_dotenv({str(env_file)!r}, override=False); "
        "print(os.environ['SUPABASE_URL'])"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env={"SUPABASE_URL": "http://127.0.0.1:54321", "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "http://127.0.0.1:54321"
