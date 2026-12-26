"""Tests for Phase 7.2: edge harvester transient retries, downstream-finally, round-robin, and readiness."""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.server.services.crawling.clients.job104_client import CrawlerBlockedException, JobData

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvester_client import push_leads_to_archon, wait_for_api_ready  # noqa: E402
from scripts.harvester_config import load_harvester_config  # noqa: E402
from scripts.harvester_crawl import harvest_jobs  # noqa: E402


class TestPhase72LivenessLoop:
    """Resilience tests for harvester retries, downstream finally, round-robin, and readiness polling."""

    @pytest.mark.asyncio
    async def test_push_leads_retries_transient_502_and_succeeds(self) -> None:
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

    @pytest.mark.asyncio
    async def test_harvest_jobs_round_robin_and_per_page_error_isolation(self) -> None:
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

        mock_crawler.search_jobs = AsyncMock(side_effect=CrawlerBlockedException("HTTP 403"))
        with pytest.raises(CrawlerBlockedException, match="HTTP 403"):
            await harvest_jobs(["KW1", "KW2"], limit=1, max_pages=2, crawler=mock_crawler)

    @pytest.mark.asyncio
    async def test_wait_for_api_ready_retries_and_times_out(self) -> None:
        responses = [
            httpx.Response(502, text="Bad Gateway"),
            httpx.Response(200, json={"status": "starting", "ready": False}),
            httpx.Response(200, json={"status": "healthy", "ready": True}),
        ]
        mock_client = MagicMock()
        mock_client.get = AsyncMock(side_effect=responses)

        with patch("scripts.harvester_client.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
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
            patch("scripts.harvester_client.asyncio.sleep", new_callable=AsyncMock),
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
