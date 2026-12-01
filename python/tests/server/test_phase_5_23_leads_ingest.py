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

        mock_http = MagicMock(spec=httpx.AsyncClient)
        mock_http.post = AsyncMock(return_value=mock_response)

        cfg = load_harvester_config(dry_run=False, keywords_arg="RAG", limit=5, max_pages=1)
        result = await run_harvester(cfg, crawler=mock_crawler, http_client=mock_http)

        assert result == {"status": "success", "harvested": 1, "received": 1, "saved": 1}
        mock_http.post.assert_awaited_once()
        call_args = mock_http.post.call_args
        assert call_args.args[0] == "https://archon.example.com/internal/leads/ingest"
        assert call_args.kwargs["headers"] == {INTERNAL_HEADER: "grok-secret-123"}
        assert call_args.kwargs["json"]["jobs"][0]["company"] == "Ingest Co"
