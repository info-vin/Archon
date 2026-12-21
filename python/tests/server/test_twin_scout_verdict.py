"""Regression checks for Twin Scout's report, diagnostic and process boundary."""

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts import twin_scout as scout  # noqa: E402


@pytest.mark.parametrize("case", ["timeout", "empty", "missing", "duplicate", "extra", "success"])
@pytest.mark.asyncio
async def test_audit_contract(case, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    log = AsyncMock()
    monkeypatch.setattr(scout, "log_twin_diagnosis", log)
    required = ["first", "second"]
    results = {key: scout.Verdict(True, "0") for key in required}
    if case == "timeout":
        results["second"] = scout.Verdict(False, "Critical Failure: timeout WORKFLOW_SUCCESS")
    elif case == "empty":
        results.clear()
    elif case == "missing":
        results.pop("second")
    elif case == "duplicate":
        required.append("second")
    elif case == "extra":
        results["extra"] = scout.Verdict(True, "ok")
    result = scout.aggregate(required, results)
    if case == "success":
        await scout.finish(result, "audit")
        status = "WORKFLOW_SUCCESS"
    else:
        with pytest.raises(SystemExit) as exc:
            await scout.finish(result, "audit")
        assert exc.value.code == 1
        status = "WORKFLOW_FAILURE"
    report = next(tmp_path.rglob("*.md")).read_text()
    assert report.startswith(f"# {status}\n")
    log.assert_awaited_once_with(report, status)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [0, 1])
async def test_smoke_exit(monkeypatch, code):
    monkeypatch.setattr(sys, "argv", ["scout", "--mode", "smoke", "--public-only"])
    smoke = AsyncMock(return_value=code)
    monkeypatch.setattr(scout, "run_zero_token_smoke", smoke)
    if code:
        with pytest.raises(SystemExit) as exc:
            await scout.run_scout_session()
        assert exc.value.code == code
    else:
        await scout.run_scout_session()
    smoke.assert_awaited_once_with(is_headless=True, public_only=True)
