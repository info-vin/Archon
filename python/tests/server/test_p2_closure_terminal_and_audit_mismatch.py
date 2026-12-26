"""Group 1b failed terminal closure, CLI exit code, and status-vs-audit item contradiction tests."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import main as harvester_main  # noqa: E402
from scripts.harvester_closure import close_isolated_batch  # noqa: E402
from scripts.harvester_config import EXIT_COMPLETED_WITH_FAILURES  # noqa: E402

from src.server.auth.internal_auth import RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from tests.server.p2_review_closure_helpers import (  # noqa: E402
    UsageMemDB,
    make_receipt_asgi_app,
    seed_batch_items_and_usage,
    seed_isolated_run,
)


@pytest.mark.asyncio
async def test_group1b_close_isolated_batch_failed_terminal_preserves_audit_no_downstream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ASGI integration for failed terminal closure: updates runs.failed_count, preserves isolation trail, skips downstream when saved==0."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok-r6")
    j_path = tmp_path / "g1_fail.sqlite3"
    journal, seeded = seed_isolated_run(j_path, completed_saved=0)
    db = UsageMemDB()
    db.receipts.append({
        "action": "ingest",
        "run_id": seeded["run_id"],
        "batch_id": seeded["iso_batch_id"],
        "payload_hash": compute_payload_hash(seeded["iso_jobs"]),
        "status": "failed",
        "response": {
            "status": "failed",
            "received": 10,
            "saved": 0,
            "rejected": 9,
            "skipped_existing": 0,
            "failed": 1,
            "has_unknown_side_effect": False,
            "failed_items": [
                {
                    "item_index": 0,
                    "url": seeded["iso_jobs"][0]["url"],
                    "stage": "layer2_llm_judge",
                    "error_code": "judge_err",
                    "has_unknown_side_effect": False,
                }
            ],
            "model_usage": {
                "total_calls": 11,
                "input_tokens": 1050,
                "output_tokens": 210,
                "total_tokens": 1260,
                "cost_usd": 0.012,
                "usage_confirmed": True,
            },
        },
    })
    seed_batch_items_and_usage(
        db, run_id=seeded["run_id"], batch_id=seeded["iso_batch_id"], jobs=seeded["iso_jobs"], saved_count=0, failed_index=0
    )

    app = make_receipt_asgi_app()
    mock_sched = MagicMock()
    mock_sched._scheduler = MagicMock(running=True)
    with (
        patch("src.server.utils.get_supabase_client", return_value=db),
        patch("src.server.services.scheduler_service.scheduler_service", mock_sched),
    ):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            res = await close_isolated_batch(
                journal,
                "http://testserver",
                "tok-r6",
                run_id=seeded["run_id"],
                batch_id=seeded["iso_batch_id"],
                audit_reason="verified judge failure",
                http_client=client,
            )
            assert res["status"] == "failed"
            assert res["downstream_triggered"] is False
            mock_sched.trigger_lead_downstream_events.assert_not_called()
            assert res["isolation_reason"] == "prior 503 pending"
            assert res["closed_audit_reason"] == "verified judge failure"
            assert journal.db.execute("SELECT failed_count, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 0)
    journal.db.close()


def test_group1b_cli_exit_code_for_failed_closure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI --close-isolated-batch returns EXIT_COMPLETED_WITH_FAILURES when server terminal status is failed."""
    j_path = tmp_path / "g1_fail_cli.sqlite3"
    journal, seeded = seed_isolated_run(j_path, completed_saved=0)
    journal.db.close()
    monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok-r6")
    with patch("scripts.grok_vm_lead_harvester.close_isolated_batch", AsyncMock(return_value={"status": "failed"})):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "grok_vm_lead_harvester.py",
                "--close-isolated-batch",
                "--journal", str(j_path),
                "--run-id", seeded["run_id"],
                "--batch-id", seeded["iso_batch_id"],
                "--audit-reason", "cli fail check",
            ],
        )
        assert harvester_main() == EXIT_COMPLETED_WITH_FAILURES


@pytest.mark.asyncio
@pytest.mark.parametrize("contradiction", [{"stage": "hard_filter"}, {"model_calls": 2}])
async def test_close_isolated_batch_rejects_contradictory_items_between_status_and_audit(
    tmp_path: Path, contradiction: dict[str, Any]
) -> None:
    """Defect #4: close_isolated_batch must fail closed if receipt-status.items and run-audit.items disagree on stage or model_calls."""
    j_path = tmp_path / "contradict_items.sqlite3"
    journal, seeded = seed_isolated_run(j_path, completed_saved=0)
    resp_body = {"status": "success", "received": 10, "saved": 0}
    status_items = [
        {
            "item_index": i,
            "source_job_url": job["url"],
            "item_status": "rejected",
            "stage": "layer2_llm_judge",
            "decision": "X",
            "has_unknown_side_effect": False,
            "model_calls": 1,
        }
        for i, job in enumerate(seeded["iso_jobs"])
    ]
    audit_items = [
        {**it, "batch_id": seeded["iso_batch_id"], **contradiction}
        if i == 0
        else {**it, "batch_id": seeded["iso_batch_id"]}
        for i, it in enumerate(status_items)
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": "ingest",
                    "run_id": seeded["run_id"],
                    "batch_id": seeded["iso_batch_id"],
                    "status": "completed",
                    "response": resp_body,
                    "items": status_items,
                },
            )
        if request.url.path == f"/internal/leads/run-audit/{seeded['run_id']}":
            return httpx.Response(
                200,
                json={
                    "run_id": seeded["run_id"],
                    "run_status": "completed",
                    "receipts": [
                        {
                            "action": "ingest",
                            "run_id": seeded["run_id"],
                            "batch_id": seeded["iso_batch_id"],
                            "status": "completed",
                            "response": resp_body,
                            "usage_confirmed": True,
                            "unconfirmed_reasons": [],
                            "cost_usd": 0.01,
                        }
                    ],
                    "items": audit_items,
                    "token_usage": {"usage_confirmed": True, "cost_usd": 0.01},
                },
            )
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(RuntimeError, match="contradict receipt-status items"):
            await close_isolated_batch(
                journal,
                "http://testserver",
                "tok-r6",
                run_id=seeded["run_id"],
                batch_id=seeded["iso_batch_id"],
                audit_reason="mismatch check",
                http_client=client,
            )
    assert journal.db.execute("SELECT terminal_status, response FROM batches WHERE id=?", (seeded["iso_pk"],)).fetchone() == (
        "isolated_pending",
        None,
    )
    journal.db.close()
