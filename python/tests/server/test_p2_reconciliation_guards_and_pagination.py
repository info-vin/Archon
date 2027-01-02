"""Round 4/4b P2 reconciliation tests: item persist outage, verify script isolation, pagination, and hash conflict."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.reconcile_lead_run import (  # noqa: E402
    generate_reconciliation_sql,
    select_target_ingest_batch,
)
from scripts.reconcile_lead_run import main as reconcile_main  # noqa: E402
from scripts.verify_lead_receipts import verify_all as verify_isolated_script  # noqa: E402

from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.repositories.lead_receipt_repository import (  # noqa: E402
    list_receipt_items,
    list_run_receipts,
    list_run_token_usage,
)
from src.server.schemas.settings import CrawlerJobConfig  # noqa: E402
from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from src.server.services.llm.decisions_client import DecisionsUnavailableError  # noqa: E402
from tests.server.p2_reconciliation_helpers import (  # noqa: E402
    InMemorySupabase,
    create_app,
    make_harvester_config,
    make_job,
)


@pytest.mark.asyncio
async def test_round4_persist_items_failure_blocks_fake_completion_and_reconcile_script_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gap 2 & Gap 3: lead_receipt_items persist outage returns 503 (never 200) and blocks 409 replay; reconcile script guards ambiguity & hardcoding."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    db = InMemorySupabase()
    orig_table = db.table

    def _fail_items_upsert(name: str) -> Any:
        tbl = orig_table(name)
        if name == "lead_receipt_items":
            orig_exec = tbl.execute

            def _guarded_exec() -> Any:
                if tbl._op in ("insert", "upsert"):
                    raise RuntimeError("lead_receipt_items write failed")
                return orig_exec()

            tbl.execute = _guarded_exec  # type: ignore[method-assign]
        return tbl

    db.table = _fail_items_upsert  # type: ignore[method-assign]
    app = create_app()
    job = make_job(1)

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
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response",
            AsyncMock(return_value='{"category":"A","confidence":0.9,"reason":"Strong fit"}'),
        ),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.infer_need", AsyncMock(return_value="Need AI")),
        patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            payload = {"run_id": "run-items-fail", "batch_id": "b-1", "jobs": [job.model_dump(mode="json")]}
            r1 = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload)
            assert r1.status_code == 503
            assert len(db.leads) == 1
            rec = db.receipts[("ingest", "run-items-fail", "b-1")]
            assert rec["status"] == "failed"
            assert rec["response"]["saved"] == 1
            assert rec["response"]["has_unknown_side_effect"] is True

            r2 = await client.post("/internal/leads/ingest", headers={INTERNAL_HEADER: "test-only"}, json=payload)
            assert r2.status_code == 409
            assert len(db.leads) == 1

    urls = [str(job.url)]
    p_hash = compute_payload_hash([job.model_dump(mode="json")])
    ro_sql = generate_reconciliation_sql(
        run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls, day="2026-12-26"
    )
    assert "UPDATE public.lead_receipts" not in ro_sql
    assert "LIMIT 100" not in ro_sql
    assert "run_id IS NULL" in ro_sql

    with pytest.raises(ValueError, match="confirm-manual-audit"):
        generate_reconciliation_sql(
            run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls,
            saved=0, rejected=0, failed=1, failed_urls=urls,
            failed_stage="s", failed_error_code="e", manual_audit_confirmed=False,
        )
    with pytest.raises(ValueError, match="failed-stage"):
        generate_reconciliation_sql(
            run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls,
            saved=0, rejected=0, failed=1, failed_urls=urls,
            manual_audit_confirmed=True, usage_confirmed=True,
        )
    with pytest.raises(ValueError, match="Multiple unresolved ingest batches"):
        select_target_ingest_batch(
            [
                {"action": "ingest", "run_id": "r1", "batch_id": "b1"},
                {"action": "ingest", "run_id": "r1", "batch_id": "b2"},
            ]
        )

    with pytest.raises(ValueError, match="confirm-usage"):
        generate_reconciliation_sql(
            run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls,
            saved=0, rejected=0, failed=1, failed_urls=urls,
            failed_stage="custom_stage", failed_error_code="custom_code",
            manual_audit_confirmed=True, usage_confirmed=False,
        )
    with pytest.raises(ValueError, match="item_audits"):
        generate_reconciliation_sql(
            run_id="r1", batch_id="b1", payload_hash=p_hash, urls=urls,
            saved=0, rejected=0, failed=1, failed_urls=urls,
            failed_stage="custom_stage", failed_error_code="custom_code",
            manual_audit_confirmed=True, usage_confirmed=True,
        )


@pytest.mark.asyncio
async def test_round4_verify_lead_receipts_script_end_to_end_offline() -> None:
    """Gap 4 & 4b: verify_lead_receipts.verify_all isolates agent_registry.get_agent_config (no archon_agents) and cleans up."""
    db = InMemorySupabase()
    orig_table = db.table

    def _forbid_non_target_tables(name: str) -> Any:
        if name == "archon_agents":
            raise AssertionError("Non-target table archon_agents must not be queried; agent_registry must be isolated")
        return orig_table(name)

    db.table = _forbid_non_target_tables  # type: ignore[method-assign]
    await verify_isolated_script(supabase_client=db)
    assert db.receipts == {}
    assert db.receipt_items == {}
    assert db.token_usage == []
    assert db.leads == []


def test_round4b_fetch_paginated_short_page_exact_count_and_stable_order() -> None:
    """Round 4b: _fetch_paginated handles server page cap < 1000 cleanly with stable ordering and exact count stop."""
    short_db = InMemorySupabase(server_page_limit=2)
    for idx in (4, 1, 3, 0, 2):
        short_db.receipt_items[("ingest", "run-short", "b-1", idx)] = {
            "action": "ingest",
            "run_id": "run-short",
            "batch_id": "b-1",
            "item_index": idx,
            "source_job_url": f"https://www.104.com.tw/job/{idx}",
            "item_status": "rejected",
            "has_unknown_side_effect": False,
        }
    short_db.receipts[("ingest", "run-short", "b-2")] = {
        "action": "ingest", "run_id": "run-short", "batch_id": "b-2",
        "payload_hash": "h2", "status": "completed", "response": {}, "created_at": "2026-12-26T00:00:00Z",
    }
    short_db.receipts[("ingest", "run-short", "b-1")] = {
        "action": "ingest", "run_id": "run-short", "batch_id": "b-1",
        "payload_hash": "h1", "status": "completed", "response": {}, "created_at": "2026-12-26T00:00:00Z",
    }
    for tok_id in ("id-c", "id-a", "id-b"):
        short_db.token_usage.append(
            {"id": tok_id, "request_id": tok_id, "run_id": "run-short", "created_at": "2026-12-26T00:00:00Z", "cost_usd": 0.01}
        )

    items = list_receipt_items(short_db, "ingest", "run-short", "b-1")
    assert [it["item_index"] for it in items] == [0, 1, 2, 3, 4]

    receipts = list_run_receipts(short_db, "run-short")
    assert [r["batch_id"] for r in receipts] == ["b-1", "b-2"]

    usages = list_run_token_usage(short_db, "run-short")
    assert [u["id"] for u in usages] == ["id-a", "id-b", "id-c"]

    ranges_seen: list[tuple[int, int]] = []
    exact_db = InMemorySupabase(server_page_limit=2, return_exact_count=True)
    exact_db.receipt_items = dict(short_db.receipt_items)
    orig_table = exact_db.table

    def _spy_table(name: str) -> Any:
        tbl = orig_table(name)
        orig_range = tbl.range

        def _spy_range(start: int, end: int) -> Any:
            ranges_seen.append((start, end))
            return orig_range(start, end)

        tbl.range = _spy_range  # type: ignore[method-assign]
        return tbl

    exact_db.table = _spy_table  # type: ignore[method-assign]
    exact_items = list_receipt_items(exact_db, "ingest", "run-short", "b-1")
    assert [it["item_index"] for it in exact_items] == [0, 1, 2, 3, 4]
    assert ranges_seen == [(0, 999), (2, 1001), (4, 1003)]


def test_round4b_reconcile_script_rejects_conflicting_payload_hash_in_journal_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 4b: --journal with an explicit mismatched --payload-hash must fail instead of overwriting."""
    cfg = make_harvester_config()
    job = make_job(0)
    j = HarvestJournal(tmp_path / "conflict_hash.sqlite3")
    j.begin(cfg)
    j.page("AI", 1)
    j.save(job)
    j.sending(
        {"run_id": "run-hc", "batch_id": "b-hc", "jobs": [job.model_dump(mode="json")]},
        action="ingest",
    )
    j.db.close()

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "reconcile_lead_run.py",
            "--journal",
            str(tmp_path / "conflict_hash.sqlite3"),
            "--payload-hash",
            "wrong-hash-must-reject",
        ],
    )
    with pytest.raises(ValueError, match="conflicts with selected journal batch payload_hash"):
        reconcile_main()
