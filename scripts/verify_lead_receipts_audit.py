"""Real JobBoardService, token_usage, run-audit, and isolated-closure verification helpers."""

from __future__ import annotations

import json
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi import FastAPI

from scripts.harvest_journal import HarvestJournal
from scripts.harvester_closure import close_isolated_batch
from src.server.api_routes.internal_api import router as internal_router
from src.server.auth.internal_auth import INTERNAL_HEADER
from src.server.config.model_ssot import get_model_path
from src.server.schemas.settings import CrawlerJobConfig
from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG
from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.llm.decisions_client import DecisionsUnavailableError
from src.server.services.token_usage_service import (
    ReceiptUsageTracker,
    TokenUsageService,
    receipt_usage_scope,
)


def create_app() -> FastAPI:
    app = FastAPI()
    app.include_router(internal_router)
    return app


def sample_job(url: str = "https://www.104.com.tw/job/8abcd", *, title: str = "AI Automation Engineer") -> dict[str, Any]:
    return {
        "title": title,
        "company": "Acme Corp",
        "location": "台北市大安區",
        "salary": "月薪 80,000元",
        "url": url,
        "description": "Build LLM agents and workflow automation.",
        "source": "104",
        "keyword": "AI",
    }


def cleanup_run(sb_client: Any, run_ids: list[str], urls: list[str]) -> None:
    for rid in run_ids:
        sb_client.table("lead_receipt_items").delete().eq("run_id", rid).execute()
        sb_client.table("lead_receipts").delete().eq("run_id", rid).execute()
        sb_client.table("token_usage").delete().eq("run_id", rid).execute()
    if urls:
        sb_client.table("leads").delete().in_("source_job_url", urls).execute()
        for url in urls:
            sb_client.table("archon_logs").delete().eq("source", "job_board_service_triage").contains("details", {"url": url}).execute()


