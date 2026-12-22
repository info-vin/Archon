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
        git_dirty=False,
        scout_digest="deadbeef1234",
    )
    assert ok["version_ok"] is True
    assert ok["git_dirty"] is False
    assert ok["scout_digest"] == "deadbeef1234"
    header = scout.format_version_header(ok)
    assert "VERIFIED" in header
    assert "dirty=false" in header
    assert "digest=deadbeef1234" in header

    old_fe = scout.probe_versions(
        "https://fe.example",
        "https://api.example",
        expected_frontend_sha="9999aaa",
        expected_api_sha="def5678",
        fetcher=fetcher,
        scout_sha="scout99",
        git_dirty=True,
        scout_digest="deadbeef1234",
    )
    assert old_fe["version_ok"] is False
    assert "dirty=true" in scout.format_version_header(old_fe)
    assert any("frontend_sha_mismatch" in str(x) for x in old_fe["version_issues"])

    malformed = scout.probe_versions(
        "https://bad.example",
        "https://bad-api.example",
        fetcher=lambda url: (
            (200, '{"git_sha": "latest"}') if url.endswith("/version.json") else (200, '{"git_sha": "123"}')
        ),
        scout_sha="scout99",
        git_dirty=False,
        scout_digest="deadbeef1234",
    )
    assert malformed["version_ok"] is False
    assert any("frontend_sha_invalid" in str(x) for x in malformed["version_issues"])
    assert any("api_sha_invalid" in str(x) for x in malformed["version_issues"])

    non_dict = scout.probe_versions(
        "https://list.example",
        "https://list-api.example",
        fetcher=lambda _url: (200, "[]"),
        scout_sha="scout99",
        git_dirty=False,
        scout_digest="deadbeef1234",
    )
    assert non_dict["version_ok"] is False
    assert "frontend_sha_unknown" in non_dict["version_issues"]
    assert "api_sha_unknown" in non_dict["version_issues"]

    unknown = scout.probe_versions(
        "https://unknown.example",
        "https://unknown-api.example",
        fetcher=lambda _url: (404, ""),
        scout_sha="scout99",
        scout_digest="UNKNOWN",
    )
    assert unknown["version_ok"] is False
    unknown["git_dirty"] = None
    assert "dirty=UNKNOWN" in scout.format_version_header(unknown)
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


class _FakeRequest:
    def __init__(self, url, method="GET", failure=None, resource_type="fetch", timing=None):
        self.url = url
        self.method = method
        self.failure = failure
        self.resource_type = resource_type
        self.timing = timing


class _FakeResponse:
    def __init__(self, url, status, *, request=None):
        self.url = url
        self.status = status
        self.request = request or _FakeRequest(url)


