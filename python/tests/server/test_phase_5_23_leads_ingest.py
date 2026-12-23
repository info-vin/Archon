"""Tests for Phase 5.23: POST /internal/leads/ingest and Grok VM edge harvester."""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.server.api_routes.internal_api import router as internal_router
from src.server.auth.internal_auth import INTERNAL_HEADER
from src.server.services.crawling.clients.job104_client import JobData

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.grok_vm_lead_harvester import (  # noqa: E402
    load_harvester_config,
    run_harvester,
)


def _create_test_client() -> TestClient:
    app = FastAPI()
    app.include_router(internal_router)
    return TestClient(app)


def _sample_job_payload() -> dict[str, object]:
    return {
        "title": "AI Automation Engineer",
        "company": "Acme Corp",
        "location": "Taipei",
        "url": "https://www.104.com.tw/job/8abcd",
        "description": "Build LLM agents and workflow automation.",
        "source": "104",
        "keyword": "AI",
    }


class TestInternalLeadsIngestEndpoint:
    """Contract and fail-closed auth tests for POST /internal/leads/ingest."""

    def test_missing_internal_token_returns_401(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "expected-secret-token")
        client = _create_test_client()

        response = client.post("/internal/leads/ingest", json={"jobs": [_sample_job_payload()]})

        assert response.status_code == 401

    def test_missing_internal_token_with_empty_body_still_returns_401(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "expected-secret-token")
        client = _create_test_client()

        response = client.post("/internal/leads/ingest", json={"jobs": []})

        assert response.status_code == 401

    def test_wrong_internal_token_returns_403(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "expected-secret-token")
        client = _create_test_client()

        response = client.post(
            "/internal/leads/ingest",
            headers={INTERNAL_HEADER: "wrong-token"},
            json={"jobs": [_sample_job_payload()]},
        )

        assert response.status_code == 403

    def test_unset_server_token_fails_closed_with_403(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ARCHON_INTERNAL_TOKEN", raising=False)
        client = _create_test_client()

        response = client.post(
            "/internal/leads/ingest",
            headers={INTERNAL_HEADER: "any-token"},
            json={"jobs": [_sample_job_payload()]},
        )

        assert response.status_code == 403

    def test_empty_jobs_list_returns_422(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "expected-secret-token")
        client = _create_test_client()

        response = client.post(
            "/internal/leads/ingest",
            headers={INTERNAL_HEADER: "expected-secret-token"},
            json={"jobs": []},
        )

        assert response.status_code == 422

    def test_valid_token_delegates_to_job_board_service(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "expected-secret-token")
        client = _create_test_client()

        mock_service = MagicMock()
        mock_service.identify_leads_and_save = AsyncMock(return_value=1)

        with patch(
            "src.server.services.job_board_service.JobBoardService",
            return_value=mock_service,
        ):
            response = client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "expected-secret-token"},
                json={"jobs": [_sample_job_payload()]},
            )

        assert response.status_code == 200
        assert response.json() == {"status": "success", "received": 1, "saved": 1}
        mock_service.identify_leads_and_save.assert_awaited_once()
        passed_jobs = mock_service.identify_leads_and_save.call_args.args[0]
        assert len(passed_jobs) == 1
        assert isinstance(passed_jobs[0], JobData)
        assert passed_jobs[0].company == "Acme Corp"


