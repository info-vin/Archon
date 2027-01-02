"""Comprehensive offline tests for Phase 7.3.2 P2: per-item persistence, 9+1+20 resume, partial DB, concurrency."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvest_journal import HarvestJournal  # noqa: E402

from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.config.model_ssot import get_model_path  # noqa: E402
from src.server.schemas.settings import CrawlerJobConfig  # noqa: E402
from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG  # noqa: E402
from src.server.services.crawling.clients.job104_client import Job104Crawler, JobData  # noqa: E402
from src.server.services.llm.decisions_client import DecisionsUnavailableError  # noqa: E402
from src.server.services.token_usage_service import TokenUsageService  # noqa: E402
from tests.server.p2_reconciliation_helpers import (  # noqa: E402
    InMemorySupabase,
    create_app,
    make_harvester_config,
    make_job,
)


@pytest.mark.asyncio
async def test_9_plus_1_plus_20_failure_closure_and_cross_day_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """9 eliminated + 1 Judge technical failure closes batch 3 as failed (503); cross-day resume sends 20 unsent with 0 re-eval."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

    db = InMemorySupabase()
    fail_once = {"j9": True}
    prompts: list[str] = []
    llm_calls_by_url: dict[str, int] = {}

    async def _fake_generate_llm(self: Any, prompt_name: str, **_kwargs: Any) -> str:
        prompts.append(prompt_name)
        if prompt_name == "ALICE_HYDE_BASELINE":
            await TokenUsageService.log_usage(
                request_id=f"req-hyde-{len(prompts)}",
                model=get_model_path("DEFAULT_TEXT"),
                provider="gemini",
                input_tokens=80,
                output_tokens=20,
                context_type=f"lead_evaluator_{prompt_name}",
            )
            return "HyDE baseline"
        if prompt_name == "ALICE_INFER_NEED":
            await TokenUsageService.log_usage(
                request_id=f"req-need-{len(prompts)}",
                model=get_model_path("DEFAULT_TEXT"),
                provider="gemini",
                input_tokens=50,
                output_tokens=10,
                context_type=f"lead_evaluator_{prompt_name}",
            )
            return "Automate manual workflow"
        title = _kwargs["format_kwargs"]["title"]
        url_key = title.split("::")[-1] if "::" in title else title
        llm_calls_by_url[url_key] = llm_calls_by_url.get(url_key, 0) + 1
        await TokenUsageService.log_usage(
            request_id=f"req-{prompt_name}-{url_key}",
            model=get_model_path("DEFAULT_TEXT"),
            provider="gemini",
            input_tokens=100,
            output_tokens=20,
            context_type=f"lead_evaluator_{prompt_name}",
        )
        idx = int(url_key.lstrip("j"))
        if idx == 9 and fail_once["j9"]:
            fail_once["j9"] = False
            return "NOT_VALID_JSON_RAW_SECRET_LEAK"
        if idx < 9:
            return '{"category": "X", "confidence": 0.9, "reason": "Not a fit"}'
        return '{"category": "A", "confidence": 0.92, "reason": "Strong fit", "role_level": "architect_lead", "tech_depth": "system_architecture"}'

    all_jobs = [make_job(i, title=f"AI Engineer::j{i}") for i in range(30)]

    crawler = Job104Crawler()
    session = MagicMock()
    session.get.return_value.status_code = 200
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(session))
    crawler._fetch_from_104_sync = MagicMock(return_value=all_jobs)
    crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": f"desc {i}"} for i in range(30)])
    crawler.check_job_is_open_sync = MagicMock(return_value=True)

    mock_scheduler = MagicMock()
    mock_scheduler._scheduler = MagicMock(running=True)
    mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar", "bob_market_report"])

    cfg = make_harvester_config()
    journal_path = tmp_path / "harvest.sqlite3"
    app = create_app()

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response", _fake_generate_llm),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
        patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
    ):
        asgi = httpx.ASGITransport(app=app)
        block_audit_once = {"flag": True}

        async def _day1_audit_503_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.startswith("/internal/leads/run-audit/") and block_audit_once["flag"]:
                block_audit_once["flag"] = False
                return httpx.Response(503, json={"detail": "transient audit unavailable"})
            return await asgi.handle_async_request(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(_day1_audit_503_handler), base_url="http://testserver") as client:
            journal = HarvestJournal(journal_path)
            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                await run_harvester(cfg, crawler=crawler, http_client=client, journal=journal)
            assert exc_info.value.response.status_code == 503
            run_id = journal.run_id
            old_day = journal.day
            for tbl in ("runs", "pages", "items", "batches"):
                journal.db.execute(f"UPDATE {tbl} SET day='2026-12-25' WHERE day=?", (old_day,))
            journal.db.commit()
            journal.db.close()

            assert len(db.leads) == 0
            assert len(db.receipt_items) == 10
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "rejected") == 9
            failed_item_row = [r for r in db.receipt_items.values() if r["item_status"] == "failed"][0]
            assert failed_item_row["error_code"] == "judge_non_object_json"
            assert failed_item_row["has_unknown_side_effect"] is False
            assert any(u.get("run_id") == run_id and u.get("item_index") == 9 for u in db.token_usage)

            calls_before_resume = dict(llm_calls_by_url)
            journal2 = HarvestJournal(journal_path)
            res = await run_harvester(cfg, crawler=crawler, http_client=client, journal=journal2)
            payload = json.loads(journal2.db.execute(
                "SELECT payload FROM batches WHERE action='ingest' AND response IS NOT NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()[0])
            journal2.db.close()

            # Replay a completed batch through the API and check even unmetered baseline calls.
            before = (len(prompts), len(db.token_usage))
            assert before[0] > 0
            replay = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload)
            assert replay.status_code == 200
            assert replay.json()["saved"] == len(payload["jobs"]) > 0
            assert (len(prompts), len(db.token_usage)) == before

            assert res["status"] == "completed_with_failures"
            assert res["saved"] == 20
            assert res["failed"] == 1
            assert res["downstream_triggered"] is True
            assert len(db.leads) == 20
            assert mock_scheduler.trigger_lead_downstream_events.call_count == 1
            for idx in range(10):
                assert llm_calls_by_url[f"j{idx}"] == calls_before_resume[f"j{idx}"]

            audit_resp = await client.get(
                f"/internal/leads/run-audit/{run_id}",
                headers={INTERNAL_HEADER: "test-only"},
            )
            assert audit_resp.status_code == 200
            audit = audit_resp.json()
            assert audit["unique_saved_leads"] == 20
            assert audit["downstream_trigger_count"] == 1
            assert audit["token_usage"]["calls"] >= 30
            assert audit["roi"]["roi_status"] == "insufficient_data"
            assert audit["roi"]["roi"] is None


@pytest.mark.asyncio
async def test_partial_persist_saves_qualified_and_triggers_downstream_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Partial DB persist in a failing batch persists the 2 valid leads, closes batch as failed (503), and triggers downstream once on resume."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

    db = InMemorySupabase()
    jobs = [make_job(i, title=f"AI Engineer::j{i}") for i in range(10)]

    hyde_seq = {"n": 0}

    async def _fake_generate_llm(self: Any, prompt_name: str, **_kwargs: Any) -> str:
        if prompt_name == "ALICE_HYDE_BASELINE":
            hyde_seq["n"] += 1
            await TokenUsageService.log_usage(
                request_id=f"req-partial-hyde-{hyde_seq['n']}",
                model=get_model_path("DEFAULT_TEXT"),
                provider="gemini",
                input_tokens=80,
                output_tokens=20,
                context_type=f"lead_evaluator_{prompt_name}",
            )
            return "HyDE"
        if prompt_name == "ALICE_INFER_NEED":
            hyde_seq["n"] += 1
            await TokenUsageService.log_usage(
                request_id=f"req-partial-need-{hyde_seq['n']}",
                model=get_model_path("DEFAULT_TEXT"),
                provider="gemini",
                input_tokens=50,
                output_tokens=10,
                context_type=f"lead_evaluator_{prompt_name}",
            )
            return "Need AI"
        title = _kwargs["format_kwargs"]["title"]
        url_key = title.split("::")[-1]
        await TokenUsageService.log_usage(
            request_id=f"req-{prompt_name}-{url_key}",
            model=get_model_path("DEFAULT_TEXT"),
            provider="gemini",
            input_tokens=100,
            output_tokens=20,
            context_type=f"lead_evaluator_{prompt_name}",
        )
        idx = int(url_key.lstrip("j"))
        if idx in (0, 1):
            return '{"category": "A", "confidence": 0.9, "reason": "Great fit"}'
        if idx == 9:
            return '{"category": "Z", "confidence": 0.9}'
        return '{"category": "X", "confidence": 0.9, "reason": "Skip"}'

    crawler = Job104Crawler()
    session = MagicMock()
    session.get.return_value.status_code = 200
    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(session))
    crawler._fetch_from_104_sync = MagicMock(return_value=jobs)
    crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": f"desc {i}"} for i in range(10)])
    crawler.check_job_is_open_sync = MagicMock(return_value=True)

    mock_scheduler = MagicMock()
    mock_scheduler._scheduler = MagicMock(running=True)
    mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])
    cfg = make_harvester_config()
    cfg.max_total = 10
    journal_path = tmp_path / "partial.sqlite3"
    app = create_app()

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response", _fake_generate_llm),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
        patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            journal = HarvestJournal(journal_path)
            res = await run_harvester(cfg, crawler=crawler, http_client=client, journal=journal)
            journal.db.close()

            assert len(db.leads) == 2
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "saved") == 2
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "rejected") == 7
            assert sum(1 for r in db.receipt_items.values() if r["item_status"] == "failed") == 1
            assert res["status"] == "completed_with_failures"
            assert res["saved"] == 2
            assert res["failed"] == 1
            assert res["downstream_triggered"] is True
            assert mock_scheduler.trigger_lead_downstream_events.call_count == 1

            journal2 = HarvestJournal(journal_path)
            res2 = await run_harvester(cfg, crawler=crawler, http_client=client, journal=journal2)
            journal2.db.close()
            assert res2["status"] == "completed_with_failures"
            assert res2["saved"] == 2
            assert res2["failed"] == 1
            assert res2["downstream_triggered"] is True
            assert len(db.leads) == 2
            assert mock_scheduler.trigger_lead_downstream_events.call_count == 1