class _FakePage:
    def __init__(self, *, scenario="api_500"):
        self._listeners = {}
        self._scenario = scenario
        self.url = "https://fe.example/#/auth"

    def on(self, event, handler):
        self._listeners.setdefault(event, []).append(handler)

    def _emit(self, event, payload):
        for handler in self._listeners.get(event, []):
            handler(payload)

    async def goto(self, url, wait_until=None):
        self.url = url
        if "#/admin" in url:
            req = _FakeRequest("https://api.example/api/stats/system-overview?token=secret", "GET")
            if self._scenario == "api_500":
                self._emit("request", req)
                self._emit("response", _FakeResponse(req.url, 500, request=req))
            elif self._scenario == "api_200_missing_dom":
                self._emit("request", req)
                self._emit("response", _FakeResponse(req.url, 200, request=req))
            elif self._scenario == "pending":
                self._emit("request", req)
            elif self._scenario == "aborted":
                req.failure = "net::ERR_ABORTED"
                self._emit("request", req)
                self._emit("requestfailed", req)
            elif self._scenario == "auth_400":
                auth_req = _FakeRequest("https://proj.supabase.co/auth/v1/token?grant_type=password", "POST")
                self._emit("request", auth_req)
                self._emit("response", _FakeResponse(auth_req.url, 400, request=auth_req))
        elif "#/dashboard" in url and self._scenario == "leads_200":
            leads_req = _FakeRequest("https://api.example/api/marketing/leads", "GET")
            self._emit("request", leads_req)
            self._emit("response", _FakeResponse(leads_req.url, 200, request=leads_req))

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
@pytest.mark.parametrize(
    ("scenario", "expected_state", "expected_snippet"),
    [
        ("api_500", "FAILED", "archon_api@api.example:GET[fetch] 500 /api/stats/system-overview"),
        ("api_200_missing_dom", "DOM_NOT_RENDERED", "element_missing:registered_system_entities"),
        ("pending", "PENDING", "archon_api@api.example:GET[fetch] PENDING /api/stats/system-overview ("),
        ("not_sent", "NOT_SENT", "'/api/stats/system-overview': 'NOT_SENT'"),
        ("aborted", "FAILED", "archon_api@api.example:GET ABORTED /api/stats/system-overview"),
        ("auth_400", "NOT_SENT", "supabase_auth@proj.supabase.co:POST 400 /auth/v1/token"),
    ],
)
async def test_inspect_classifies_request_lifecycle_states(monkeypatch, scenario, expected_state, expected_snippet):
    monkeypatch.setenv("ENDUSER_UI_URL", "https://fe.example")
    monkeypatch.setenv("TWIN_SCOUT_PASSWORD", "super-secret-value")

    class _TimeoutExpect:
        async def to_be_visible(self):
            raise TimeoutError("Locator timed out waiting for 6 registered system entities")

    monkeypatch.setattr("playwright.async_api.expect", lambda _locator: _TimeoutExpect())

    page = _FakePage(scenario=scenario)
    verdict = await scout.inspect_and_analyze(
        page,
        ("manager@example.com", "/admin", "agents"),
        role_label="MANAGER",
    )
    assert verdict.passed is False
    assert "role=MANAGER" in verdict.detail
    assert "stage=metric_check" in verdict.detail
    assert f"'/api/stats/system-overview': '{expected_state}'" in verdict.detail
    assert expected_snippet in verdict.detail
    assert "TimeoutError" in verdict.detail
    assert "super-secret-value" not in verdict.detail
    assert "?token=" not in verdict.detail


@pytest.mark.asyncio
async def test_inspect_accepts_legitimate_zero_when_dom_matches(monkeypatch):
    monkeypatch.setenv("ENDUSER_UI_URL", "https://fe.example")
    monkeypatch.setenv("TWIN_SCOUT_PASSWORD", "super-secret-value")

    class _ZeroCountQuery:
        def __init__(self, table):
            self._table = table

        def select(self, *args, **kwargs):
            return self

        def eq(self, *args, **kwargs):
            return self

        def or_(self, *args, **kwargs):
            return self

        def single(self):
            return self

        def limit(self, *args, **kwargs):
            return self

        def execute(self):
            if self._table == "profiles":
                return type("Res", (), {"data": {"id": "sales-1"}, "count": 1})()
            return type("Res", (), {"data": [], "count": 0})()

    class _ZeroDB:
        def table(self, name):
            return _ZeroCountQuery(name)

    class _PassExpect:
        async def to_be_visible(self):
            return None

        async def to_have_text(self, value):
            assert value == "0"

    monkeypatch.setattr(scout, "get_supabase_client", lambda: _ZeroDB())
    monkeypatch.setattr("playwright.async_api.expect", lambda _locator: _PassExpect())

    page = _FakePage(scenario="leads_200")
    orig_get_by_test_id = getattr(page, "get_by_test_id", None)
    class _ZeroEl:
        async def wait_for(self, **_kw):
            return None
        async def inner_text(self):
            return "0"
    page.get_by_test_id = lambda _tid: _ZeroEl()
    orig_on = page.on
    def _wrap_on(event, handler):
        if event == "response":
            def _h(resp):
                if not hasattr(resp, "headers"):
                    resp.headers = {"x-request-id": "req-zero"}
                if not hasattr(resp, "json"):
                    async def _j():
                        return []
                    resp.json = _j
                return handler(resp)
            return orig_on(event, _h)
        return orig_on(event, handler)
    page.on = _wrap_on
    _ = orig_get_by_test_id

    verdict = await scout.inspect_and_analyze(
        page,
        ("sales@example.com", "/dashboard", ("leads", "qualified")),
        role_label="SALES",
    )
    assert verdict.passed is True
    assert "'/api/marketing/leads': 'SUCCEEDED'" in verdict.detail
    assert "qualified=0" in verdict.detail