class TestGrokVmLeadHarvester:
    """Unit tests for scripts/grok_vm_lead_harvester.py."""

    def test_load_config_fails_fast_when_env_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ARCHON_API_URL", raising=False)
        monkeypatch.delenv("ARCHON_INTERNAL_TOKEN", raising=False)

        with pytest.raises(RuntimeError, match="ARCHON_API_URL and ARCHON_INTERNAL_TOKEN"):
            load_harvester_config(dry_run=False, keywords_arg="AI")

    def test_load_config_allows_dry_run_without_archon_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ARCHON_API_URL", raising=False)
        monkeypatch.delenv("ARCHON_INTERNAL_TOKEN", raising=False)

        cfg = load_harvester_config(dry_run=True, keywords_arg="AI, Python")

        assert cfg.dry_run is True
        assert cfg.keywords == ["AI", "Python"]

    @pytest.mark.asyncio
    async def test_run_harvester_dry_run_skips_http_post(self) -> None:
        sample_job = JobData(
            title="AI Engineer",
            company="DryRun Co",
            url="https://www.104.com.tw/job/11111",
            description="LLM pipelines",
        )
        mock_crawler = MagicMock()
        mock_crawler.create_session.return_value = nullcontext(object())
        mock_crawler.search_jobs = AsyncMock(return_value=[sample_job])

        mock_http = MagicMock(spec=httpx.AsyncClient)
        mock_http.post = AsyncMock()

        cfg = load_harvester_config(dry_run=True, keywords_arg="AI", limit=5, max_pages=1)
        result = await run_harvester(cfg, crawler=mock_crawler, http_client=mock_http)

        assert result == {"status": "dry_run", "harvested": 1, "received": 0, "saved": 0}
        mock_http.post.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_run_harvester_posts_batches_with_internal_header(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARCHON_API_URL", "https://archon.example.com/")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "grok-secret-123")

        sample_job = JobData(
            title="Data Engineer",
            company="Ingest Co",
            url="https://www.104.com.tw/job/22222",
            description="ETL + RAG",
        )
        mock_crawler = MagicMock()
        mock_crawler.create_session.return_value = nullcontext(object())
        mock_crawler.search_jobs = AsyncMock(return_value=[sample_job])

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {"status": "success", "received": 1, "saved": 1}

        mock_active_response = MagicMock()
        mock_active_response.raise_for_status = MagicMock()
        mock_active_response.json.return_value = {"urls": []}

        mock_http = MagicMock(spec=httpx.AsyncClient)
        mock_http.post = AsyncMock(return_value=mock_response)
        mock_http.get = AsyncMock(return_value=mock_active_response)

        cfg = load_harvester_config(dry_run=False, keywords_arg="RAG", limit=5, max_pages=1)
        result = await run_harvester(cfg, crawler=mock_crawler, http_client=mock_http)

        assert result == {
            "status": "success",
            "harvested": 1,
            "received": 1,
            "saved": 1,
            "downstream_triggered": True,
            "liveness": {"checked": 0, "closed": 0, "archived": 0},
        }
        assert mock_http.post.await_count == 2
        first_call = mock_http.post.call_args_list[0]
        assert first_call.args[0] == "https://archon.example.com/internal/leads/ingest"
        assert first_call.kwargs["headers"] == {INTERNAL_HEADER: "grok-secret-123"}
        assert first_call.kwargs["json"]["jobs"][0]["company"] == "Ingest Co"
        second_call = mock_http.post.call_args_list[1]
        assert second_call.args[0] == "https://archon.example.com/internal/leads/trigger-downstream"
        assert second_call.kwargs["headers"] == {INTERNAL_HEADER: "grok-secret-123"}

    def test_load_config_uses_crawler_ssot_defaults_and_env_keywords(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("GROK_HARVESTER_KEYWORDS", raising=False)
        monkeypatch.setenv("CRAWLER_JOB_KEYWORDS", "AI Agent, RPA")
        monkeypatch.delenv("CRAWLER_104_AREA_CODES", raising=False)
        monkeypatch.delenv("CRAWLER_WAF_DELAY_MIN", raising=False)
        monkeypatch.delenv("CRAWLER_WAF_DELAY_MAX", raising=False)

        cfg = load_harvester_config(dry_run=True)

        assert cfg.keywords == ["AI Agent", "RPA"]
        assert cfg.area_codes == "6001001000,6001002000"
        assert cfg.limit == 32
        assert cfg.max_pages == 3
        assert cfg.batch_size == 10
        assert cfg.ingest_timeout_secs == 180.0
        assert cfg.delay_min == 6.0
        assert cfg.delay_max == 17.0
        assert cfg.max_total == len(cfg.keywords) * cfg.limit * cfg.max_pages

    @pytest.mark.asyncio
    async def test_push_leads_uses_configured_timeout_and_logs_batch_error(self) -> None:
        from scripts.grok_vm_lead_harvester import push_leads_to_archon

        job = JobData(title="AI Eng", company="Co", url="https://www.104.com.tw/job/9", description="d")
        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with patch("scripts.grok_vm_lead_harvester.httpx.AsyncClient", return_value=mock_cm) as mock_cls:
            with pytest.raises(httpx.ReadTimeout):
                await push_leads_to_archon([job], "https://hf.example.com", "tok", batch_size=5, timeout_secs=180.0)
            mock_cls.assert_called_once_with(timeout=180.0)

    @pytest.mark.asyncio
    async def test_run_harvester_enforces_max_total_and_stops_on_block(self) -> None:
        from src.server.services.crawling.clients.job104_client import CrawlerBlockedException

        jobs = [
            JobData(title=f"Role {i}", company=f"Co {i}", url=f"https://www.104.com.tw/job/{i}", description="d")
            for i in range(5)
        ]
        mock_crawler = MagicMock()
        mock_crawler.create_session.return_value = nullcontext(object())
        mock_crawler.search_jobs = AsyncMock(return_value=jobs)

        cfg = load_harvester_config(dry_run=True, keywords_arg="AI", limit=5, max_pages=2, max_total=3)
        res = await run_harvester(cfg, crawler=mock_crawler)
        assert res["harvested"] == 3

        blocked_crawler = MagicMock()
        blocked_crawler.create_session.return_value = nullcontext(object())
        blocked_crawler.search_jobs = AsyncMock(side_effect=CrawlerBlockedException("HTTP 403"))
        with pytest.raises(CrawlerBlockedException, match="HTTP 403"):
            await run_harvester(cfg, crawler=blocked_crawler)

    def test_job104_create_session_skips_db_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from src.server.services.crawling.clients.job104_client import Job104Crawler

        monkeypatch.delenv("CRAWLER_PROXY_URL", raising=False)
        with (
            patch("src.server.services.settings_service.SettingsService") as mock_settings_cls,
            patch("curl_cffi.requests.Session") as mock_session_cls,
        ):
            Job104Crawler().create_session(use_db_settings=False)
            mock_settings_cls.assert_not_called()
            mock_session_cls.assert_called_once_with(impersonate="chrome120", timeout=20.0, proxies=None)


class TestPhase72LivenessLoop:
    """Tests for 104 switch parsing, active-urls/mark-closed internal API, and harvester sync."""

    def test_parse_job_detail_switch_and_filters_104_company_url(self) -> None:
        from src.server.services.crawling.clients.job104_client import parse_job_detail_payload

        p_on = parse_job_detail_payload({"data": {"switch": "on", "header": {"custUrl": "https://www.104.com.tw/company/abc"}}})
        assert p_on["is_open"] is True
        assert p_on["company_website"] is None

        p_off = parse_job_detail_payload({"data": {"switch": "off", "header": {"custUrl": "https://www.relay.com.tw/"}}})
        assert p_off["is_open"] is False
        assert p_off["company_website"] == "https://www.relay.com.tw/"

        p_none = parse_job_detail_payload({"data": {}})
        assert p_none["is_open"] is None

    def test_check_job_is_open_sync_raises_on_403(self) -> None:
        from src.server.services.crawling.clients.job104_client import CrawlerBlockedException, Job104Crawler

        mock_session = MagicMock()
        mock_resp = MagicMock(status_code=403, headers={})
        mock_session.get.return_value = mock_resp
        with pytest.raises(CrawlerBlockedException):
            Job104Crawler().check_job_is_open_sync(mock_session, "https://www.104.com.tw/job/94ovx")

    def test_active_urls_and_mark_closed_auth_and_filter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-tok")
        client = _create_test_client()

        assert client.get("/internal/leads/active-urls").status_code == 401
        assert client.post("/internal/leads/mark-closed", json={"closed_urls": []}).status_code == 401
        assert (
            client.get("/internal/leads/active-urls", headers={INTERNAL_HEADER: "bad"}).status_code == 403
        )

        mock_sb = MagicMock()
        with (
            patch("src.server.utils.get_supabase_client", return_value=mock_sb),
            patch(
                "src.server.repositories.base_repository.BaseRepository.execute_query",
                return_value=(True, {"data": [{"source_job_url": "https://www.104.com.tw/job/94ovx"}]}),
            ),
            patch("src.server.services.scheduler.utils.log_patrol_event") as mock_log,
        ):
            r_get = client.get("/internal/leads/active-urls", headers={INTERNAL_HEADER: "secret-tok"})
            assert r_get.status_code == 200
            assert r_get.json() == {"urls": ["https://www.104.com.tw/job/94ovx"]}

            r_post = client.post(
                "/internal/leads/mark-closed",
                headers={INTERNAL_HEADER: "secret-tok"},
                json={"closed_urls": ["https://www.104.com.tw/job/94ovx", "https://www.104.com.tw/job/94ovx"]},
            )
            assert r_post.status_code == 200
            assert r_post.json() == {"archived": 1}
            mock_log.assert_called_once()
            # Ensure update only targets status='qualified'
            mock_sb.table().update().eq.assert_called_with("status", "qualified")

    @pytest.mark.asyncio
    async def test_sync_closed_qualified_leads_only_archives_explicit_false_and_stops_on_block(self) -> None:
        from scripts.grok_vm_lead_harvester import sync_closed_qualified_leads

        from src.server.services.crawling.clients.job104_client import CrawlerBlockedException

        mock_http = MagicMock()
        r_active = MagicMock()
        r_active.raise_for_status.return_value = None
        r_active.json.return_value = {
            "urls": [
                "https://www.104.com.tw/job/open1",
                "https://www.104.com.tw/job/unknown1",
                "https://www.104.com.tw/job/closed1",
            ]
        }
        r_mark = MagicMock()
        r_mark.raise_for_status.return_value = None
        r_mark.json.return_value = {"archived": 1}
        mock_http.get = AsyncMock(return_value=r_active)
        mock_http.post = AsyncMock(return_value=r_mark)

        mock_crawler = MagicMock()
        mock_crawler.create_session.return_value = nullcontext(object())
        mock_crawler.check_job_is_open_sync.side_effect = [True, None, False]

        res = await sync_closed_qualified_leads(
            "https://hf.example.com",
            "tok",
            crawler=mock_crawler,
            http_client=mock_http,
            delay_min=0.0,
            delay_max=0.0,
        )
        assert res == {"checked": 3, "closed": 1, "archived": 1}
        mock_http.post.assert_awaited_once()
        sent_urls = mock_http.post.call_args.kwargs["json"]["closed_urls"]
        assert sent_urls == ["https://www.104.com.tw/job/closed1"]

        # On WAF block, abort immediately without calling mark-closed
        mock_http.post.reset_mock()
        mock_crawler.check_job_is_open_sync.side_effect = CrawlerBlockedException("HTTP 403")
        res_blk = await sync_closed_qualified_leads(
            "https://hf.example.com",
            "tok",
            crawler=mock_crawler,
            http_client=mock_http,
            delay_min=0.0,
            delay_max=0.0,
        )
        assert res_blk == {"checked": 0, "closed": 0, "archived": 0}
        mock_http.post.assert_not_awaited()

    def test_trigger_downstream_auth_and_scheduler_delegation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-tok")
        client = _create_test_client()

        assert client.post("/internal/leads/trigger-downstream").status_code == 401
        assert (
            client.post("/internal/leads/trigger-downstream", headers={INTERNAL_HEADER: "bad"}).status_code == 403
        )

        mock_sched = MagicMock()
        mock_sched._scheduler = MagicMock(running=False)
        with patch("src.server.services.scheduler_service.scheduler_service", mock_sched):
            resp_503 = client.post(
                "/internal/leads/trigger-downstream",
                headers={INTERNAL_HEADER: "secret-tok"},
            )
        assert resp_503.status_code == 503
        mock_sched.trigger_lead_downstream_events.assert_not_called()

        mock_sched._scheduler.running = True
        mock_sched.trigger_lead_downstream_events.return_value = [
            "alice_sales_radar",
            "bob_market_report",
        ]
        with patch("src.server.services.scheduler_service.scheduler_service", mock_sched):
            resp = client.post(
                "/internal/leads/trigger-downstream",
                headers={INTERNAL_HEADER: "secret-tok"},
            )
        assert resp.status_code == 200
        assert resp.json() == {
            "status": "triggered",
            "triggered": ["alice_sales_radar", "bob_market_report"],
        }
        mock_sched.trigger_lead_downstream_events.assert_called_once()

    @pytest.mark.asyncio
    async def test_push_leads_retries_transient_502_and_succeeds(self) -> None:
        from scripts.grok_vm_lead_harvester import push_leads_to_archon

        job = JobData(title="AI Eng", company="Retry Co", url="https://www.104.com.tw/job/502", description="d")
        req = httpx.Request("POST", "https://hf.example.com/internal/leads/ingest")
        resp_502 = httpx.Response(502, request=req)
        err_502 = httpx.HTTPStatusError("502 Bad Gateway", request=req, response=resp_502)

        ok_resp = MagicMock()
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {"received": 1, "saved": 1}

        mock_http = MagicMock(spec=httpx.AsyncClient)
        mock_http.post = AsyncMock(side_effect=[err_502, ok_resp])

        res = await push_leads_to_archon(
            [job],
            "https://hf.example.com",
            "tok",
            batch_size=1,
            http_client=mock_http,
            retry_delays=(0.0,),
        )
        assert res == {"received": 1, "saved": 1}
        assert mock_http.post.await_count == 2

    @pytest.mark.asyncio
    async def test_run_harvester_triggers_downstream_in_finally_after_partial_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARCHON_API_URL", "https://hf.example.com")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok")

        jobs = [
            JobData(title=f"Role {i}", company=f"Co {i}", url=f"https://www.104.com.tw/job/{i}", description="d")
            for i in range(2)
        ]
        mock_crawler = MagicMock()
        mock_crawler.create_session.return_value = nullcontext(object())
        mock_crawler.search_jobs = AsyncMock(return_value=jobs)

        ok_batch = MagicMock()
        ok_batch.raise_for_status.return_value = None
        ok_batch.json.return_value = {"received": 1, "saved": 1}

        ok_downstream = MagicMock()
        ok_downstream.raise_for_status.return_value = None
        ok_downstream.json.return_value = {"status": "triggered", "triggered": ["alice_sales_radar", "bob_market_report"]}

        mock_http = MagicMock(spec=httpx.AsyncClient)
        mock_http.post = AsyncMock(side_effect=[ok_batch, httpx.ReadTimeout("timeout"), ok_downstream])

        cfg = load_harvester_config(dry_run=False, keywords_arg="AI", limit=5, max_pages=1, batch_size=1)
        with pytest.raises(httpx.ReadTimeout):
            await run_harvester(cfg, crawler=mock_crawler, http_client=mock_http)

        called_urls = [c.args[0] for c in mock_http.post.call_args_list]
        assert called_urls == [
            "https://hf.example.com/internal/leads/ingest",
            "https://hf.example.com/internal/leads/ingest",
            "https://hf.example.com/internal/leads/trigger-downstream",
        ]

    @pytest.mark.asyncio
    async def test_run_harvester_skips_downstream_when_saved_is_zero(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARCHON_API_URL", "https://hf.example.com")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok")

        job = JobData(title="Role", company="Co", url="https://www.104.com.tw/job/0", description="d")
        mock_crawler = MagicMock()
        mock_crawler.create_session.return_value = nullcontext(object())
        mock_crawler.search_jobs = AsyncMock(return_value=[job])

        ok_batch = MagicMock()
        ok_batch.raise_for_status.return_value = None
        ok_batch.json.return_value = {"received": 1, "saved": 0}

        ok_active = MagicMock()
        ok_active.raise_for_status.return_value = None
        ok_active.json.return_value = {"urls": []}

        mock_http = MagicMock(spec=httpx.AsyncClient)
        mock_http.post = AsyncMock(return_value=ok_batch)
        mock_http.get = AsyncMock(return_value=ok_active)

        cfg = load_harvester_config(dry_run=False, keywords_arg="AI", limit=5, max_pages=1, batch_size=1)
        res = await run_harvester(cfg, crawler=mock_crawler, http_client=mock_http)

        assert res["downstream_triggered"] is False
        assert [c.args[0] for c in mock_http.post.call_args_list] == [
            "https://hf.example.com/internal/leads/ingest"
        ]

    def test_existing_urls_endpoint_auth_and_delegation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "secret-tok")
        client = _create_test_client()

        assert client.post("/internal/leads/existing-urls", json={"urls": []}).status_code == 401
        assert (
            client.post(
                "/internal/leads/existing-urls",
                headers={INTERNAL_HEADER: "bad"},
                json={"urls": []},
            ).status_code
            == 403
        )

        mock_svc = MagicMock()
        mock_svc._fetch_existing_urls.return_value = {"https://www.104.com.tw/job/old1"}
        with patch("src.server.services.job_board_service.JobBoardService", return_value=mock_svc):
            resp = client.post(
                "/internal/leads/existing-urls",
                headers={INTERNAL_HEADER: "secret-tok"},
                json={"urls": ["https://www.104.com.tw/job/old1", "https://www.104.com.tw/job/new1"]},
            )
        assert resp.status_code == 200
        assert resp.json() == {"existing_urls": ["https://www.104.com.tw/job/old1"]}
        mock_svc._fetch_existing_urls.assert_called_once()

    @pytest.mark.asyncio
    async def test_harvest_jobs_round_robin_and_per_page_error_isolation(self) -> None:
        from scripts.grok_vm_lead_harvester import harvest_jobs

        from src.server.services.crawling.clients.job104_client import CrawlerBlockedException

        calls: list[tuple[str, int]] = []

        async def _fake_search(kw: str, limit: int = 8, client: object = None, page: int = 1, area_codes: str | None = None) -> list[JobData]:
            calls.append((kw, page))
            if kw == "KW2" and page == 1:
                raise RuntimeError("transient parse error")
            if kw == "KW1" and page == 1:
                return []
            return [JobData(title=f"{kw}-{page}", company="Co", url=f"https://www.104.com.tw/job/{kw}-{page}", description="d")]

        mock_crawler = MagicMock()
        mock_crawler.create_session.return_value = nullcontext(object())
        mock_crawler.search_jobs = AsyncMock(side_effect=_fake_search)

        jobs = await harvest_jobs(["KW1", "KW2", "KW3"], limit=1, max_pages=2, crawler=mock_crawler, max_total=3)
        assert calls == [("KW1", 1), ("KW2", 1), ("KW3", 1), ("KW1", 2), ("KW2", 2)]
        assert [j.keyword for j in jobs] == ["KW3", "KW1", "KW2"]

        # WAF block must still abort immediately
        mock_crawler.search_jobs = AsyncMock(side_effect=CrawlerBlockedException("HTTP 403"))
        with pytest.raises(CrawlerBlockedException, match="HTTP 403"):
            await harvest_jobs(["KW1", "KW2"], limit=1, max_pages=2, crawler=mock_crawler)

    @pytest.mark.asyncio
    async def test_wait_for_api_ready_retries_and_times_out(self) -> None:
        from scripts.grok_vm_lead_harvester import wait_for_api_ready

        responses = [
            httpx.Response(502, text="Bad Gateway"),
            httpx.Response(200, json={"status": "starting", "ready": False}),
            httpx.Response(200, json={"status": "healthy", "ready": True}),
        ]
        mock_client = MagicMock()
        mock_client.get = AsyncMock(side_effect=responses)

        with patch("scripts.grok_vm_lead_harvester.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            ok = await wait_for_api_ready(
                "https://hf.example.com/",
                timeout_secs=30.0,
                base_delay_secs=0.01,
                max_delay_secs=0.02,
                http_client=mock_client,
            )

        assert ok is True
        assert mock_client.get.await_count == 3
        assert mock_sleep.await_count == 2
        mock_client.get.assert_awaited_with("https://hf.example.com/health", timeout=10.0)

        mock_timeout_client = MagicMock()
        mock_timeout_client.get = AsyncMock(return_value=httpx.Response(503, text="Starting"))
        with (
            patch("scripts.grok_vm_lead_harvester.asyncio.sleep", new_callable=AsyncMock),
            pytest.raises(TimeoutError, match="Backend not ready"),
        ):
            await wait_for_api_ready(
                "https://hf.example.com",
                timeout_secs=0.0,
                base_delay_secs=0.01,
                max_delay_secs=0.02,
                http_client=mock_timeout_client,
            )

    @pytest.mark.asyncio
    async def test_run_harvester_waits_for_ready_before_harvesting(self) -> None:
        events: list[str] = []

        async def _fake_wait(*_args: object, **_kwargs: object) -> bool:
            events.append("wait")
            return True

        async def _fake_harvest(*_args: object, **_kwargs: object) -> list[JobData]:
            events.append("harvest")
            return []

        cfg = load_harvester_config(dry_run=True, keywords_arg="AI")
        with (
            patch("scripts.grok_vm_lead_harvester.wait_for_api_ready", side_effect=_fake_wait),
            patch("scripts.grok_vm_lead_harvester.harvest_jobs", side_effect=_fake_harvest),
        ):
            res = await run_harvester(cfg, wait_for_ready=True)

        assert res["status"] == "dry_run"
        assert events == ["wait", "harvest"]

        mock_harvest = AsyncMock()
        with (
            patch(
                "scripts.grok_vm_lead_harvester.wait_for_api_ready",
                side_effect=TimeoutError("Backend not ready"),
            ),
            patch("scripts.grok_vm_lead_harvester.harvest_jobs", mock_harvest),
            pytest.raises(TimeoutError, match="Backend not ready"),
        ):
            await run_harvester(cfg, wait_for_ready=True)

        mock_harvest.assert_not_awaited()


@pytest.mark.parametrize(("success", "data", "expected"), [(False, [], 503), (True, None, 503), (True, [], 200)])
def test_existing_urls_distinguishes_db_outage_from_empty(monkeypatch, success, data, expected):
    from src.server.services.job_board_service import JobBoardService

    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    client = _create_test_client()
    with patch.object(JobBoardService, "__init__", return_value=None), patch.object(
        JobBoardService, "supabase", MagicMock(), create=True
    ), patch.object(JobBoardService, "execute_query", return_value=(success, {"data": data})):
        response = client.post(
            "/internal/leads/existing-urls",
            headers={INTERNAL_HEADER: "test-only"},
            json={"urls": ["https://example.invalid/job/a"]},
        )
    assert response.status_code == expected
    if expected == 200:
        assert response.json() == {"existing_urls": []}
    else:
        assert "existing_urls" not in response.json()
