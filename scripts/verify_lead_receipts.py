"""Standalone isolated Supabase ASGI verification for Phase 7.3.2 P2 lead receipts & audit.

Scope & service doubles (isolated DB targets 5 tables only: lead_receipts, lead_receipt_items,
token_usage, leads, archon_logs; non-target tables such as archon_agents are stubbed):
- agent_registry.get_agent_config -> in-memory FALLBACK_AGENT_CONFIG double (no archon_agents needed)
- JobBoardService._fetch_excluded_companies / _get_crawler_config -> in-memory empty/default config
- decisions_client.classify_choice / LeadEvaluator.generate_llm_response / embedding_service ->
  deterministic offline stubs with SSOT model path (`get_model_path("DEFAULT_TEXT")`)
- StatsService.add_agent_action_log / scheduler_service -> in-memory mocks

Run with:
    PYTHONPATH=python python/.venv/bin/python -m scripts.verify_lead_receipts
Requires:
    P21_TEST_URL=http://127.0.0.1:54321
    P21_TEST_KEY=<local service_role key>
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from supabase import create_client

from scripts.verify_lead_receipts_audit import (
    cleanup_run,
    create_app,
    sample_job,
    verify_real_service_and_audit,
)
from src.server.auth.internal_auth import INTERNAL_HEADER
from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.job_board_service import LeadPersistError
from src.server.services.lead_receipts import DOWNSTREAM_BATCH_ID, compute_payload_hash


async def verify_all(supabase_client: Any = None) -> None:
    if supabase_client is None:
        url = os.getenv("P21_TEST_URL")
        key = os.getenv("P21_TEST_KEY")
        if url != "http://127.0.0.1:54321" or not key:
            print(
                "ERROR: P21_TEST_URL must be http://127.0.0.1:54321 and P21_TEST_KEY must be set.",
                file=sys.stderr,
            )
            sys.exit(1)
        sb_client = create_client(url, key)
    else:
        sb_client = supabase_client

    token = "isolated-test-token"
    os.environ["ARCHON_INTERNAL_TOKEN"] = token
    run_id = f"p21-{uuid.uuid4().hex}"
    real_run_id = f"p21-real-{uuid.uuid4().hex}"
    real_urls = [
        f"https://www.104.com.tw/job/{real_run_id}-0",
        f"https://www.104.com.tw/job/{real_run_id}-1",
        f"https://www.104.com.tw/job/{real_run_id}-2",
    ]
    payload_b1 = {"run_id": run_id, "batch_id": "batch-1", "jobs": [sample_job()]}
    payload_b1_diff = {"run_id": run_id, "batch_id": "batch-1", "jobs": [sample_job("https://www.104.com.tw/job/99999")]}
    payload_b2 = {"run_id": run_id, "batch_id": "batch-2", "jobs": [sample_job("https://www.104.com.tw/job/77777")]}

    started = asyncio.Event()
    release = asyncio.Event()

    async def _slow_identify(
        _jobs: list[JobData], *, run_id: str | None = None, batch_id: str | None = None
    ) -> int:
        started.set()
        await release.wait()
        return 1

    mock_service = MagicMock()
    mock_service.identify_leads_and_save = AsyncMock(side_effect=_slow_identify)

    try:
        with (
            patch("src.server.utils.get_supabase_client", return_value=sb_client),
            patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        ):
            # 1. True concurrency: block first request, send second, assert 409
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac:
                t1 = asyncio.create_task(
                    ac.post("/internal/leads/ingest", headers={INTERNAL_HEADER: token}, json=payload_b1)
                )
                done, _ = await asyncio.wait(
                    {asyncio.create_task(started.wait()), t1},
                    timeout=15,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if t1 in done:
                    r_early = await t1
                    raise RuntimeError(f"First request returned before started.wait(): {r_early.status_code} {r_early.text}")
                if not started.is_set():
                    raise TimeoutError("Timed out waiting for first request to reach JobBoardService")

                r_concurrent = await asyncio.wait_for(
                    ac.post("/internal/leads/ingest", headers={INTERNAL_HEADER: token}, json=payload_b1),
                    timeout=15,
                )
                release.set()
                r1 = await asyncio.wait_for(t1, timeout=15)

            assert r_concurrent.status_code == 409, f"Expected 409, got {r_concurrent.status_code}"
            assert r1.status_code == 200, f"Expected 200, got {r1.status_code}"

            # 2. Replay with a fresh app instance
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac2:
                r_replay = await asyncio.wait_for(
                    ac2.post("/internal/leads/ingest", headers={INTERNAL_HEADER: token}, json=payload_b1),
                    timeout=15,
                )
                r_diff = await asyncio.wait_for(
                    ac2.post("/internal/leads/ingest", headers={INTERNAL_HEADER: token}, json=payload_b1_diff),
                    timeout=15,
                )

            assert r_replay.status_code == 200 and r_replay.json() == r1.json()
            assert r_diff.status_code == 409

            # 3. Read-only receipt-status verification (ingest, trigger-downstream, conflict, not_found)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac3:
                rs_comp = await ac3.post(
                    "/internal/leads/receipt-status",
                    headers={INTERNAL_HEADER: token},
                    json={"action": "ingest", **payload_b1},
                )
                rs_diff = await ac3.post(
                    "/internal/leads/receipt-status",
                    headers={INTERNAL_HEADER: token},
                    json={"action": "ingest", **payload_b1_diff},
                )
                rs_nf = await ac3.post(
                    "/internal/leads/receipt-status",
                    headers={INTERNAL_HEADER: token},
                    json={"action": "ingest", **payload_b2},
                )
                rs_ds_nf = await ac3.post(
                    "/internal/leads/receipt-status",
                    headers={INTERNAL_HEADER: token},
                    json={"action": "trigger-downstream", "run_id": run_id},
                )
            assert rs_comp.status_code == 200 and rs_comp.json()["status"] == "completed"
            assert rs_diff.status_code == 409
            assert rs_nf.status_code == 200 and rs_nf.json()["status"] == "not_found"
            assert rs_ds_nf.status_code == 200 and rs_ds_nf.json()["status"] == "not_found"

            # 4. Verify pending receipt-status
            canonical_b2 = [JobData.model_validate(j).model_dump(mode="json") for j in payload_b2["jobs"]]
            sb_client.table("lead_receipts").insert(
                {
                    "action": "ingest",
                    "run_id": run_id,
                    "batch_id": "batch-pending",
                    "payload_hash": compute_payload_hash(canonical_b2),
                    "status": "pending",
                    "response": None,
                }
            ).execute()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac4:
                rs_pend = await ac4.post(
                    "/internal/leads/receipt-status",
                    headers={INTERNAL_HEADER: token},
                    json={"action": "ingest", "run_id": run_id, "batch_id": "batch-pending", "jobs": payload_b2["jobs"]},
                )
            assert rs_pend.status_code == 200 and rs_pend.json()["status"] == "pending"
            sb_client.table("lead_receipts").delete().eq("run_id", run_id).eq("batch_id", "batch-pending").execute()
            assert mock_service.identify_leads_and_save.await_count == 1

            # 5. batch-2 raises LeadPersistError -> 503, closed as failed, replay -> 409 without re-calling service
            mock_service.identify_leads_and_save = AsyncMock(side_effect=LeadPersistError("simulated batch-2 persist failure"))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac5:
                r_b2_err = await asyncio.wait_for(
                    ac5.post("/internal/leads/ingest", headers={INTERNAL_HEADER: token}, json=payload_b2),
                    timeout=15,
                )
                assert r_b2_err.status_code == 503, f"Expected 503, got {r_b2_err.status_code}"
                r_b2_replay = await asyncio.wait_for(
                    ac5.post("/internal/leads/ingest", headers={INTERNAL_HEADER: token}, json=payload_b2),
                    timeout=15,
                )

            assert r_b2_replay.status_code == 409
            assert mock_service.identify_leads_and_save.await_count == 1

            # 6. Trigger downstream twice with same run_id -> called once
            mock_scheduler = MagicMock()
            mock_scheduler._scheduler = MagicMock(running=True)
            mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])
            with patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac6:
                    rd1 = await asyncio.wait_for(
                        ac6.post("/internal/leads/trigger-downstream", headers={INTERNAL_HEADER: token}, json={"run_id": run_id}),
                        timeout=15,
                    )
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac7:
                    rd2 = await asyncio.wait_for(
                        ac7.post("/internal/leads/trigger-downstream", headers={INTERNAL_HEADER: token}, json={"run_id": run_id}),
                        timeout=15,
                    )

            assert rd1.status_code == 200 and rd2.status_code == 200
            assert rd2.json() == rd1.json()
            assert mock_scheduler.trigger_lead_downstream_events.call_count == 1

        rows = sb_client.table("lead_receipts").select("action,batch_id,status").eq("run_id", run_id).execute().data
        by_key = {(r["action"], r["batch_id"]): r["status"] for r in rows}
        assert by_key == {
            ("ingest", "batch-1"): "completed",
            ("ingest", "batch-2"): "failed",
            ("trigger-downstream", DOWNSTREAM_BATCH_ID): "completed",
        }, f"Unexpected DB rows: {rows}"

        # 7. Real JobBoardService + lead_receipt_items + token_usage + run-audit end-to-end check
        await verify_real_service_and_audit(sb_client, token, real_run_id, real_urls)
        print(f"PASS: isolated Supabase verification succeeded for run_id={run_id} & {real_run_id}")
    finally:
        release.set()
        cleanup_run(sb_client, [run_id, real_run_id], real_urls)
        for rid in (run_id, real_run_id):
            assert sb_client.table("lead_receipts").select("run_id").eq("run_id", rid).execute().data == []
            assert sb_client.table("lead_receipt_items").select("run_id").eq("run_id", rid).execute().data == []
            assert sb_client.table("token_usage").select("run_id").eq("run_id", rid).execute().data == []
        assert sb_client.table("leads").select("source_job_url").in_("source_job_url", real_urls).execute().data == []


if __name__ == "__main__":
    asyncio.run(verify_all())