def test_observer_sanitizes_secrets_and_tracks_all_three_paths():
    class _StubPage:
        def __init__(self):
            self._h = {}

        def on(self, event, handler):
            self._h[event] = handler

    p = _StubPage()
    obs = scout.PageObserver(p)
    req = _FakeRequest("https://proj.supabase.co/rest/v1/leads?apikey=SECRETKEY&select=*", "GET")
    p._h["request"](req)
    p._h["response"](_FakeResponse(req.url, 200, request=req))
    p._h["pageerror"](RuntimeError("bearer=MYJWT cookie=sid=12345 failed"))

    summary = obs.summary()
    assert "SECRETKEY" not in summary
    assert "MYJWT" not in summary
    assert "sid=12345" not in summary
    assert "supabase_rest@proj.supabase.co:GET[fetch] 200 /rest/v1/leads" in summary
    assert "'/api/stats/system-overview': 'NOT_SENT'" in summary
    assert "'/api/marketing/leads': 'NOT_SENT'" in summary
    assert "'/api/blogs': 'NOT_SENT'" in summary


def test_observer_separates_sse_and_records_timing():
    class _StubPage:
        def __init__(self):
            self._h = {}

        def on(self, event, handler):
            self._h[event] = handler

    class _Msg:
        type = "log"
        text = "SSE Welcome: ok"

    p = _StubPage()
    obs = scout.PageObserver(p)
    sse_req = _FakeRequest("https://hf.example/api/sse/tasks", "GET", resource_type="eventsource")
    p._h["request"](sse_req)
    p._h["response"](_FakeResponse(sse_req.url, 200, request=sse_req))
    p._h["console"](_Msg())

    rest_req = _FakeRequest(
        "https://hf.example/api/tasks",
        "GET",
        resource_type="fetch",
        timing={
            "domainLookupStart": 0,
            "domainLookupEnd": 5,
            "connectStart": 5,
            "connectEnd": 25,
            "secureConnectionStart": 10,
            "requestStart": 25,
            "responseStart": 145,
            "responseEnd": 160,
        },
    )
    p._h["request"](rest_req)
    p._h["response"](_FakeResponse(rest_req.url, 200, request=rest_req))
    p._h["requestfinished"](rest_req)

    summary = obs.summary()
    assert obs.pending == {}
    assert len(obs.sse_pending) == 1
    assert obs.sse_welcome_seen is True
    assert "sse=(welcome=True pending=['GET@hf.example PENDING /api/sse/tasks" in summary
    assert "GET@hf.example 200 /api/sse/tasks" in summary
    assert "timing={'dns_ms': 5, 'connect_ms': 20, 'ssl_ms': 15, 'wait_ms': 120, 'download_ms': 15}" in summary


@pytest.mark.parametrize(
    ("profile_rows", "auth_behavior", "task_count", "expected_ok", "expected_snippet"),
    [
        ([{"id": "bot-1", "role": "system_admin"}], "not_found", 3, True, "auth_excluded=True tasks=3"),
        ([{"id": "bot-1", "role": "system_admin"}], "not_found", 0, True, "auth_excluded=True tasks=0"),
        ([{"id": "bot-1", "role": "system_admin"}], "present", 3, False, "present_in_auth"),
        ([{"id": "bot-1", "role": "system_admin"}], "server_error", 3, False, "stage=auth_exclusion"),
        ([], "not_found", 0, False, "stage=profile_lookup"),
    ],
)
def test_verify_agent_account_non_interactive(profile_rows, auth_behavior, task_count, expected_ok, expected_snippet):
    class _Query:
        def __init__(self, table):
            self._table = table

        def select(self, *args, **kwargs):
            return self

        def eq(self, *args, **kwargs):
            return self

        def limit(self, *args, **kwargs):
            return self

        def execute(self):
            if self._table == "profiles":
                return type("Res", (), {"data": profile_rows, "count": len(profile_rows)})()
            return type("Res", (), {"data": [], "count": task_count})()

    class _Admin:
        def get_user_by_id(self, _uid):
            if auth_behavior == "not_found":
                raise RuntimeError("User not found")
            if auth_behavior == "server_error":
                raise RuntimeError("Database timeout")
            return type("AuthRes", (), {"user": object()})()

    class _Auth:
        admin = _Admin()

    class _DB:
        auth = _Auth()

        def table(self, name):
            return _Query(name)

    verdict = scout.verify_agent_account_non_interactive("archondevbot@archon.ai", db=_DB())
    assert verdict.passed is expected_ok
    assert expected_snippet in verdict.detail


