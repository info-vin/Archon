"""P2 reconciliation tests: unknown/old pending blocking, judge errors, ROI, and CLI exit/SQL contracts."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import main as harvester_main  # noqa: E402
from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvest_journal_inspect import inspect_journal  # noqa: E402
from scripts.harvester_config import EXIT_COMPLETED_WITH_FAILURES  # noqa: E402
from scripts.harvester_receipts import validate_receipt_response  # noqa: E402
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402
from scripts.reconcile_lead_run import (  # noqa: E402
    extract_unresolved_batch_details,
    generate_reconciliation_sql,
)

from src.server.auth.internal_auth import INTERNAL_HEADER  # noqa: E402
from src.server.schemas.settings import CrawlerJobConfig  # noqa: E402
from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG  # noqa: E402
from src.server.services.crawling.clients.job104_client import JobData  # noqa: E402
from src.server.services.crawling.lead_evaluator import parse_judge_response  # noqa: E402
from src.server.services.lead_receipt_audit import compute_verifiable_roi  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from src.server.services.llm.decisions_client import DecisionsUnavailableError  # noqa: E402
from tests.server.p2_reconciliation_helpers import (  # noqa: E402
    InMemorySupabase,
    create_app,
    make_harvester_config,
    make_job,
)


@pytest.mark.asyncio
async def test_unknown_states_and_old_pending_remain_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Old pending receipts and unknown side-effect failures (LeadPersistError / transport) stay blocked for manual reconciliation."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    db = InMemorySupabase()
    job = make_job(1).model_dump(mode="json")
    canonical_jobs = [JobData.model_validate(job).model_dump(mode="json")]

    db.receipts[("ingest", "run-old-pend", "b-old")] = {
        "action": "ingest",
        "run_id": "run-old-pend",
        "batch_id": "b-old",
        "payload_hash": compute_payload_hash(canonical_jobs),
        "status": "pending",
        "response": None,
    }
    cfg = make_harvester_config()
    j1 = HarvestJournal(tmp_path / "old_pending.sqlite3")
    j1.begin(cfg)
    j1.page("AI", 1)
    j1.save(JobData.model_validate(job))
    j1.sending({"run_id": "run-old-pend", "batch_id": "b-old", "jobs": canonical_jobs}, action="ingest")

    app = create_app()
    with patch("src.server.utils.get_supabase_client", return_value=db):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            r_ingest = await client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "test-only"},
                json={"run_id": "run-old-pend", "batch_id": "b-old", "jobs": [job]},
            )
            assert r_ingest.status_code == 409
            with pytest.raises(RuntimeError, match="POST still pending on server"):
                await reconcile_unresolved_posts(j1, "http://testserver", "test-only", http_client=client)
            assert j1.db.execute("SELECT replay_blocked FROM batches").fetchone()[0] == 1

            j1.db.close()
            unresolved = extract_unresolved_batch_details(tmp_path / "old_pending.sqlite3")
            assert len(unresolved) == 1
            assert unresolved[0]["run_id"] == "run-old-pend"
            sql_text = generate_reconciliation_sql(
                run_id="run-old-pend",
                batch_id="b-old",
                payload_hash=unresolved[0]["payload_hash"],
                urls=unresolved[0]["urls"],
                saved=0,
                rejected=0,
                failed=1,
                failed_urls=unresolved[0]["urls"],
                failed_stage="verified_stage",
                failed_error_code="verified_error_code",
                manual_audit_confirmed=True,
                usage_confirmed=True,
                item_audits=[
                    {
                        "item_index": 0,
                        "source_job_url": unresolved[0]["urls"][0],
                        "payload_hash": compute_payload_hash(canonical_jobs[0]),
                        "item_status": "failed",
                        "decision": "technical_failure",
                        "stage": "verified_stage",
                        "error_code": "verified_error_code",
                        "has_unknown_side_effect": False,
                        "model_calls": 1,
                    }
                ],
                model_usage={
                    "total_calls": 1,
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "total_tokens": 120,
                    "cost_usd": 0.0001,
                    "usage_confirmed": True,
                },
            )
            assert "UPDATE public.lead_receipts" in sql_text
            assert f"AND payload_hash = '{unresolved[0]['payload_hash']}'" in sql_text
            assert "AND status = 'pending' AND response IS NULL" in sql_text
            assert "INSERT INTO public.lead_receipt_items" in sql_text

    db.fail_lead_insert = True
    j2 = HarvestJournal(tmp_path / "unknown_se.sqlite3")
    j2.begin(cfg)
    j2.page("AI", 1)
    j2.save(JobData.model_validate(job))
    j2.sending({"run_id": "run-unk", "batch_id": "b-unk", "jobs": canonical_jobs}, action="ingest")

    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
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
        patch(
            "src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response",
            AsyncMock(return_value='{"category":"A","confidence":0.9,"reason":"fit"}'),
        ),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            r_err = await client.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: "test-only"},
                json={"run_id": "run-unk", "batch_id": "b-unk", "jobs": [job]},
            )
            assert r_err.status_code == 503
            assert db.receipts[("ingest", "run-unk", "b-unk")]["response"]["has_unknown_side_effect"] is True
            with pytest.raises(RuntimeError, match="unknown side effects"):
                await reconcile_unresolved_posts(j2, "http://testserver", "test-only", http_client=client)
    j2.db.close()

    inspected = inspect_journal(tmp_path / "old_pending.sqlite3")
    assert len(inspected["unresolved_posts"]) == 1
    assert json.loads(json.dumps(inspected))["unresolved_posts"][0]["replay_blocked"] == 1


def test_judge_error_classification_and_verifiable_roi() -> None:
    """Verify safe Judge error codes and ROI formula edge cases (zero denominator & missing data)."""
    assert parse_judge_response("").error_code == "judge_empty_response"
    assert parse_judge_response("[]").error_code == "judge_non_object_json"
    assert parse_judge_response("{bad").error_code == "judge_invalid_json"
    assert parse_judge_response('{"confidence":0.8}').error_code == "judge_missing_category"
    assert parse_judge_response('{"category":"Q","confidence":0.8}').error_code == "judge_unknown_category"
    assert parse_judge_response('{"category":"A","confidence":2.0}').error_code == "judge_invalid_confidence"

    missing_roi = compute_verifiable_roi(token_cost_usd=0.05)
    assert missing_roi["roi_status"] == "insufficient_data"
    assert missing_roi["roi"] is None

    zero_roi = compute_verifiable_roi(
        token_cost_usd=0.0,
        dev_deploy_hours=0.0,
        maintenance_hours=0.0,
        hourly_rate_usd=50.0,
        infra_incremental_cost_usd=0.0,
        saved_manual_hours=2.0,
        manual_hourly_rate_usd=30.0,
    )
    assert zero_roi["roi_status"] == "insufficient_data"
    assert zero_roi["roi"] is None

    ok_roi = compute_verifiable_roi(
        token_cost_usd=1.0,
        dev_deploy_hours=1.0,
        maintenance_hours=1.0,
        hourly_rate_usd=49.5,
        infra_incremental_cost_usd=0.0,
        saved_manual_hours=5.0,
        manual_hourly_rate_usd=40.0,
        avoided_duplicate_cost_usd=10.0,
    )
    assert ok_roi["roi_status"] == "computed"
    assert ok_roi["total_investment_usd"] == 100.0
    assert ok_roi["total_benefit_usd"] == 210.0
    assert ok_roi["roi"] == 1.1

    unconfirmed_roi = compute_verifiable_roi(
        token_cost_usd=0.0,
        dev_deploy_hours=1.0,
        maintenance_hours=1.0,
        hourly_rate_usd=50.0,
        infra_incremental_cost_usd=0.0,
        saved_manual_hours=5.0,
        manual_hourly_rate_usd=40.0,
        usage_confirmed=False,
    )
    assert unconfirmed_roi["roi_status"] == "insufficient_data"
    assert unconfirmed_roi["roi"] is None
    assert unconfirmed_roi["token_cost_usd"] is None


def test_cli_exit_code_for_completed_with_failures_and_reconcile_sql_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI main() returns EXIT_COMPLETED_WITH_FAILURES (4) on partial failures while preserving cross-day progress; reconcile SQL matches validator."""
    monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setenv("GROK_HARVESTER_KEYWORDS", "AI")
    monkeypatch.setenv("HARVESTER_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["grok_vm_lead_harvester.py"])

    with patch(
        "scripts.grok_vm_lead_harvester.run_harvester",
        AsyncMock(
            return_value={
                "status": "completed_with_failures",
                "harvested": 30,
                "received": 30,
                "saved": 20,
                "failed": 1,
                "failed_items": [{"item_index": 9}],
                "downstream_triggered": True,
            }
        ),
    ):
        assert harvester_main() == EXIT_COMPLETED_WITH_FAILURES
        assert EXIT_COMPLETED_WITH_FAILURES == 4

    jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
    urls = [str(j["url"]) for j in jobs]
    p_hash = compute_payload_hash(jobs)
    sql = generate_reconciliation_sql(
        run_id="run-1226",
        batch_id="batch-3",
        payload_hash=p_hash,
        urls=urls,
        day="2026-12-26",
        saved=0,
        rejected=9,
        skipped_existing=0,
        failed=1,
        failed_urls=[urls[9]],
        failed_stage="verified_stage",
        failed_error_code="verified_code",
        manual_audit_confirmed=True,
        usage_confirmed=True,
        item_audits=[
            {
                "item_index": i,
                "source_job_url": urls[i],
                "payload_hash": compute_payload_hash(jobs[i]),
                "item_status": "failed" if i == 9 else "rejected",
                "decision": "technical_failure" if i == 9 else "rejected",
                "stage": "verified_stage",
                "error_code": "verified_code" if i == 9 else None,
                "has_unknown_side_effect": False,
                "model_calls": 1,
            }
            for i in range(10)
        ],
        model_usage={
            "total_calls": 10,
            "input_tokens": 1000,
            "output_tokens": 200,
            "total_tokens": 1200,
            "cost_usd": 0.001,
            "usage_confirmed": True,
        },
    )
    assert "LIMIT 100" not in sql
    assert f"AND payload_hash = '{p_hash}'" in sql
    marker = "response = '"
    raw_json = sql.split(marker, 1)[1].split("'::jsonb", 1)[0]
    parsed = json.loads(raw_json)
    assert parsed["failed_items"][0]["item_index"] == 9
    assert parsed["skipped_existing"] == 0
    validate_receipt_response(
        "ingest",
        parsed,
        expected_received=10,
        expected_status="failed",
        expected_jobs=jobs,
    )

    with pytest.raises(ValueError, match="Four-category sum"):
        generate_reconciliation_sql(
            run_id="run-1226",
            batch_id="batch-3",
            payload_hash=p_hash,
            urls=urls,
            saved=10,
            rejected=0,
            failed=1,
            failed_urls=[urls[9]],
            failed_stage="verified_stage",
            failed_error_code="verified_code",
            manual_audit_confirmed=True,
            usage_confirmed=True,
        )
