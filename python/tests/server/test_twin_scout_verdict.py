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


def test_probe_versions_detects_mismatch_and_unknown():
    responses = {
        "https://fe.example/version.json": (200, '{"git_sha": "abc1234"}'),
        "https://api.example/health": (200, '{"status": "ok", "git_sha": "def5678"}'),
    }
    fetcher = lambda url: responses.get(url, (404, ""))  # noqa: E731

    ok = scout.probe_versions(
        "https://fe.example",
        "https://api.example",
        expected_frontend_sha="abc1234",
        expected_api_sha="def5678",
        fetcher=fetcher,
        scout_sha="scout99",
    )
    assert ok["version_ok"] is True
    assert "VERIFIED" in scout.format_version_header(ok)

    old_fe = scout.probe_versions(
        "https://fe.example",
        "https://api.example",
        expected_frontend_sha="new9999",
        expected_api_sha="def5678",
        fetcher=fetcher,
        scout_sha="scout99",
    )
    assert old_fe["version_ok"] is False
    assert any("frontend_sha_mismatch" in str(x) for x in old_fe["version_issues"])

    unknown = scout.probe_versions(
        "https://unknown.example",
        "https://unknown-api.example",
        fetcher=lambda _url: (404, ""),
        scout_sha="scout99",
    )
    assert unknown["version_ok"] is False
    assert "frontend_sha_unknown" in unknown["version_issues"]
    assert "api_sha_unknown" in unknown["version_issues"]


class _FakeLocator:
    async def count(self):
        return 0

    @property
    def first(self):
        return self

    async def click(self):
        return None


class _FakeResponse:
    def __init__(self, url, status):
        self.url = url
        self.status = status


class _FakePage:
    def __init__(self):
        self._listeners = {}
        self.url = "https://fe.example/#/auth"

    def on(self, event, handler):
        self._listeners.setdefault(event, []).append(handler)

    def _emit(self, event, payload):
        for handler in self._listeners.get(event, []):
            handler(payload)

    async def goto(self, url, wait_until=None):
        self.url = url
        if "#/admin" in url:
            self._emit("response", _FakeResponse("https://api.example/api/stats/system-overview", 500))

    async def fill(self, selector, value):
        return None

    async def click(self, selector):
        return None

    async def wait_for_function(self, script):
        self.url = "https://fe.example/#/dashboard"

    def get_by_role(self, role, name=None, exact=None):
        return _FakeLocator()

    def get_by_text(self, text, exact=None):
        return _FakeLocator()

    def get_by_test_id(self, testid):
        return _FakeLocator()

    def locator(self, selector):
        return _FakeLocator()


@pytest.mark.asyncio
async def test_inspect_preserves_api_500_when_dom_times_out(monkeypatch):
    monkeypatch.setenv("ENDUSER_UI_URL", "https://fe.example")
    monkeypatch.setenv("TWIN_SCOUT_PASSWORD", "super-secret-value")

    class _TimeoutExpect:
        async def to_be_visible(self):
            raise TimeoutError("Locator timed out waiting for 6 registered system entities")

    monkeypatch.setattr("playwright.async_api.expect", lambda _locator: _TimeoutExpect())

    page = _FakePage()
    verdict = await scout.inspect_and_analyze(
        page,
        ("manager@example.com", "/admin", "agents"),
        role_label="MANAGER",
    )
    assert verdict.passed is False
    assert "role=MANAGER" in verdict.detail
    assert "stage=metric_check" in verdict.detail
    assert "route=/admin" in verdict.detail
    assert "500 /api/stats/system-overview" in verdict.detail
    assert "TimeoutError" in verdict.detail
    assert "element_missing:registered_system_entities" in verdict.detail
    assert "super-secret-value" not in verdict.detail


def test_observer_distinguishes_no_api_seen_from_errors():
    class _EmptyPage:
        def on(self, event, handler):
            return None

    obs = scout.PageObserver(_EmptyPage())
    assert obs.all_errors() == []
    assert "api_seen=[]" in obs.summary()