def test_observer_matches_concurrent_same_path_requests_by_identity():
    class _StubPage:
        def __init__(self):
            self._h = {}

        def on(self, event, handler):
            self._h[event] = handler

    p = _StubPage()
    obs = scout.PageObserver(p)
    req1 = _FakeRequest("https://hf.example/api/tasks", "GET", timing={"requestStart": 0, "responseStart": 100, "responseEnd": 120})
    req2 = _FakeRequest("https://hf.example/api/tasks", "GET", timing={"requestStart": 0, "responseStart": 250, "responseEnd": 290})
    p._h["request"](req1)
    p._h["request"](req2)
    p._h["response"](_FakeResponse(req1.url, 200, request=req1))
    p._h["response"](_FakeResponse(req2.url, 200, request=req2))
    p._h["requestfinished"](req1)
    p._h["requestfinished"](req2)

    assert len(obs.events) == 2
    assert obs.events[0]["timing"] == {"wait_ms": 100, "download_ms": 20}
    assert obs.events[1]["timing"] == {"wait_ms": 250, "download_ms": 40}


@pytest.mark.asyncio
@pytest.mark.parametrize("passed", [True, False])
async def test_local_report_preserves_exit_without_external_log(tmp_path, monkeypatch, passed):
    monkeypatch.chdir(tmp_path)
    log = AsyncMock()
    monkeypatch.setattr(scout, "log_twin_diagnosis", log)
    result = scout.Verdict(passed, "local check")
    if passed:
        await scout.finish(result, "report", local_report=True)
    else:
        with pytest.raises(SystemExit) as exc:
            await scout.finish(result, "report", local_report=True)
        assert exc.value.code == 1
    log.assert_not_awaited()
    assert result.status in next(tmp_path.glob(".twin/diagnostics/report_*.md")).read_text()


def test_release_number_is_not_a_build_sha():
    versions = scout.probe_versions(
        "https://fe.example", "https://api.example",
        fetcher=lambda url: (200, '{"git_sha":"abcdef0"}' if url.endswith(".json") else '{"version":"20261222"}'),
    )
    assert not versions["version_ok"]
    assert "api_sha_unknown" in versions["version_issues"]


def test_verify_agent_account_rejects_wrong_profile_role():
    class _Res:
        def __init__(self, data=None, count=None, user=None):
            self.data = data
            self.count = count
            self.user = user

    class _Query:
        def __init__(self, table):
            self.table = table

        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def limit(self, *_a, **_kw):
            return self

        def execute(self):
            if self.table == "profiles":
                return _Res(data=[{"id": "agent-1", "role": "sales"}])
            return _Res(data=[], count=10)

    class _AuthAdmin:
        def get_user_by_id(self, _uid):
            raise RuntimeError("User not found")

    class _Auth:
        admin = _AuthAdmin()

    class _DB:
        auth = _Auth()

        def table(self, name):
            return _Query(name)

    verdict = scout.verify_agent_account_non_interactive("archondevbot@archon.ai", db=_DB())
    assert verdict.passed is False
    assert "role_check" in verdict.detail


