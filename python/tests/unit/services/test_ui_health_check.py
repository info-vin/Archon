"""Unit tests for the hourly Vercel UI health check."""

from __future__ import annotations

import asyncio
import importlib.util
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from apscheduler.triggers.interval import IntervalTrigger

from src.server.services.scheduler.jobs.patrol import (
    UI_HEALTH_ALERT_EVENT,
    UI_HEALTH_ALERT_REPOSITORY,
    UI_HEALTH_ALERT_RUN_URL,
    WEB_UI_HEALTH_URLS,
    format_web_ui_health_failure_message,
    run_ui_health_check,
)
from src.server.services.scheduler_service import scheduler_service

JET_URL = WEB_UI_HEALTH_URLS[0]
ENDUSER_URL = WEB_UI_HEALTH_URLS[1]
EXPECTED_ALERT = format_web_ui_health_failure_message(
    repository=UI_HEALTH_ALERT_REPOSITORY,
    run_url=UI_HEALTH_ALERT_RUN_URL,
    event=UI_HEALTH_ALERT_EVENT,
)


class _ProbeClient:
    """Stand-in for httpx.AsyncClient. Outcomes are status codes or 'timeout'."""

    outcomes: dict[str, int | str] = {}
    calls: list[tuple[str, float]] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> _ProbeClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def get(self, url: str, timeout: float = 10.0) -> httpx.Response:
        _ProbeClient.calls.append((url, timeout))
        spec = _ProbeClient.outcomes[url]
        if spec == "timeout":
            raise httpx.TimeoutException("timed out")
        if spec == "connect":
            raise httpx.ConnectError("refused")
        return httpx.Response(int(spec))


def _capture_logs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    class _Query:
        def insert(self, row: dict[str, Any]) -> _Query:
            rows.append(row)
            return self

    class _Client:
        def table(self, name: str) -> _Query:
            assert name == "archon_logs"
            return _Query()

    monkeypatch.setattr("src.server.services.scheduler.utils.get_supabase_client", lambda: _Client())
    monkeypatch.setattr(
        "src.server.repositories.base_repository.BaseRepository.execute_query",
        lambda self, query, message: (True, {}),
    )
    return rows


def _install_fakes(
    monkeypatch: pytest.MonkeyPatch,
    outcomes: dict[str, int | str],
) -> tuple[AsyncMock, list[dict[str, Any]], list[float]]:
    _ProbeClient.outcomes = outcomes
    _ProbeClient.calls = []
    delays: list[float] = []

    async def _sleep(delay: float, result: object = None) -> None:
        delays.append(delay)

    send = AsyncMock(return_value=True)
    monkeypatch.setattr("src.server.services.scheduler.jobs.patrol.httpx.AsyncClient", _ProbeClient)
    monkeypatch.setattr("src.server.services.scheduler.jobs.patrol.asyncio.sleep", _sleep)
    monkeypatch.setattr("src.server.services.system.telegram_service.telegram_service.send_message", send)
    rows = _capture_logs(monkeypatch)
    return send, rows, delays


def _phases(rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(row["details"]["phase"], row["level"]) for row in rows]


@pytest.mark.asyncio
async def test_both_sites_200_sends_no_telegram_and_logs_success(monkeypatch: pytest.MonkeyPatch) -> None:
    send, rows, delays = _install_fakes(monkeypatch, {JET_URL: 200, ENDUSER_URL: 200})

    finished = await run_ui_health_check()

    assert finished is True
    send.assert_not_awaited()
    assert delays == []
    assert Counter(url for url, _ in _ProbeClient.calls) == {JET_URL: 1, ENDUSER_URL: 1}
    assert {timeout for _, timeout in _ProbeClient.calls} == {10.0}
    assert _phases(rows) == [("start", "INFO"), ("completed", "INFO")]
    assert all(row["source"] == "clockwork-scheduler" for row in rows)
    assert all(row["details"]["job_name"] == "ui_health_check" for row in rows)
    assert rows[1]["message"] == "Web UI health check passed."


@pytest.mark.asyncio
async def test_non_200_sends_exactly_one_telegram_and_logs_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    send, rows, delays = _install_fakes(monkeypatch, {JET_URL: 200, ENDUSER_URL: 503})

    finished = await run_ui_health_check()

    assert finished is True
    send.assert_awaited_once_with(EXPECTED_ALERT)
    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0]
    assert Counter(url for url, _ in _ProbeClient.calls) == {JET_URL: 1, ENDUSER_URL: 6}
    assert _phases(rows) == [("start", "INFO"), ("error", "ERROR")]
    assert rows[1]["details"]["failures"] == [{"url": ENDUSER_URL, "detail": "status 503"}]
    assert rows[1]["source"] == "clockwork-scheduler"