@pytest.mark.asyncio
async def test_persisted_then_lost_response_concurrency_and_conflict_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify persisted-then-lost-response zero-model replay, true concurrent 409, and different-content 409."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)

    db = InMemorySupabase()
    app = create_app()
    asgi = httpx.ASGITransport(app=app)
    job = make_job(1).model_dump(mode="json")

    started = asyncio.Event()
    release = asyncio.Event()
    service_calls = 0

    async def _slow_save(_jobs: list[JobData], **_kw: Any) -> int:
        nonlocal service_calls
        service_calls += 1
        started.set()
        await release.wait()
        return 1

    mock_svc = MagicMock()
    mock_svc.identify_leads_and_save = AsyncMock(side_effect=_slow_save)

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.JobBoardService", return_value=mock_svc),
    ):
        async with httpx.AsyncClient(transport=asgi, base_url="http://testserver") as client:
            p1 = {"run_id": "run-conc", "batch_id": "b-1", "jobs": [job]}
            p1_diff = {"run_id": "run-conc", "batch_id": "b-1", "jobs": [make_job(99).model_dump(mode="json")]}
            t1 = asyncio.create_task(client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=p1))
            await started.wait()
            r_conc = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=p1)
            r_diff = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=p1_diff)
            release.set()
            r1 = await t1
            assert r_conc.status_code == 409
            assert r_diff.status_code == 409
            assert r1.status_code == 200
            assert service_calls == 1

            drop_once = True

            async def _drop_handler(request: httpx.Request) -> httpx.Response:
                nonlocal drop_once
                resp = await asgi.handle_async_request(request)
                if request.url.path == "/internal/leads/ingest" and drop_once:
                    drop_once = False
                    raise httpx.RemoteProtocolError("lost response after DB commit")
                return resp

            cfg = make_harvester_config()
            cfg.max_total = 1
            c = Job104Crawler()
            sess = MagicMock()
            sess.get.return_value.status_code = 200
            monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(sess))
            c._fetch_from_104_sync = MagicMock(return_value=[make_job(2)])
            c._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "d"})
            c.check_job_is_open_sync = MagicMock(return_value=True)

            mock_scheduler = MagicMock()
            mock_scheduler._scheduler = MagicMock(running=True)
            mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

            jpath = tmp_path / "lost.sqlite3"
            with patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler):
                async with httpx.AsyncClient(transport=httpx.MockTransport(_drop_handler), base_url="http://testserver") as drop_client:
                    journal = HarvestJournal(jpath)
                    with pytest.raises(httpx.RemoteProtocolError):
                        await run_harvester(cfg, crawler=c, http_client=drop_client, journal=journal)
                    journal.db.close()

                    calls_after_drop = service_calls
                    journal2 = HarvestJournal(jpath)
                    res = await run_harvester(cfg, crawler=c, http_client=drop_client, journal=journal2)
                    journal2.db.close()

            assert res["status"] == "success"
            assert res["saved"] == 1
            assert service_calls == calls_after_drop
