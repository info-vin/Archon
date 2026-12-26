"""P2 reconciliation tests: strict receipt validation and outer items / manual audit contracts."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_receipts import validate_receipt_response  # noqa: E402
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402
from scripts.reconcile_lead_run import generate_reconciliation_sql  # noqa: E402

from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from tests.server.p2_reconciliation_helpers import make_harvester_config, make_job  # noqa: E402


@pytest.mark.asyncio
async def test_strict_receipt_validation_rejects_codex_counterexamples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject inconsistent sums, mismatched failed_items URL/index, item unknown flag, and completed-with-failed."""
    expected_jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
    bad_payloads: list[tuple[dict[str, Any], str | None]] = [
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 10,
                "rejected": 0,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [],
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 2,
                "rejected": 6,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 8,
                "skipped_existing": 0,
                "failed": 2,
                "has_unknown_side_effect": False,
                "failed_items": [
                    {"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False},
                    {"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False},
                ],
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": "https://www.104.com.tw/job/wrong", "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": True},
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": True}],
                "model_usage": {"usage_confirmed": True},
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": False},
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": None},
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": "true"},
            },
            "failed",
        ),
        (
            {
                "status": "failed",
                "received": 10,
                "saved": 0,
                "rejected": 9,
                "skipped_existing": 0,
                "failed": 1,
                "has_unknown_side_effect": False,
                "failed_items": [{"item_index": 9, "url": expected_jobs[9]["url"], "has_unknown_side_effect": False}],
                "model_usage": {"usage_confirmed": True},
            },
            "success",
        ),
    ]
    for payload, expected_status in bad_payloads:
        with pytest.raises(ValueError):
            validate_receipt_response(
                "ingest",
                payload,
                expected_received=10,
                expected_status=expected_status,
                expected_jobs=expected_jobs,
            )

    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    cfg = make_harvester_config()
    journal = HarvestJournal(tmp_path / "outer_completed_inner_failed.sqlite3")
    journal.begin(cfg)
    journal.page("AI", 1)
    for i in range(10):
        journal.save(make_job(i))
    journal.sending({"run_id": "run-bad-outer", "batch_id": "b-1", "jobs": expected_jobs}, action="ingest")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "protocol_version": "lead-receipts-v1",
                    "status": "completed",
                    "action": "ingest",
                    "run_id": "run-bad-outer",
                    "batch_id": "b-1",
                    "response": bad_payloads[6][0],
                },
            )
        ),
        base_url="http://testserver",
    ) as client:
        with pytest.raises(ValueError, match="Unexpected ingest receipt status"):
            await reconcile_unresolved_posts(journal, "http://testserver", "test-only", http_client=client)
    assert len(journal.unresolved_batches()) == 1
    journal.db.close()


@pytest.mark.asyncio
async def test_outer_items_validation_and_manual_audit_without_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify outer items strict checks (pending, non-bool unknown, count/index mismatch) vs manual_audit without items."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    cfg = make_harvester_config()
    jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
    urls = [str(j["url"]) for j in jobs]
    base_failed_resp = {
        "status": "failed",
        "received": 10,
        "saved": 0,
        "rejected": 9,
        "skipped_existing": 0,
        "failed": 1,
        "has_unknown_side_effect": False,
        "failed_items": [{"item_index": 9, "url": urls[9], "has_unknown_side_effect": False}],
        "model_usage": {"usage_confirmed": True},
    }

    def _make_items(*, override_idx: int | None = None, override_fields: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        rows = [
            {
                "item_index": i,
                "source_job_url": urls[i],
                "item_status": "failed" if i == 9 else "rejected",
                "has_unknown_side_effect": False,
            }
            for i in range(10)
        ]
        if override_idx is not None and override_fields:
            rows[override_idx].update(override_fields)
        return rows

    bad_cases: list[dict[str, Any]] = [
        {"status": "failed", "response": base_failed_resp, "items": None},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"item_status": "pending"})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"has_unknown_side_effect": None})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"has_unknown_side_effect": "false"})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=0, override_fields={"item_status": "saved"})},
        {"status": "failed", "response": base_failed_resp, "items": _make_items(override_idx=8, override_fields={"item_status": "failed"})},
        {
            "status": "completed",
            "response": {"status": "success", "received": 10, "saved": 10},
            "items": _make_items(override_idx=9, override_fields={"item_status": "failed"}),
        },
    ]

    for idx, case in enumerate(bad_cases):
        j = HarvestJournal(tmp_path / f"bad_items_{idx}.sqlite3")
        j.begin(cfg)
        j.page("AI", 1)
        for i in range(10):
            j.save(make_job(i))
        j.sending({"run_id": f"run-bi-{idx}", "batch_id": "b-1", "jobs": jobs}, action="ingest")
        resp_body = {
            "protocol_version": "lead-receipts-v1",
            "action": "ingest",
            "run_id": f"run-bi-{idx}",
            "batch_id": "b-1",
            **case,
        }
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req, b=resp_body: httpx.Response(200, json=b)),
            base_url="http://testserver",
        ) as client:
            with pytest.raises((RuntimeError, ValueError)):
                await reconcile_unresolved_posts(j, "http://testserver", "test-only", http_client=client)
        assert j.db.execute("SELECT replay_blocked, response IS NULL FROM batches").fetchone() == (1, 1)
        j.db.close()

    sql = generate_reconciliation_sql(
        run_id="run-1226-manual",
        batch_id="batch-3",
        payload_hash=compute_payload_hash(jobs),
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
    )
    manual_json = json.loads(sql.split("response = '", 1)[1].split("'::jsonb", 1)[0])
    jm = HarvestJournal(tmp_path / "manual_approved.sqlite3")
    jm.begin(cfg)
    jm.page("AI", 1)
    for i in range(10):
        jm.save(make_job(i))
    jm.sending({"run_id": "run-1226-manual", "batch_id": "batch-3", "jobs": jobs}, action="ingest")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "protocol_version": "lead-receipts-v1",
                    "status": "failed",
                    "action": "ingest",
                    "run_id": "run-1226-manual",
                    "batch_id": "batch-3",
                    "response": manual_json,
                    "items": None,
                },
            )
        ),
        base_url="http://testserver",
    ) as client:
        await reconcile_unresolved_posts(jm, "http://testserver", "test-only", http_client=client)
    assert jm.failure_summary()["failed"] == 1
    assert jm.totals() == {"received": 10, "saved": 0}
    jm.db.close()
