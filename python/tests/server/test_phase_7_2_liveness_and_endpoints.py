"""Tests for Phase 7.2: 104 switch parsing, active-urls/mark-closed/existing-urls/trigger-downstream APIs."""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.server.api_routes.internal_api import router as internal_router
from src.server.auth.internal_auth import INTERNAL_HEADER

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.harvester_crawl import sync_closed_qualified_leads  # noqa: E402

from src.server.services.crawling.clients.job104_client import (  # noqa: E402
    CrawlerBlockedException,
    Job104Crawler,
    parse_job_detail_payload,
)


def _create_test_client() -> TestClient:
    app = FastAPI()
    app.include_router(internal_router)
    return TestClient(app)


class TestPhase72LivenessLoop:
    """Tests for 104 switch parsing, active-urls/mark-closed internal API, and harvester sync."""

    def test_parse_job_detail_switch_and_filters_104_company_url(self) -> None:
        p_on = parse_job_detail_payload({"data": {"switch": "on", "header": {"custUrl": "https://www.104.com.tw/company/abc"}}})
        assert p_on["is_open"] is True
        assert p_on["company_website"] is None

        p_off = parse_job_detail_payload({"data": {"switch": "off", "header": {"custUrl": "https://www.relay.com.tw/"}}})
        assert p_off["is_open"] is False
        assert p_off["company_website"] == "https://www.relay.com.tw/"

        p_none = parse_job_detail_payload({"data": {}})
        assert p_none["is_open"] is None

    def test_check_job_is_open_sync_raises_on_403(self) -> None:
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
            mock_sb.table().update().eq.assert_called_with("status", "qualified")

    @pytest.mark.asyncio
    async def test_sync_closed_qualified_leads_only_archives_explicit_false_and_stops_on_block(self) -> None:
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