@pytest.mark.parametrize(
    "case,status_code,payload,expected_ids,dom_text,expect_pass,snippet",
    [
        (
            "same_count_diff_ids",
            200,
            {
                "status": "healthy",
                "rag": {"status": "healthy"},
                "errors_24h": 0,
                "cost_24h": 0.0,
                "timestamp": "2026-12-22T00:00:00Z",
                "active_agents": [
                    {"id": "a", "name": "A", "status": "active"},
                    {"id": "b", "name": "B", "status": "standby"},
                ],
            },
            {"a", "c"},
            "2 registered system entities",
            False,
            "agent_id_mismatch",
        ),
        (
            "http_200_unknown_status",
            200,
            {
                "status": "unknown",
                "rag": {},
                "errors_24h": 0,
                "cost_24h": 0.0,
                "timestamp": "2026-12-22T00:00:00Z",
                "active_agents": [{"id": "a", "name": "A", "status": "standby"}],
            },
            {"a"},
            "1 registered system entities",
            False,
            "invalid_status",
        ),
        (
            "http_503",
            503,
            {"detail": "Service unavailable"},
            {"a"},
            "1 registered system entities",
            False,
            "http_503",
        ),
        (
            "missing_required_fields",
            200,
            {"status": "healthy", "active_agents": [{"id": "a", "name": "A", "status": "active"}]},
            {"a"},
            "1 registered system entities",
            False,
            "missing_fields",
        ),
        (
            "expected_3_dom_13",
            200,
            {
                "status": "healthy",
                "rag": {"status": "healthy"},
                "errors_24h": 0,
                "cost_24h": 0.0,
                "timestamp": "2026-12-22T00:00:00Z",
                "active_agents": [
                    {"id": "a", "name": "A", "status": "active"},
                    {"id": "b", "name": "B", "status": "standby"},
                    {"id": "c", "name": "C", "status": "standby"},
                ],
            },
            {"a", "b", "c"},
            "13 registered system entities",
            False,
            "dom_count_mismatch",
        ),
        (
            "legitimate_zero_active",
            200,
            {
                "status": "healthy",
                "rag": {"status": "healthy"},
                "errors_24h": 0,
                "cost_24h": 0.0,
                "timestamp": "2026-12-22T00:00:00Z",
                "active_agents": [
                    {"id": "a", "name": "A", "status": "standby"},
                    {"id": "b", "name": "B", "status": "standby"},
                ],
            },
            {"a", "b"},
            "2 registered system entities",
            True,
            "active=0",
        ),
    ],
)
def test_reconcile_system_overview_parity_contract(case, status_code, payload, expected_ids, dom_text, expect_pass, snippet):
    verdict = scout.reconcile_system_overview_response(
        status_code,
        payload,
        expected_agent_ids=expected_ids,
        dom_registered_text=dom_text,
        dom_active_count=0,
    )
    assert verdict.passed is expect_pass, f"{case}: {verdict.detail}"
    assert snippet in verdict.detail


def test_reconcile_system_overview_rejects_missing_dom_active_count():
    payload = {
        "status": "healthy",
        "rag": {"status": "healthy"},
        "errors_24h": 0,
        "cost_24h": 0.0,
        "timestamp": "2026-12-22T00:00:00Z",
        "active_agents": [{"id": "a", "name": "A", "status": "active"}],
    }
    verdict = scout.reconcile_system_overview_response(
        200, payload, expected_agent_ids={"a"}, dom_registered_text="1 registered system entities", dom_active_count=None
    )
    assert verdict.passed is False
    assert "missing_dom_active_count" in verdict.detail


@pytest.mark.asyncio
async def test_inspect_and_analyze_fails_when_leads_api_500_even_if_dom_matches(monkeypatch):
    monkeypatch.setenv("ENDUSER_UI_URL", "https://fe.example")
    monkeypatch.setenv("TWIN_SCOUT_PASSWORD", "pw")

    class _FakeResp:
        url = "https://api.example/api/marketing/leads?pipeline=true"
        status = 500
        headers = {"x-request-id": "req-500"}
        request = type("Req", (), {"method": "GET"})()

        async def json(self):
            return {"error": "boom"}

    class _FakeEl:
        async def wait_for(self, **_kw):
            return None

        async def inner_text(self):
            return "2"

    class _FakePage:
        url = "https://fe.example/#/dashboard"

        def __init__(self):
            self._handlers = {}

        def on(self, event, handler):
            self._handlers.setdefault(event, []).append(handler)

        async def goto(self, target, **_kw):
            if "/dashboard" in target:
                for h in self._handlers.get("response", []):
                    h(_FakeResp())

        async def fill(self, *_a, **_kw):
            return None

        async def click(self, *_a, **_kw):
            return None

        async def wait_for_function(self, *_a, **_kw):
            return None

        def get_by_test_id(self, _tid):
            return _FakeEl()

    class _FakeQuery:
        def __init__(self, table):
            self.table = table

        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def or_(self, *_a, **_kw):
            return self

        def single(self):
            return self

        def execute(self):
            if self.table == "profiles":
                return type("R", (), {"data": {"id": "sales-1"}})()
            return type(
                "R",
                (),
                {"data": [{"id": "l1", "status": "qualified"}, {"id": "l2", "status": "qualified"}]},
            )()

    class _FakeDB:
        def table(self, name):
            return _FakeQuery(name)

    monkeypatch.setattr(scout, "get_supabase_client", lambda: _FakeDB())
    monkeypatch.setattr(scout, "verify_metric", AsyncMock(return_value=None))

    verdict = await scout.inspect_and_analyze(
        _FakePage(),
        ("sales@example.com", "/dashboard", ("leads", "qualified")),
        role_label="SALES",
    )
    assert verdict.passed is False
    assert "stage=pipeline_reconcile" in verdict.detail
    assert "http_500" in verdict.detail
    assert "req-500" in verdict.detail


