"""Case D isolated tests: lightweight stdlib web_health_check retries, honest schedule offset/gap reporting, and workflow hygiene."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def test_case_d_ui_health_check_workflow_is_lightweight_preserves_feat_twins_and_adds_guards() -> None:
    """ui-health-check.yml drops heavy uv sync, preserves original feat/twins push without dev/twins expansion or paths narrowing, and adds timeout/concurrency."""
    wf = (_REPO_ROOT / ".github/workflows/ui-health-check.yml").read_text(encoding="utf-8")
    assert "uv sync --group all" not in wf
    assert "astral-sh/setup-uv" not in wf
    assert "branches: [ feat/twins ]" in wf
    assert "dev/twins" not in wf
    assert "paths:" not in wf
    assert "cron: '17 * * * *'" in wf
    assert "timeout-minutes:" in wf
    assert "concurrency:" in wf
    assert "python3 scripts/web_health_check.py" in wf


def test_case_d_web_health_check_runs_stdlib_only_under_isolated_python() -> None:
    """scripts/web_health_check.py must have zero third-party or src.* imports (runnable with python3 -IB)."""
    proc = subprocess.run(
        [sys.executable, "-IB", str(_REPO_ROOT / "scripts/web_health_check.py"), "--help"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Web UI Health Check" in proc.stdout


def test_case_d_web_health_check_retries_network_timeout_and_5xx_and_reports_honest_timing() -> None:
    """Transient URLError/TimeoutError/503 retries succeed; modulo offset is explicitly labeled; consecutive gap measures multi-hour skips."""
    from scripts.web_health_check import (
        check_all_urls,
        compute_consecutive_run_gap_minutes,
        compute_offset_from_latest_minute_17,
    )

    attempts: dict[str, int] = {"a": 0, "b": 0}
    sleeps: list[float] = []

    def _opener(url: str, timeout: float) -> int:
        assert timeout > 0
        key = "a" if url.endswith("/a") else "b"
        attempts[key] += 1
        if key == "a" and attempts[key] == 1:
            raise URLError("transient dns blip")
        if key == "a" and attempts[key] == 2:
            raise TimeoutError("transient read timeout")
        if key == "b" and attempts[key] == 1:
            raise HTTPError(url, 503, "Service Unavailable", hdrs=None, fp=None)  # type: ignore[arg-type]
        return 200

    report = check_all_urls(
        ["https://example.invalid/a", "https://example.invalid/b"],
        opener=_opener,
        max_retries=3,
        initial_delay=0.5,
        sleep_fn=sleeps.append,
        now_utc=datetime(2027, 1, 2, 7, 47, 0, tzinfo=UTC),
        event_name="schedule",
        previous_success_utc=datetime(2027, 1, 2, 3, 17, 0, tzinfo=UTC),
    )
    assert report["ok"] is True
    assert attempts == {"a": 3, "b": 2}
    assert len(sleeps) == 3
    assert report["offset_from_latest_minute_17_minutes"] == 30.0
    assert "most recent :17" in report["offset_metric_note"]
    assert report["minutes_since_previous_success"] == 270.0
    assert compute_offset_from_latest_minute_17(datetime(2027, 1, 2, 3, 17, 0, tzinfo=UTC)) == 0.0
    assert compute_offset_from_latest_minute_17(datetime(2027, 1, 2, 3, 16, 0, tzinfo=UTC)) == 59.0
    assert compute_consecutive_run_gap_minutes(None, datetime(2027, 1, 2, 3, 17, 0, tzinfo=UTC)) is None

    fail_report = check_all_urls(
        ["https://example.invalid/down"],
        opener=lambda _u, _t: 502,
        max_retries=2,
        initial_delay=0.1,
        sleep_fn=lambda _: None,
    )
    assert fail_report["ok"] is False
    assert fail_report["results"][0]["status_code"] == 502
    assert fail_report["results"][0]["attempts"] == 3
