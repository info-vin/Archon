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

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvester_client import push_leads_to_archon  # noqa: E402
from scripts.harvester_config import load_harvester_config  # noqa: E402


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
        job = JobData(title="AI Eng", company="Co", url="https://www.104.com.tw/job/9", description="d")
        mock_client = MagicMock()
        mock_client.post = AsyncMock(side_effect=httpx.ReadTimeout("timed out"))
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with patch("scripts.harvester_client.httpx.AsyncClient", return_value=mock_cm) as mock_cls:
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