def test_probe_versions_require_expected_shas():
    responses_match = {
        "https://fe.example/version.json": (200, '{"git_sha": "bbbbbbb"}'),
        "https://api.example/health": (200, '{"git_sha": "bbbbbbb"}'),
    }
    responses_split = {
        "https://fe.example/version.json": (200, '{"git_sha": "bbbbbbb"}'),
        "https://api.example/health": (200, '{"git_sha": "aaaaaaa"}'),
    }

    unpinned = scout.probe_versions(
        "https://fe.example",
        "https://api.example",
        fetcher=lambda url: responses_match[url],
        scout_sha="bbbbbbb",
        require_expected=True,
    )
    assert unpinned["version_ok"] is False
    assert "expected_frontend_sha_missing" in unpinned["version_issues"]
    assert "expected_api_sha_missing" in unpinned["version_issues"]
    assert "UNVERIFIED" in scout.format_version_header(unpinned)

    split = scout.probe_versions(
        "https://fe.example",
        "https://api.example",
        expected_frontend_sha="bbbbbbb",
        expected_api_sha="bbbbbbb",
        fetcher=lambda url: responses_split[url],
        scout_sha="bbbbbbb",
        require_expected=True,
    )
    assert split["version_ok"] is False
    assert any("api_sha_mismatch" in str(x) for x in split["version_issues"])

    aligned = scout.probe_versions(
        "https://fe.example",
        "https://api.example",
        expected_frontend_sha="bbbbbbb",
        expected_api_sha="bbbbbbb",
        fetcher=lambda url: responses_match[url],
        scout_sha="bbbbbbb",
        require_expected=True,
    )
    assert aligned["version_ok"] is True
    assert "VERIFIED" in scout.format_version_header(aligned)


def test_reconcile_system_overview_duplicate_ids_and_active_dom():
    dup_payload = {
        "status": "healthy",
        "rag": {"status": "healthy"},
        "errors_24h": 0,
        "cost_24h": 0.0,
        "timestamp": "2026-12-22T00:00:00Z",
        "active_agents": [
            {"id": "a", "name": "A", "status": "active"},
            {"id": "a", "name": "A2", "status": "standby"},
        ],
    }
    dup_verdict = scout.reconcile_system_overview_response(
        200, dup_payload, expected_agent_ids={"a"}, dom_registered_text="1 registered system entities", dom_active_count=1
    )
    assert dup_verdict.passed is False
    assert "duplicate_agent_ids" in dup_verdict.detail

    valid_payload = {
        "status": "healthy",
        "rag": {"status": "healthy"},
        "errors_24h": 0,
        "cost_24h": 0.0,
        "timestamp": "2026-12-22T00:00:00Z",
        "active_agents": [
            {"id": "a", "name": "A", "status": "active"},
            {"id": "b", "name": "B", "status": "standby"},
        ],
    }
    active_mismatch = scout.reconcile_system_overview_response(
        200,
        valid_payload,
        expected_agent_ids={"a", "b"},
        dom_registered_text="2 registered system entities",
        dom_active_count=2,
    )
    assert active_mismatch.passed is False
    assert "dom_active_mismatch" in active_mismatch.detail

    zero_payload = {
        **valid_payload,
        "active_agents": [
            {"id": "a", "name": "A", "status": "standby"},
            {"id": "b", "name": "B", "status": "standby"},
        ],
    }
    zero_ok = scout.reconcile_system_overview_response(
        200,
        zero_payload,
        expected_agent_ids={"a", "b"},
        dom_registered_text="2 registered system entities",
        dom_active_count=0,
    )
    assert zero_ok.passed is True
    assert "active=0" in zero_ok.detail