async def verify_real_service_and_audit(sb_client: Any, token: str, real_run_id: str, test_urls: list[str]) -> None:
    """Exercise real JobBoardService, lead_receipt_items, token_usage correlation, and run-audit."""
    job_ok = sample_job(test_urls[0], title="AI Lead::ok0")
    job_rej = sample_job(test_urls[1], title="AI Lead::rej1")
    job_fail = sample_job(test_urls[2], title="AI Lead::fail2")

    hyde_seq = 0

    async def _fake_llm(_self: Any, prompt_name: str, **kwargs: Any) -> str:
        nonlocal hyde_seq
        if prompt_name == "ALICE_HYDE_BASELINE":
            hyde_seq += 1
            await TokenUsageService.log_usage(
                request_id=f"iso-{real_run_id}-hyde-{hyde_seq}",
                model=get_model_path("DEFAULT_TEXT"),
                provider="gemini",
                input_tokens=50,
                output_tokens=10,
                context_type=f"lead_evaluator_{prompt_name}",
            )
            return "HyDE baseline"
        if prompt_name == "ALICE_INFER_NEED":
            return "Workflow automation"
        title = str(kwargs["format_kwargs"]["title"])
        tag = title.split("::")[-1]
        await TokenUsageService.log_usage(
            request_id=f"iso-{real_run_id}-{tag}",
            model=get_model_path("DEFAULT_TEXT"),
            provider="gemini",
            input_tokens=100,
            output_tokens=20,
            context_type=f"lead_evaluator_{prompt_name}",
        )
        if tag == "ok0":
            return '{"category": "A", "confidence": 0.92, "reason": "Strong fit", "role_level": "architect_lead", "tech_depth": "system_architecture"}'
        if tag == "rej1":
            return '{"category": "X", "confidence": 0.90, "reason": "Not a fit"}'
        return "NOT_VALID_JSON"

    with ExitStack() as stack:
        stack.enter_context(patch("src.server.utils.get_supabase_client", return_value=sb_client))
        stack.enter_context(patch("src.server.services.job_board_service.get_supabase_client", return_value=sb_client))
        stack.enter_context(patch("src.server.services.token_usage_service.get_supabase_client", return_value=sb_client))
        # Isolated DB has only the 5 target tables (no archon_agents); use in-memory agent config double.
        stack.enter_context(
            patch(
                "src.server.services.agent_registry.get_agent_config",
                side_effect=lambda agent_id: dict(FALLBACK_AGENT_CONFIG.get(agent_id, {"name": "Archon MarketBot"})),
            )
        )
        stack.enter_context(patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()))
        stack.enter_context(patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()))
        stack.enter_context(patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")))
        stack.enter_context(
            patch(
                "src.server.services.llm.decisions_client.decisions_client.classify_choice",
                AsyncMock(side_effect=DecisionsUnavailableError("skip")),
            )
        )
        stack.enter_context(patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response", _fake_llm))
        stack.enter_context(patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])))
        stack.enter_context(patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95))
        stack.enter_context(patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()))

        mock_scheduler = MagicMock()
        mock_scheduler._scheduler = MagicMock(running=True)
        mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])
        stack.enter_context(patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler))

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as ac:
            r_ok = await ac.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: token},
                json={"run_id": real_run_id, "batch_id": "batch-real-ok", "jobs": [job_ok]},
            )
            assert r_ok.status_code == 200 and r_ok.json() == {"status": "success", "received": 1, "saved": 1}

            r_fail = await ac.post(
                "/internal/leads/ingest",
                headers={INTERNAL_HEADER: token},
                json={"run_id": real_run_id, "batch_id": "batch-real-fail", "jobs": [job_rej, job_fail]},
            )
            assert r_fail.status_code == 503

            rs_fail = await ac.post(
                "/internal/leads/receipt-status",
                headers={INTERNAL_HEADER: token},
                json={"action": "ingest", "run_id": real_run_id, "batch_id": "batch-real-fail", "jobs": [job_rej, job_fail]},
            )
            assert rs_fail.status_code == 200
            rs_body = rs_fail.json()
            assert rs_body["status"] == "failed"
            assert rs_body["response"]["has_unknown_side_effect"] is False
            assert len(rs_body["items"]) == 2
            assert {it["item_status"] for it in rs_body["items"]} == {"rejected", "failed"}

            r_ds = await ac.post(
                "/internal/leads/trigger-downstream",
                headers={INTERNAL_HEADER: token},
                json={"run_id": real_run_id},
            )
            assert r_ds.status_code == 200

            audit_resp = await ac.get(f"/internal/leads/run-audit/{real_run_id}", headers={INTERNAL_HEADER: token})
            assert audit_resp.status_code == 200
            audit = audit_resp.json()
            assert audit["run_status"] == "completed_with_failures"
            assert audit["unique_saved_leads"] == 1
            assert audit["downstream_trigger_count"] == 1
            assert audit["token_usage"]["calls"] == 5
            assert audit["token_usage"]["usage_confirmed"] is True
            assert audit["token_usage"]["cost_usd"] is not None and audit["token_usage"]["cost_usd"] > 0
            assert audit["roi"]["roi_status"] == "insufficient_data"

            by_batch = {r["batch_id"]: r for r in audit["receipts"] if r.get("action") == "ingest"}
            assert by_batch["batch-real-ok"]["usage_confirmed"] is True
            assert by_batch["batch-real-ok"]["unconfirmed_reasons"] == []
            assert by_batch["batch-real-ok"]["cost_usd"] is not None and by_batch["batch-real-ok"]["cost_usd"] >= 0
            assert by_batch["batch-real-fail"]["usage_confirmed"] is True
            assert by_batch["batch-real-fail"]["unconfirmed_reasons"] == []
            assert by_batch["batch-real-fail"]["cost_usd"] is not None and by_batch["batch-real-fail"]["cost_usd"] >= 0

            neg_tracker = ReceiptUsageTracker()
            with receipt_usage_scope(run_id=real_run_id, batch_id="batch-real-ok", item_index=0, tracker=neg_tracker):
                await TokenUsageService.log_usage(
                    request_id=f"iso-bad-neg-{real_run_id}",
                    model=get_model_path("DEFAULT_TEXT"),
                    provider="gemini",
                    input_tokens=-1,
                    output_tokens=10,
                    context_type="lead_evaluator_ALICE_LEAD_JUDGE",
                )
                await TokenUsageService.log_usage(
                    request_id=f"iso-bad-bool-{real_run_id}",
                    model=get_model_path("DEFAULT_TEXT"),
                    provider="gemini",
                    input_tokens=True,  # type: ignore[arg-type]
                    output_tokens=5,
                    context_type="lead_evaluator_ALICE_LEAD_JUDGE",
                )
            assert neg_tracker.has_unconfirmed_usage(0)
            bad_rows = (
                sb_client.table("token_usage")
                .select("request_id")
                .in_("request_id", [f"iso-bad-neg-{real_run_id}", f"iso-bad-bool-{real_run_id}"])
                .execute()
                .data
            )
            assert bad_rows == []

            dup_req_id = f"iso-{real_run_id}-ok0"
            dup_ins = sb_client.table("token_usage").insert(
                {
                    "request_id": dup_req_id,
                    "model": get_model_path("DEFAULT_TEXT"),
                    "provider": "gemini",
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "cost_usd": 0.001,
                    "context_type": "lead_evaluator_ALICE_LEAD_JUDGE",
                    "run_id": real_run_id,
                    "batch_id": "batch-real-fail",
                    "item_index": 0,
                }
            ).execute()
            dup_row_id = dup_ins.data[0]["id"]
            try:
                dup_audit = (await ac.get(f"/internal/leads/run-audit/{real_run_id}", headers={INTERNAL_HEADER: token})).json()
                assert dup_audit["token_usage"]["usage_confirmed"] is False
                assert dup_audit["token_usage"]["cost_usd"] is None
                assert any(f"duplicate_token_usage_request_id:{dup_req_id}" in r for r in dup_audit["token_usage"]["unconfirmed_reasons"])
                dup_by_b = {r["batch_id"]: r for r in dup_audit["receipts"] if r.get("action") == "ingest"}
                assert dup_by_b["batch-real-ok"]["usage_confirmed"] is False and dup_by_b["batch-real-ok"]["cost_usd"] is None
                assert dup_by_b["batch-real-fail"]["usage_confirmed"] is False and dup_by_b["batch-real-fail"]["cost_usd"] is None
            finally:
                sb_client.table("token_usage").delete().eq("id", dup_row_id).execute()

            orphan_ins = sb_client.table("token_usage").insert(
                {
                    "request_id": f"iso-orphan-{real_run_id}",
                    "model": get_model_path("DEFAULT_TEXT"),
                    "provider": "gemini",
                    "input_tokens": 50,
                    "output_tokens": 10,
                    "cost_usd": 0.001,
                    "context_type": "lead_evaluator_ALICE_LEAD_JUDGE",
                    "run_id": real_run_id,
                    "batch_id": "ghost-batch-nonexistent",
                    "item_index": 0,
                }
            ).execute()
            orphan_row_id = orphan_ins.data[0]["id"]
            try:
                orphan_audit = (await ac.get(f"/internal/leads/run-audit/{real_run_id}", headers={INTERNAL_HEADER: token})).json()
                assert orphan_audit["token_usage"]["usage_confirmed"] is False
                assert orphan_audit["token_usage"]["cost_usd"] is None
                assert "orphan_token_usage_batch:ghost-batch-nonexistent" in orphan_audit["token_usage"]["unconfirmed_reasons"]
            finally:
                sb_client.table("token_usage").delete().eq("id", orphan_row_id).execute()

            with tempfile.TemporaryDirectory() as tmpdir:
                j_path = Path(tmpdir) / "iso_verify.sqlite3"
                j = HarvestJournal(j_path)
                cfg_json = json.dumps(["http://testserver", ["AI"], "", 10, 1, 10, 10])
                with j.db:
                    j.db.execute("INSERT INTO runs(day, config, finished, run_id) VALUES(?,?,0,?)", ("2026-12-26", cfg_json, real_run_id))
                j.day = "2026-12-26"
                j.run_id = real_run_id
                j.page("AI", 1)
                job_ok_canon = JobData.model_validate(job_ok).model_dump(mode="json")
                job_rej_canon = JobData.model_validate(job_rej).model_dump(mode="json")
                job_fail_canon = JobData.model_validate(job_fail).model_dump(mode="json")
                for raw_job in (job_ok, job_rej, job_fail):
                    j.save(JobData.model_validate(raw_job))
                j.mark()
                j.sending({"run_id": real_run_id, "batch_id": "batch-real-ok", "jobs": [job_ok_canon]}, action="ingest")
                j.sending({"run_id": real_run_id, "batch_id": "batch-real-fail", "jobs": [job_rej_canon, job_fail_canon]}, action="ingest")
                for bid_iso in ("batch-real-ok", "batch-real-fail"):
                    cand = j.validate_isolation_candidate(run_id=real_run_id, batch_id=bid_iso, audit_reason="isolated postgres e2e")
                    j.commit_isolation(
                        batch_pk=cand["batch_pk"],
                        day="2026-12-26",
                        run_id=real_run_id,
                        batch_id=bid_iso,
                        audit_reason="isolated postgres e2e",
                        expected_urls=cand["item_urls"],
                    )
                res_close_ok = await close_isolated_batch(
                    j,
                    "http://testserver",
                    token,
                    run_id=real_run_id,
                    batch_id="batch-real-ok",
                    audit_reason="verified ok in postgres",
                    http_client=ac,
                )
                assert res_close_ok["status"] == "completed" and res_close_ok["downstream_triggered"] is True
                res_close_fail = await close_isolated_batch(
                    j,
                    "http://testserver",
                    token,
                    run_id=real_run_id,
                    batch_id="batch-real-fail",
                    audit_reason="verified fail in postgres",
                    http_client=ac,
                )
                assert res_close_fail["status"] == "failed"
                assert res_close_fail["isolation_reason"] == "isolated postgres e2e"
                assert res_close_fail["closed_audit_reason"] == "verified fail in postgres"
                assert j.db.execute("SELECT failed_count, isolated_count FROM runs WHERE run_id=?", (real_run_id,)).fetchone() == (1, 0)
                j.db.close()