@pytest.mark.asyncio
async def test_timeout_sends_exactly_one_telegram(monkeypatch: pytest.MonkeyPatch) -> None:
    send, rows, _delays = _install_fakes(monkeypatch, {JET_URL: "timeout", ENDUSER_URL: 200})

    finished = await run_ui_health_check()

    assert finished is True
    send.assert_awaited_once_with(EXPECTED_ALERT)
    assert Counter(url for url, _ in _ProbeClient.calls) == {JET_URL: 6, ENDUSER_URL: 1}
    assert rows[1]["details"]["failures"] == [{"url": JET_URL, "detail": "timeout"}]
    assert rows[1]["level"] == "ERROR"


@pytest.mark.asyncio
async def test_both_sites_down_still_sends_exactly_one_telegram(monkeypatch: pytest.MonkeyPatch) -> None:
    send, rows, _delays = _install_fakes(monkeypatch, {JET_URL: 500, ENDUSER_URL: "timeout"})

    finished = await run_ui_health_check()

    assert finished is True
    send.assert_awaited_once_with(EXPECTED_ALERT)
    assert Counter(url for url, _ in _ProbeClient.calls) == {JET_URL: 6, ENDUSER_URL: 6}
    failure_urls = {item["url"] for item in rows[1]["details"]["failures"]}
    assert failure_urls == {JET_URL, ENDUSER_URL}


@pytest.mark.asyncio
async def test_request_error_sends_exactly_one_telegram(monkeypatch: pytest.MonkeyPatch) -> None:
    send, rows, _delays = _install_fakes(monkeypatch, {JET_URL: 200, ENDUSER_URL: "connect"})

    finished = await run_ui_health_check()

    assert finished is True
    send.assert_awaited_once_with(EXPECTED_ALERT)
    assert rows[1]["details"]["failures"] == [{"url": ENDUSER_URL, "detail": "request error: ConnectError"}]


@pytest.mark.asyncio
async def test_probe_crash_logs_error_and_skips_telegram(monkeypatch: pytest.MonkeyPatch) -> None:
    send = AsyncMock(return_value=True)
    monkeypatch.setattr("src.server.services.system.telegram_service.telegram_service.send_message", send)

    async def _boom(*args: object, **kwargs: object) -> list[object]:
        raise RuntimeError("probe down")

    monkeypatch.setattr("src.server.services.scheduler.jobs.patrol.check_web_ui_health", _boom)
    rows = _capture_logs(monkeypatch)

    finished = await run_ui_health_check()

    assert finished is False
    send.assert_not_awaited()
    assert _phases(rows) == [("start", "INFO"), ("error", "ERROR")]
    assert rows[1]["details"]["error_type"] == "RuntimeError"
    assert rows[1]["source"] == "clockwork-scheduler"


@pytest.mark.asyncio
async def test_ui_health_check_skips_on_space_and_runs_locally(monkeypatch: pytest.MonkeyPatch) -> None:
    trigger = IntervalTrigger(hours=1)
    monkeypatch.setattr(
        "src.server.config.config.get_config",
        lambda: SimpleNamespace(space_id="hf-space-1"),
    )
    should_run, reason = await scheduler_service._should_run_scheduled_job("ui_health_check", trigger=trigger)
    assert should_run is False
    assert reason == "Skipped in remote cloud environment"

    ran = False

    async def _job() -> bool:
        nonlocal ran
        ran = True
        return True

    wrapper = scheduler_service._build_stateful_wrapper(
        _job,
        "ui_health_check",
        scheduler_service._should_run_scheduled_job,
        trigger=trigger,
    )
    await wrapper()
    assert ran is False

    monkeypatch.setattr(
        "src.server.config.config.get_config",
        lambda: SimpleNamespace(space_id=None),
    )
    monkeypatch.setattr(scheduler_service, "_get_last_run", AsyncMock(return_value=None))
    should_run, reason = await scheduler_service._should_run_scheduled_job("ui_health_check", trigger=trigger)
    assert should_run is True
    assert reason == ""

    weekly_run, weekly_reason = await scheduler_service._should_run_scheduled_job("weekly_executive_summary", trigger=trigger)
    assert weekly_run is True
    assert weekly_reason == ""


def _load_health_script() -> Any:
    path = Path(__file__).resolve().parents[4] / "scripts" / "web_health_check.py"
    spec = importlib.util.spec_from_file_location("web_health_check_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_health_script_exits_nonzero_only_when_a_site_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_health_script()
    failed = [
        SimpleNamespace(url=JET_URL, ok=True, detail="200"),
        SimpleNamespace(url=ENDUSER_URL, ok=False, detail="status 500"),
    ]
    monkeypatch.setattr(module, "check_web_ui_health", AsyncMock(return_value=failed))
    with pytest.raises(SystemExit) as raised:
        asyncio.run(module.main())
    assert raised.value.code == 1

    monkeypatch.setattr(
        module,
        "check_web_ui_health",
        AsyncMock(return_value=[SimpleNamespace(url=JET_URL, ok=True, detail="200")]),
    )
    asyncio.run(module.main())