@pytest.mark.parametrize(
    "case,status_code,payload,db_count,dom_count,role_scope_ok,expect_pass,snippet",
    [
        ("http_500", 500, {"error": "boom"}, 2, 0, True, False, "http_500"),
        ("empty_api_nonempty_db", 200, [], 2, 0, True, False, "api_empty_db_nonempty"),
        ("wrong_role_scope", 200, [{"id": "1", "status": "qualified"}, {"id": "2", "status": "qualified"}], 2, 2, False, False, "role_scope_mismatch"),
        ("pagination_mismatch", 200, [{"id": "1", "status": "qualified"}], 2, 1, True, False, "count_mismatch"),
        ("legitimate_empty", 200, [], 0, 0, True, True, "count=0"),
    ],
)
def test_reconcile_pipeline_response_contract(case, status_code, payload, db_count, dom_count, role_scope_ok, expect_pass, snippet):
    verdict = scout.reconcile_pipeline_response(
        status_code,
        payload,
        status_filter="qualified",
        db_expected_count=db_count,
        dom_count=dom_count,
        role_scope_ok=role_scope_ok,
    )
    assert verdict.passed is expect_pass, f"{case}: {verdict.detail}"
    assert snippet in verdict.detail


def test_init_db_isolation_guard():
    from scripts import init_db

    bad_env = {
        "SUPABASE_DB_SESSION_URL": "postgresql://u:p@db.prod.supabase.co:5432/postgres",
        "SUPABASE_DB_URL": "postgresql://u:p@localhost:54322/postgres",
        "SUPABASE_URL": "https://prod.supabase.co",
        "ENDUSER_UI_URL": "https://archon-enduser.vercel.app",
        "ARCHON_API_URL": "https://chiawei6-myrmidon.hf.space",
        "FORCE_PROD_INIT": "true",
    }
    issues = init_db.check_isolation_targets(bad_env)
    assert any("force_prod_init_forbidden" in i for i in issues)
    assert any("SUPABASE_DB_SESSION_URL" in i for i in issues)
    assert any("SUPABASE_URL" in i for i in issues)
    assert any("ENDUSER_UI_URL" in i for i in issues)
    assert any("ARCHON_API_URL" in i for i in issues)

    unknown_host_env = {
        "SUPABASE_DB_SESSION_URL": "postgresql://u:p@127.0.0.1:54322/postgres",
        "SUPABASE_DB_URL": "postgresql://u:p@127.0.0.1:54323/postgres",
        "SUPABASE_URL": "https://staging.example.com",
        "ENDUSER_UI_URL": "http://127.0.0.1:5173",
        "ARCHON_API_URL": "http://127.0.0.1:8181",
    }
    unknown_issues = init_db.check_isolation_targets(unknown_host_env)
    assert "db_target_mismatch" in unknown_issues
    assert any("SUPABASE_URL" in i for i in unknown_issues)

    local_env = {
        "SUPABASE_DB_SESSION_URL": "postgresql://postgres:postgres@127.0.0.1:54322/postgres",
        "SUPABASE_DB_URL": "postgresql://postgres:postgres@127.0.0.1:54322/postgres",
        "SUPABASE_URL": "http://127.0.0.1:54321",
        "ENDUSER_UI_URL": "http://127.0.0.1:5173",
        "ARCHON_API_URL": "http://127.0.0.1:8181",
    }
    assert init_db.check_isolation_targets(local_env) == []


