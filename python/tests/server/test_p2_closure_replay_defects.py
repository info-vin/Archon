"""Group 4 & Defects 1-2 TDD regression tests: strict not_found replay and downstream crash protection."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvester_receipts import validate_live_post_success  # noqa: E402
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from tests.server.p2_review_closure_helpers import make_cfg, make_job  # noqa: E402


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "replay_body",
    [
        {"status": "failed", "received": 1, "saved": 0},
        {
            "status": "failed",
            "received": 1,
            "saved": 0,
            "rejected": 0,
            "skipped_existing": 0,
            "failed": 1,
            "has_unknown_side_effect": False,
            "failed_items": [
                {
                    "item_index": 0,
                    "url": "https://www.104.com.tw/job/r6-0",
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
        {"status": "success", "received": 1, "saved": 1, "failed": 1},
        {"status": "success", "received": 1, "saved": 1, "has_unknown_side_effect": True},
    ],
)
async def test_group4_not_found_replay_rejects_failed_or_contradictory_200(
    tmp_path: Path, replay_body: dict[str, Any]
) -> None:
    """ingest not_found replay shares first-send strict success contract and rejects HTTP 200 failed or contradictory payloads."""
    action = "ingest"
    j_path = tmp_path / "g4.sqlite3"
    j = HarvestJournal(j_path)
    cfg = make_cfg()
    j.begin(cfg)
    j.page("AI", 1)
    job = make_job(0)
    j.save(job)
    j.mark()
    payload = {"run_id": j.run_id, "batch_id": "b-nf", "jobs": [job.model_dump(mode="json")]}
    bpk = j.sending(payload, action=action)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": action,
                    "run_id": j.run_id,
                    "batch_id": "b-nf",
                    "status": "not_found",
                    "response": None,
                },
            )
        return httpx.Response(200, json=replay_body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(ValueError):
            await reconcile_unresolved_posts(
                j, cfg.api_url, cfg.internal_token, expected_run_id=j.run_id, http_client=client
            )
    row = j.db.execute("SELECT response, replay_blocked FROM batches WHERE id=?", (bpk,)).fetchone()
    assert row == (None, 1)
    j.db.close()


@pytest.mark.parametrize(
    "bad_ds_body",
    [
        {"status": "failed", "triggered": []},
        {"status": "triggered", "triggered": ["alice"], "error": "partial_fail"},
    ],
)
def test_group4_trigger_downstream_validator_rejects_contradictory_200(bad_ds_body: dict[str, Any]) -> None:
    """Shared _validate_live_post_success rejects failed or contradictory trigger-downstream HTTP 200 payloads."""
    with pytest.raises(ValueError):
        validate_live_post_success("trigger-downstream", bad_ds_body)


@pytest.mark.asyncio
async def test_defect1_trigger_downstream_crash_never_auto_replays_on_not_found(tmp_path: Path) -> None:
    """Defect #1: Even after a hard crash right after sending(), trigger-downstream is replay_blocked=1 and never auto-replays on not_found."""
    j_path = tmp_path / "d1.sqlite3"
    j = HarvestJournal(j_path)
    cfg = make_cfg()
    j.begin(cfg)
    bpk = j.sending({"run_id": j.run_id}, action="trigger-downstream")
    assert j.db.execute("SELECT replay_blocked FROM batches WHERE id=?", (bpk,)).fetchone() == (1,)

    ds_posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal ds_posts
        if request.url.path == "/internal/leads/receipt-status":
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": "trigger-downstream",
                    "run_id": j.run_id,
                    "batch_id": DOWNSTREAM_BATCH_ID,
                    "status": "not_found",
                    "response": None,
                },
            )
        ds_posts += 1
        raise AssertionError("Must NEVER send a second trigger-downstream POST on not_found")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(RuntimeError, match="automatic replay disabled"):
            await reconcile_unresolved_posts(
                j, cfg.api_url, cfg.internal_token, expected_run_id=j.run_id, http_client=client
            )
    assert ds_posts == 0
    j.db.close()


@pytest.mark.asyncio
async def test_defect2_finished_run_unresolved_downstream_reconciles_without_run_id_mismatch(tmp_path: Path) -> None:
    """Defect #2: A finished historical run with an unresolved trigger-downstream reconciles via receipt-status instead of failing with run_id mismatch."""
    j_path = tmp_path / "d2.sqlite3"
    j = HarvestJournal(j_path)
    cfg = make_cfg()
    j.begin(cfg)
    old_run_id = j.run_id
    ds_pk = j.sending({"run_id": old_run_id}, action="trigger-downstream")
    j.finish()

    queried_run_ids: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        queried_run_ids.append(body["run_id"])
        return httpx.Response(
            200,
            json={
                "protocol_version": RECEIPT_PROTOCOL_VERSION,
                "action": "trigger-downstream",
                "run_id": old_run_id,
                "batch_id": DOWNSTREAM_BATCH_ID,
                "status": "completed",
                "response": {"status": "triggered", "triggered": ["alice_sales_radar"]},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        await reconcile_unresolved_posts(
            j, cfg.api_url, cfg.internal_token, expected_run_id="run-new-next-day", http_client=client
        )
    assert queried_run_ids == [old_run_id]
    assert j.db.execute("SELECT response, terminal_status FROM batches WHERE id=?", (ds_pk,)).fetchone()[0] is not None
    j.db.close()
