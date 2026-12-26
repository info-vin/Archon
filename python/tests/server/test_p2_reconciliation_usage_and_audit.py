"""P2 reconciliation tests: usage metadata / token_usage failure guards and run-audit pagination."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402

from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.schemas.settings import CrawlerJobConfig  # noqa: E402
from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG  # noqa: E402
from src.server.services.lead_receipt_audit import build_run_reconciliation_report  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from src.server.services.llm.decisions_client import DecisionsUnavailableError  # noqa: E402
from tests.server.p2_reconciliation_helpers import (  # noqa: E402
    InMemorySupabase,
    create_app,
    make_harvester_config,
    make_job,
)


@pytest.mark.asyncio
async def test_usage_failure_or_missing_metadata_blocks_failed_closure_and_item_read_error_returns_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing usage_metadata or token_usage persist error marks cost unconfirmed/unknown and blocks resume; item DB failure returns 503."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    db = InMemorySupabase()
    job = make_job(1)
    app = create_app()

    fake_llm_resp = SimpleNamespace(text="NOT_JSON", usage_metadata=None)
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
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.get_hyde_baseline_embedding",
            AsyncMock(return_value=[1.0, 0.0]),
        ),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=fake_llm_resp)),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            payload = {"run_id": "run-no-meta", "batch_id": "b-1", "jobs": [job.model_dump(mode="json")]}
            resp = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload)
            assert resp.status_code == 503
            rec = db.receipts[("ingest", "run-no-meta", "b-1")]["response"]
            assert rec["has_unknown_side_effect"] is True
            assert rec["model_usage"]["usage_confirmed"] is False
            assert rec["model_usage"]["cost_usd"] is None

            cfg = make_harvester_config()
            j = HarvestJournal(tmp_path / "unconfirmed_usage.sqlite3")
            j.begin(cfg)
            j.page("AI", 1)
            j.save(job)
            j.sending(payload, action="ingest")
            with pytest.raises(RuntimeError, match="unknown side effects or charges"):
                await reconcile_unresolved_posts(j, "http://testserver", "test-only", http_client=client)
            j.db.close()

    failing_token_db = InMemorySupabase()
    orig_table = failing_token_db.table

    def _failing_table(name: str) -> Any:
        tbl = orig_table(name)
        if name == "token_usage":
            def _boom() -> Any:
                raise RuntimeError("token_usage write failed")
            tbl.execute = _boom  # type: ignore[method-assign]
        return tbl

    failing_token_db.table = _failing_table  # type: ignore[method-assign]
    valid_meta_resp = SimpleNamespace(
        text="NOT_JSON",
        usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=10),
    )
    with (
        patch("src.server.utils.get_supabase_client", return_value=failing_token_db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=failing_token_db),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=failing_token_db),
        patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
        patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
        patch(
            "src.server.services.agent_registry.get_agent_config",
            side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.get_hyde_baseline_embedding",
            AsyncMock(return_value=[1.0, 0.0]),
        ),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
        patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(side_effect=DecisionsUnavailableError("skip")),
        ),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=valid_meta_resp)),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            payload2 = {"run_id": "run-tok-fail", "batch_id": "b-1", "jobs": [job.model_dump(mode="json")]}
            resp2 = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload2)
            assert resp2.status_code == 503
            rec2 = failing_token_db.receipts[("ingest", "run-tok-fail", "b-1")]["response"]
            assert rec2["has_unknown_side_effect"] is True
            assert rec2["model_usage"]["usage_confirmed"] is False
            assert rec2["model_usage"]["cost_usd"] is None

    bad_items_db = InMemorySupabase()
    canonical_jobs = [job.model_dump(mode="json")]
    bad_items_db.receipts[("ingest", "run-items-err", "b-1")] = {
        "action": "ingest",
        "run_id": "run-items-err",
        "batch_id": "b-1",
        "payload_hash": compute_payload_hash(canonical_jobs),
        "status": "completed",
        "response": {"status": "success", "received": 1, "saved": 1},
    }
    orig_items_table = bad_items_db.table

    def _bad_items_table(name: str) -> Any:
        tbl = orig_items_table(name)
        if name == "lead_receipt_items":
            def _items_boom() -> Any:
                raise RuntimeError("lead_receipt_items unreadable")
            tbl.execute = _items_boom  # type: ignore[method-assign]
        return tbl

    bad_items_db.table = _bad_items_table  # type: ignore[method-assign]
    with patch("src.server.utils.get_supabase_client", return_value=bad_items_db):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            rs_err = await client.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: "test-only"},
                json={"action": "ingest", "run_id": "run-items-err", "batch_id": "b-1", "jobs": canonical_jobs},
            )
            assert rs_err.status_code == 503


@pytest.mark.asyncio
async def test_round4_audit_report_rejects_missing_pending_null_cost_and_paginates() -> None:
    """Gap 1: build_run_reconciliation_report never reports confirmed $0 on missing/pending/untracked/NULL-cost runs and paginates >1000 rows."""
    from fastapi import HTTPException

    from src.server.repositories.lead_receipt_repository import list_receipt_items

    empty_db = InMemorySupabase()
    rep_nf = await build_run_reconciliation_report(lambda: empty_db, "run-does-not-exist")
    assert rep_nf["run_status"] == "not_found"
    assert rep_nf["token_usage"]["usage_confirmed"] is False
    assert rep_nf["token_usage"]["cost_usd"] is None
    assert rep_nf["roi"]["roi_status"] == "insufficient_data"

    pend_db = InMemorySupabase()
    pend_db.receipts[("ingest", "run-p", "b-1")] = {
        "action": "ingest",
        "run_id": "run-p",
        "batch_id": "b-1",
        "payload_hash": "h",
        "status": "pending",
        "response": None,
    }
    rep_pend = await build_run_reconciliation_report(lambda: pend_db, "run-p")
    assert rep_pend["run_status"] == "pending"
    assert rep_pend["token_usage"]["usage_confirmed"] is False
    assert rep_pend["token_usage"]["cost_usd"] is None

    no_items_db = InMemorySupabase()
    no_items_db.receipts[("ingest", "run-ni", "b-1")] = {
        "action": "ingest",
        "run_id": "run-ni",
        "batch_id": "b-1",
        "payload_hash": "h",
        "status": "completed",
        "response": {"status": "success", "received": 1, "saved": 1},
    }
    rep_ni = await build_run_reconciliation_report(lambda: no_items_db, "run-ni")
    assert rep_ni["token_usage"]["usage_confirmed"] is False
    assert "missing_or_incomplete_items:b-1" in rep_ni["token_usage"]["unconfirmed_reasons"]

    missing_tok_db = InMemorySupabase()
    missing_tok_db.receipts[("ingest", "run-mt", "b-1")] = {
        "action": "ingest",
        "run_id": "run-mt",
        "batch_id": "b-1",
        "payload_hash": "h",
        "status": "completed",
        "response": {"status": "success", "received": 1, "saved": 1},
    }
    missing_tok_db.receipt_items[("ingest", "run-mt", "b-1", 0)] = {
        "action": "ingest",
        "run_id": "run-mt",
        "batch_id": "b-1",
        "item_index": 0,
        "source_job_url": "https://www.104.com.tw/job/j0",
        "item_status": "saved",
        "stage": "persist_leads",
        "has_unknown_side_effect": False,
        "model_calls": 1,
    }
    rep_mt = await build_run_reconciliation_report(lambda: missing_tok_db, "run-mt")
    assert rep_mt["token_usage"]["usage_confirmed"] is False
    assert "missing_token_usage_rows:b-1:0" in rep_mt["token_usage"]["unconfirmed_reasons"]

    null_cost_db = InMemorySupabase()
    null_cost_db.receipts = dict(missing_tok_db.receipts)
    null_cost_db.receipt_items = dict(missing_tok_db.receipt_items)
    null_cost_db.receipts[("ingest", "run-nc", "b-1")] = {
        **missing_tok_db.receipts[("ingest", "run-mt", "b-1")],
        "run_id": "run-nc",
    }
    null_cost_db.receipt_items[("ingest", "run-nc", "b-1", 0)] = {
        **missing_tok_db.receipt_items[("ingest", "run-mt", "b-1", 0)],
        "run_id": "run-nc",
    }
    null_cost_db.token_usage.append(
        {"request_id": "r1", "run_id": "run-nc", "batch_id": "b-1", "item_index": 0, "cost_usd": None}
    )
    rep_nc = await build_run_reconciliation_report(lambda: null_cost_db, "run-nc")
    assert rep_nc["token_usage"]["usage_confirmed"] is False
    assert rep_nc["token_usage"]["cost_usd"] is None
    assert "null_or_invalid_token_cost" in rep_nc["token_usage"]["unconfirmed_reasons"]

    malformed_q = MagicMock()
    malformed_q.select.return_value = malformed_q
    malformed_q.eq.return_value = malformed_q
    malformed_q.order.return_value = malformed_q
    malformed_q.range.return_value = malformed_q
    malformed_q.execute.return_value = SimpleNamespace(data=None)
    malformed_db = MagicMock()
    malformed_db.table.return_value = malformed_q
    with pytest.raises(HTTPException) as exc_503:
        await build_run_reconciliation_report(lambda: malformed_db, "run-bad")
    assert exc_503.value.status_code == 503

    big_db = InMemorySupabase()
    for idx in range(1250):
        big_db.receipt_items[("ingest", "run-big", "b-1", idx)] = {
            "action": "ingest",
            "run_id": "run-big",
            "batch_id": "b-1",
            "item_index": idx,
            "source_job_url": f"https://www.104.com.tw/job/{idx}",
            "item_status": "rejected",
            "has_unknown_side_effect": False,
        }
    fetched = list_receipt_items(big_db, "ingest", "run-big", "b-1")
    assert len(fetched) == 1250