@pytest.mark.parametrize(
    "case,payload,expected_ids,db_count,dom_count,expect_pass,snippet",
    [
        ("exact_ab", [{"id": "A", "status": "qualified"}, {"id": "B", "status": "qualified"}], {"A", "B"}, 2, 2, True, "count=2"),
        ("dup_aa", [{"id": "A", "status": "qualified"}, {"id": "A", "status": "qualified"}], {"A", "B"}, 2, 2, False, "duplicate_ids"),
        ("missing_none", [{"id": "A", "status": "qualified"}, {"id": None, "status": "qualified"}], {"A", "B"}, 2, 2, False, "missing_or_invalid_id"),
        ("mismatch_ac", [{"id": "A", "status": "qualified"}, {"id": "C", "status": "qualified"}], {"A", "B"}, 2, 2, False, "id_set_mismatch"),
        ("empty_ok", [], set(), 0, 0, True, "count=0"),
        ("wrong_status", [{"id": "A", "status": "qualified"}, {"id": "B", "status": "archived"}], {"A", "B"}, 2, 2, False, "count_mismatch"),
    ],
)
def test_reconcile_pipeline_id_integrity(case, payload, expected_ids, db_count, dom_count, expect_pass, snippet):
    verdict = scout.reconcile_pipeline_response(
        200,
        payload,
        status_filter="qualified",
        db_expected_count=db_count,
        dom_count=dom_count,
        role_scope_ok=True,
        expected_ids=expected_ids,
    )
    assert verdict.passed is expect_pass, f"{case}: {verdict.detail}"
    assert snippet in verdict.detail


@pytest.mark.asyncio
async def test_yaml_scenario_runner_blocks_before_auth_hook_when_not_isolated(tmp_path, monkeypatch):
    scenario_file = tmp_path / "write_scenario.yaml"
    scenario_file.write_text(
        "name: Write Test\n"
        "mode: scenario\n"
        "hooks:\n"
        "  before_auth:\n"
        "    - type: python_function\n"
        "      module: fake_mod\n"
        "      function: seed\n"
        "steps: []\n",
        encoding="utf-8",
    )
    hook_calls = 0

    class _FakeMod:
        @staticmethod
        def seed():
            nonlocal hook_calls
            hook_calls += 1

    monkeypatch.setenv("SUPABASE_URL", "https://prod.supabase.co")
    monkeypatch.delenv("SUPABASE_DB_SESSION_URL", raising=False)
    monkeypatch.setattr(scout.importlib, "import_module", lambda _name: _FakeMod)

    runner = scout.YAMLScenarioRunner(str(scenario_file), None, "model", False, True)
    verdict, video = await runner.run()
    assert video is None
    assert verdict.passed is False
    assert "stage=isolation_guard" in verdict.detail
    assert hook_calls == 0


@pytest.mark.parametrize(
    "case,payload,expected_statuses,db_count,dom_count,expect_pass,snippet",
    [
        (
            "exact_match",
            [{"id": "A", "status": "qualified"}, {"id": "B", "status": "new"}],
            {"A": "qualified", "B": "new"},
            1,
            1,
            True,
            "count=1",
        ),
        (
            "swapped_status",
            [{"id": "A", "status": "new"}, {"id": "B", "status": "qualified"}],
            {"A": "qualified", "B": "new"},
            1,
            1,
            False,
            "status_map_mismatch",
        ),
        (
            "reordered_valid",
            [{"id": "B", "status": "new"}, {"id": "A", "status": "qualified"}],
            {"A": "qualified", "B": "new"},
            1,
            1,
            True,
            "count=1",
        ),
        (
            "missing_status",
            [{"id": "A", "status": "qualified"}, {"id": "B", "status": None}],
            {"A": "qualified", "B": "new"},
            1,
            1,
            False,
            "missing_or_invalid_status",
        ),
    ],
)
def test_reconcile_pipeline_status_map_parity(case, payload, expected_statuses, db_count, dom_count, expect_pass, snippet):
    verdict = scout.reconcile_pipeline_response(
        200,
        payload,
        status_filter="qualified",
        db_expected_count=db_count,
        dom_count=dom_count,
        role_scope_ok=True,
        expected_ids=set(expected_statuses.keys()),
        expected_statuses=expected_statuses,
    )
    assert verdict.passed is expect_pass, f"{case}: {verdict.detail}"
    assert snippet in verdict.detail


def test_init_db_cli_clean_env_fails_on_isolation_guard_not_import():
    import subprocess

    repo_root = Path(__file__).resolve().parents[3]
    proc = subprocess.run(
        [sys.executable, "scripts/init_db.py"],
        cwd=str(repo_root),
        env={"PATH": "/usr/bin:/bin", "HOME": "/tmp"},
        capture_output=True,
        text=True,
        timeout=15,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 1
    assert "ModuleNotFoundError" not in output
    assert "missing_target:SUPABASE_DB_SESSION_URL" in output
