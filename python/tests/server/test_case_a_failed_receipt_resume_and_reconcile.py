"""Case A isolated tests: 273-item batch-12 failed receipt closure, safe 153-item resume, 12/26 isolation, and reconcile SQL guards."""

from __future__ import annotations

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
from scripts.harvest_journal_inspect import inspect_journal  # noqa: E402
from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS  # noqa: E402
from scripts.harvester_cli import exit_code_for_result  # noqa: E402
from scripts.harvester_config import EXIT_COMPLETED_WITH_FAILURES  # noqa: E402
from scripts.harvester_isolation import resume_unsent_for_run  # noqa: E402
from scripts.harvester_reconcile import reconcile_unresolved_posts  # noqa: E402
from scripts.reconcile_lead_run import generate_reconciliation_sql  # noqa: E402

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.config.model_ssot import get_model_path  # noqa: E402
from src.server.schemas.settings import CrawlerJobConfig  # noqa: E402
from src.server.services.agent_registry import FALLBACK_AGENT_CONFIG  # noqa: E402
from src.server.services.crawling.clients.job104_client import Job104Crawler  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402
from src.server.services.llm.decisions_client import DecisionsUnavailableError  # noqa: E402
from src.server.services.token_usage_service import TokenUsageService  # noqa: E402
from tests.server.p2_reconciliation_helpers import (  # noqa: E402
    InMemorySupabase,
    create_app,
    make_harvester_config,
    make_job,
)


def _seed_today_273_with_batch12_failed_and_1226_isolated(j_path: Path) -> tuple[HarvestJournal, dict[str, Any]]:
    """Seed SQLite with 12/26 isolated_pending (0/10) AND 2027-01-02 (273 items: 110 done, 10 blocked, 153 unsent, downstream done)."""
    cfg = make_harvester_config()
    cfg.max_total, cfg.batch_size = 300, 10
    journal = HarvestJournal(j_path)
    journal.begin(cfg)
    cfg_key = journal.db.execute("SELECT config FROM runs WHERE day=?", (journal.day,)).fetchone()[0]

    iso_run_id = "run-2026-12-26-9d1c06e8-e84a-4f74-ac10-0f8acae3516e"
    iso_batch_id = "254a8a3f-26ca-489f-bcca-0b82536546ef"
    iso_jobs = [make_job(1000 + i) for i in range(10)]
    iso_payload = {"run_id": iso_run_id, "batch_id": iso_batch_id, "jobs": [j.model_dump(mode="json") for j in iso_jobs]}

    today, today_run_id, batch12_id = "2027-01-02", "run-2027-01-02-case-a-273", "batch-12-judge-invalid-json"
    all_jobs = [make_job(i, title=f"AI Architect {i}") for i in range(273)]
    batch12_jobs = [j.model_dump(mode="json") for j in all_jobs[110:120]]

    with journal.db:
        journal.db.execute("DELETE FROM runs")
        journal.db.execute(
            "INSERT INTO runs(day, config, finished, run_id, failed_count, isolated_count) VALUES(?,?,1,?,0,10)",
            ("2026-12-26", cfg_key, iso_run_id),
        )
        iso_pk = journal.db.execute(
            "INSERT INTO batches(day, action, payload, response, run_id, batch_id, replay_blocked, terminal_status, isolation_reason, isolated_at) "
            "VALUES(?,?,?,NULL,?,?,1,?,?,?)",
            ("2026-12-26", "ingest", json.dumps(iso_payload), iso_run_id, iso_batch_id, ISOLATED_PENDING_STATUS, "12/26 unknown usage", "2026-12-26T08:00:00+00:00"),
        ).lastrowid
        for j in iso_jobs:
            journal.db.execute("INSERT INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,?,1)", ("2026-12-26", j.url, j.model_dump_json(), iso_pk))

        journal.db.execute("INSERT INTO runs(day, config, finished, run_id, failed_count, isolated_count) VALUES(?,?,0,?,0,0)", (today, cfg_key, today_run_id))
        journal.db.execute("INSERT INTO pages(day, keyword, page, listing, done) VALUES(?,?,1,'[]',1)", (today, "AI"))
        for j in all_jobs:
            journal.db.execute("INSERT INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,NULL,0)", (today, j.url, j.model_dump_json()))

        for b_idx in range(11):
            chunk = [j.model_dump(mode="json") for j in all_jobs[b_idx * 10 : (b_idx + 1) * 10]]
            bid = f"batch-{b_idx + 1:02d}"
            b_pk = journal.db.execute(
                "INSERT INTO batches(day, action, payload, response, run_id, batch_id, replay_blocked, terminal_status) VALUES(?,?,?,?,?,?,0,'completed')",
                (today, "ingest", json.dumps({"run_id": today_run_id, "batch_id": bid, "jobs": chunk}), json.dumps({"status": "success", "received": 10, "saved": 1}), today_run_id, bid),
            ).lastrowid
            for j_dict in chunk:
                journal.db.execute("UPDATE items SET batch=? WHERE day=? AND url=?", (b_pk, today, j_dict["url"]))

        b12_pk = journal.db.execute(
            "INSERT INTO batches(day, action, payload, response, run_id, batch_id, replay_blocked, terminal_status) VALUES(?,?,?,NULL,?,?,1,NULL)",
            (today, "ingest", json.dumps({"run_id": today_run_id, "batch_id": batch12_id, "jobs": batch12_jobs}), today_run_id, batch12_id),
        ).lastrowid
        for j_dict in batch12_jobs:
            journal.db.execute("UPDATE items SET batch=? WHERE day=? AND url=?", (b12_pk, today, j_dict["url"]))

        journal.db.execute(
            "INSERT INTO batches(day, action, payload, response, run_id, batch_id, replay_blocked, terminal_status) VALUES(?,?,?,?,?,?,1,'completed')",
            (today, "trigger-downstream", json.dumps({"run_id": today_run_id}), json.dumps({"status": "triggered", "triggered": ["alice_sales_radar", "bob_market_report"]}), today_run_id, None),
        )

    return journal, {
        "today": today, "today_run_id": today_run_id, "batch12_id": batch12_id, "batch12_pk": b12_pk,
        "batch12_jobs": batch12_jobs, "all_jobs": all_jobs, "iso_batch_pk": iso_pk,
    }


def _seed_cloud_batch12_failed(db: InMemorySupabase, seeded: dict[str, Any]) -> None:
    run_id, b12, b12_jobs, failed_idx = seeded["today_run_id"], seeded["batch12_id"], seeded["batch12_jobs"], 7
    model_name, cost_each = get_model_path("DEFAULT_TEXT"), 0.0001
    db.token_usage.append({
        "id": "tok-hyde-b12", "request_id": "req-hyde-b12", "run_id": run_id, "batch_id": b12, "item_index": None,
        "model": model_name, "provider": "gemini", "input_tokens": 100, "output_tokens": 50, "total_tokens": 150,
        "cost_usd": cost_each, "context_type": "lead_evaluator_ALICE_HYDE_BASELINE", "created_at": "2027-01-02T00:00:01Z",
    })
    for idx, j in enumerate(b12_jobs):
        is_failed = idx == failed_idx
        db.receipt_items[("ingest", run_id, b12, idx)] = {
            "action": "ingest", "run_id": run_id, "batch_id": b12, "item_index": idx, "source_job_url": j["url"],
            "payload_hash": compute_payload_hash(j), "item_status": "failed" if is_failed else "rejected",
            "decision": "technical_failure" if is_failed else "rejected", "stage": "layer2_llm_judge",
            "error_code": "judge_invalid_json" if is_failed else None, "error_detail": None,
            "has_unknown_side_effect": False, "lead_id": None, "model_calls": 1,
        }
        db.token_usage.append({
            "id": f"tok-b12-{idx}", "request_id": f"req-b12-{idx}", "run_id": run_id, "batch_id": b12, "item_index": idx,
            "model": model_name, "provider": "gemini", "input_tokens": 100, "output_tokens": 20, "total_tokens": 120,
            "cost_usd": cost_each, "context_type": "lead_evaluator_ALICE_LEAD_JUDGE", "created_at": f"2027-01-02T00:00:{idx + 2:02d}Z",
        })
    failed_resp = {
        "status": "failed", "received": 10, "saved": 0, "rejected": 9, "skipped_existing": 0, "failed": 1,
        "has_unknown_side_effect": False, "error_code": "judge_invalid_json",
        "failed_items": [{"item_index": failed_idx, "url": b12_jobs[failed_idx]["url"], "stage": "layer2_llm_judge", "error_code": "judge_invalid_json", "has_unknown_side_effect": False}],
        "model_usage": {"total_calls": 11, "input_tokens": 1100, "output_tokens": 250, "total_tokens": 1350, "cost_usd": round(11 * cost_each, 6), "cost_status": "confirmed", "usage_confirmed": True, "unconfirmed_reasons": []},
    }
    db.receipts[("ingest", run_id, b12)] = {
        "action": "ingest", "run_id": run_id, "batch_id": b12, "payload_hash": compute_payload_hash(b12_jobs),
        "status": "failed", "response": failed_resp, "created_at": "2027-01-02T00:00:00Z",
    }
    db.receipts[("trigger-downstream", run_id, DOWNSTREAM_BATCH_ID)] = {
        "action": "trigger-downstream", "run_id": run_id, "batch_id": DOWNSTREAM_BATCH_ID,
        "payload_hash": compute_payload_hash({"action": "trigger-downstream", "run_id": run_id}),
        "status": "completed", "response": {"status": "triggered", "triggered": ["alice_sales_radar", "bob_market_report"]},
        "created_at": "2027-01-02T00:01:00Z",
    }


@pytest.mark.asyncio
async def test_case_a_close_verified_batch12_and_resume_153_without_duplicate_downstream_or_touching_1226(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Today's 273-item run with verified failed batch 12 closes batch 12, resumes 153 unsent, keeps 0 duplicate downstream and 12/26 isolated."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    j_path = tmp_path / "mini_273.sqlite3"
    journal, seeded = _seed_today_273_with_batch12_failed_and_1226_isolated(j_path)
    db = InMemorySupabase()
    _seed_cloud_batch12_failed(db, seeded)

    asgi = httpx.ASGITransport(app=create_app())
    ingested_batches: list[list[str]] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/leads/ingest":
            body = json.loads(request.content.decode())
            assert body["batch_id"] != seeded["batch12_id"], "Must NEVER re-send verified failed batch 12"
            urls = [j["url"] for j in body["jobs"]]
            ingested_batches.append(urls)
            return httpx.Response(200, json={"status": "success", "received": len(urls), "saved": 0})
        if request.url.path in ("/internal/leads/trigger-downstream", "/internal/leads/mark-closed", "/internal/leads/active-urls"):
            raise AssertionError(f"Forbidden endpoint during safe resume: {request.url.path}")
        return await asgi.handle_async_request(request)

    with patch("src.server.utils.get_supabase_client", return_value=db):
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler), base_url="http://testserver") as client:
            res = await resume_unsent_for_run(
                journal, "http://testserver", "test-only",
                run_id=seeded["today_run_id"], batch_size=10, http_client=client, wait_for_ready=False,
            )

    assert res["status"] == "completed_with_failures" and res["failed"] == 1
    assert res["failed_items"][0]["error_code"] == "judge_invalid_json" and res["failed_items"][0]["item_index"] == 7
    assert res["failed_items"][0]["url"] == seeded["batch12_jobs"][7]["url"]
    assert res["received"] == 273 and res["saved"] == 11 and res["downstream_triggered"] is True
    assert len(ingested_batches) == 16 and [u for b in ingested_batches for u in b] == [j.url for j in seeded["all_jobs"][120:273]]
    assert journal.db.execute("SELECT terminal_status, replay_blocked, response IS NOT NULL FROM batches WHERE id=?", (seeded["batch12_pk"],)).fetchone() == ("failed", 1, 1)
    assert journal.db.execute("SELECT finished, failed_count FROM runs WHERE run_id=?", (seeded["today_run_id"],)).fetchone() == (1, 1)
    assert journal.db.execute("SELECT terminal_status, replay_blocked, response FROM batches WHERE id=?", (seeded["iso_batch_pk"],)).fetchone() == (ISOLATED_PENDING_STATUS, 1, None)
    inspected = inspect_journal(j_path)
    assert inspected["summary"]["isolated_pending_batches"] == 1 and inspected["summary"]["failed_batches"] == 1 and inspected["summary"]["unsent_items"] == 0
    journal.db.close()


@pytest.mark.asyncio
async def test_case_a_rejects_manual_flag_0_of_10_bypass_run_audit_mismatch_and_not_found_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject run-audit usage mismatch, 0/10 manual bypass, and not_found auto-replay during safe resume."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    j_path = tmp_path / "reject_bypass.sqlite3"
    journal, seeded = _seed_today_273_with_batch12_failed_and_1226_isolated(j_path)
    db = InMemorySupabase()
    _seed_cloud_batch12_failed(db, seeded)

    # 1. Missing token_usage row -> run-audit usage_confirmed=False blocks closure
    db.token_usage.pop()
    with patch("src.server.utils.get_supabase_client", return_value=db):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as client:
            with pytest.raises(RuntimeError, match="usage not confirmed|run-audit"):
                await resume_unsent_for_run(journal, "http://testserver", "test-only", run_id=seeded["today_run_id"], http_client=client, wait_for_ready=False)
    assert journal.db.execute("SELECT terminal_status, response FROM batches WHERE id=?", (seeded["batch12_pk"],)).fetchone() == (None, None)

    # 2. Server returns not_found -> safe resume MUST NOT auto-replay batch 12
    db.receipts.pop(("ingest", seeded["today_run_id"], seeded["batch12_id"]))
    with patch("src.server.utils.get_supabase_client", return_value=db):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as client:
            with pytest.raises(RuntimeError, match="automatic replay disabled"):
                await resume_unsent_for_run(journal, "http://testserver", "test-only", run_id=seeded["today_run_id"], http_client=client, wait_for_ready=False)

    # 3. 0/10 items with reconciled_manually=True bypass flag MUST be rejected
    manual_resp = {
        "status": "failed", "received": 10, "saved": 0, "rejected": 9, "skipped_existing": 0, "failed": 1,
        "has_unknown_side_effect": False, "failed_items": [{"item_index": 7, "url": seeded["batch12_jobs"][7]["url"], "has_unknown_side_effect": False}],
        "model_usage": {"usage_confirmed": True, "manual_audit": True}, "reconciled_manually": True,
    }
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={
            "protocol_version": RECEIPT_PROTOCOL_VERSION, "action": "ingest", "run_id": seeded["today_run_id"],
            "batch_id": seeded["batch12_id"], "status": "failed", "response": manual_resp, "items": None,
        })),
        base_url="http://testserver",
    ) as client:
        with pytest.raises(RuntimeError, match="per-item"):
            await reconcile_unresolved_posts(journal, "http://testserver", "test-only", expected_run_id=seeded["today_run_id"], http_client=client)
    assert journal.db.execute("SELECT terminal_status, response FROM batches WHERE id=?", (seeded["batch12_pk"],)).fetchone() == (None, None)
    journal.db.close()


def test_case_a_reconcile_lead_run_refuses_unconfirmed_usage_and_0_of_10_items_and_adds_guards() -> None:
    """reconcile_lead_run.py refuses UPDATE without confirmed usage & per-item audits; guards response IS NULL + ROW_COUNT + log window."""
    jobs = [make_job(i).model_dump(mode="json") for i in range(10)]
    urls, p_hash = [str(j["url"]) for j in jobs], compute_payload_hash(jobs)

    ro_sql = generate_reconciliation_sql(run_id="run-1226", batch_id="b3", payload_hash=p_hash, urls=urls, day="2026-12-26")
    assert "UPDATE public.lead_receipts" not in ro_sql
    assert "created_at >=" in ro_sql.split("FROM public.archon_logs", 1)[1].split(";", 1)[0]

    with pytest.raises(ValueError, match="confirm-usage"):
        generate_reconciliation_sql(
            run_id="run-1226", batch_id="b3", payload_hash=p_hash, urls=urls,
            saved=0, rejected=9, skipped_existing=0, failed=1, failed_urls=[urls[1]],
            failed_stage="layer2_llm_judge", failed_error_code="judge_invalid_json",
            manual_audit_confirmed=True, usage_confirmed=False,
        )
    with pytest.raises(ValueError, match="item_audits|per-item"):
        generate_reconciliation_sql(
            run_id="run-1226", batch_id="b3", payload_hash=p_hash, urls=urls,
            saved=0, rejected=9, skipped_existing=0, failed=1, failed_urls=[urls[1]],
            failed_stage="layer2_llm_judge", failed_error_code="judge_invalid_json",
            manual_audit_confirmed=True, usage_confirmed=True,
        )

    item_audits = [
        {
            "item_index": i, "source_job_url": urls[i], "payload_hash": compute_payload_hash(jobs[i]),
            "item_status": "failed" if i == 1 else "rejected", "decision": "technical_failure" if i == 1 else "rejected",
            "stage": "layer2_llm_judge", "error_code": "judge_invalid_json" if i == 1 else None,
            "has_unknown_side_effect": False, "model_calls": 1,
        }
        for i in range(10)
    ]
    model_usage = {"total_calls": 11, "input_tokens": 1100, "output_tokens": 250, "total_tokens": 1350, "cost_usd": 0.0011, "usage_confirmed": True}
    safe_sql = generate_reconciliation_sql(
        run_id="run-1226", batch_id="b3", payload_hash=p_hash, urls=urls, day="2026-12-26",
        saved=0, rejected=9, skipped_existing=0, failed=1, failed_urls=[urls[1]],
        failed_stage="layer2_llm_judge", failed_error_code="judge_invalid_json",
        manual_audit_confirmed=True, usage_confirmed=True, item_audits=item_audits, model_usage=model_usage,
    )
    assert "AND status = 'pending' AND response IS NULL" in safe_sql
    assert "GET DIAGNOSTICS" in safe_sql and "RAISE EXCEPTION" in safe_sql
    assert "INSERT INTO public.lead_receipt_items" in safe_sql and '"reconciled_manually": true' not in safe_sql


@pytest.mark.asyncio
async def test_case_a_live_run_harvester_in_round_503_verifies_closes_continues_and_blocks_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real run_harvester entry: verified 503 failed batch closes in-round & continues remaining batches (1 downstream, exit 4); unverified 503 still blocks."""
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    all_jobs = [make_job(i, title=f"AI Engineer::j{i}") for i in range(30)]

    def _make_crawler() -> Job104Crawler:
        c = Job104Crawler()
        sess = MagicMock()
        sess.get.return_value.status_code = 200
        monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(sess))
        c._fetch_from_104_sync = MagicMock(return_value=all_jobs)
        c._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": f"d {i}"} for i in range(30)])
        c.check_job_is_open_sync = MagicMock(return_value=True)
        return c

    seq = {"n": 0}

    async def _llm_ok(self: Any, prompt_name: str, **_kw: Any) -> str:
        seq["n"] += 1
        await TokenUsageService.log_usage(
            request_id=f"req-live-{seq['n']}", model=get_model_path("DEFAULT_TEXT"), provider="gemini",
            input_tokens=100, output_tokens=20, context_type=f"lead_evaluator_{prompt_name}",
        )
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE"
        if prompt_name == "ALICE_INFER_NEED":
            return "Automate workflow"
        idx = int(_kw["format_kwargs"]["title"].split("::j")[-1])
        if idx == 17:
            return "{broken_json"
        if 10 <= idx < 20:
            return '{"category":"X","confidence":0.9,"reason":"skip"}'
        return '{"category":"A","confidence":0.92,"reason":"fit","role_level":"architect_lead","tech_depth":"system_architecture"}'

    async def _llm_unconfirmed(self: Any, prompt_name: str, **_kw: Any) -> str:
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE"  # Omit HyDE usage -> run-audit usage_confirmed=False
        return await _llm_ok(self, prompt_name, **_kw)

    for mode, llm_fn in (("verified", _llm_ok), ("unconfirmed", _llm_unconfirmed)):
        db = InMemorySupabase()
        sched = MagicMock(_scheduler=MagicMock(running=True), trigger_lead_downstream_events=MagicMock(return_value=["alice", "bob"]))
        with (
            patch("src.server.utils.get_supabase_client", return_value=db),
            patch("src.server.services.job_board_service.get_supabase_client", return_value=db),
            patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
            patch("src.server.services.job_board_service.JobBoardService._fetch_excluded_companies", return_value=set()),
            patch("src.server.services.job_board_service.JobBoardService._get_crawler_config", return_value=CrawlerJobConfig()),
            patch("src.server.services.agent_registry.get_agent_config", side_effect=lambda a: dict(FALLBACK_AGENT_CONFIG.get(a, {"name": "Archon MarketBot"}))),
            patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.get_core_text", AsyncMock(return_value="core")),
            patch("src.server.services.llm.decisions_client.decisions_client.classify_choice", AsyncMock(side_effect=DecisionsUnavailableError("skip"))),
            patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.generate_llm_response", llm_fn),
            patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
            patch("src.server.services.crawling.lead_evaluator.LeadEvaluator.cosine_similarity", return_value=0.95),
            patch("src.server.services.scheduler_service.scheduler_service", sched),
            patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://testserver") as client:
                j = HarvestJournal(tmp_path / f"live_{mode}.sqlite3")
                if mode == "verified":
                    res = await run_harvester(make_harvester_config(), crawler=_make_crawler(), http_client=client, journal=j)
                    assert res["status"] == "completed_with_failures" and exit_code_for_result(res) == EXIT_COMPLETED_WITH_FAILURES
                    assert res["received"] == 30 and res["saved"] == 20 and res["failed"] == 1
                    assert res["failed_items"][0]["error_code"] == "judge_invalid_json"
                    assert res["downstream_triggered"] is True and sched.trigger_lead_downstream_events.call_count == 1
                    assert j.db.execute("SELECT finished, failed_count FROM runs").fetchone() == (1, 1) and len(db.leads) == 20
                else:
                    with pytest.raises(httpx.HTTPStatusError) as exc_503:
                        await run_harvester(make_harvester_config(), crawler=_make_crawler(), http_client=client, journal=j)
                    assert exc_503.value.response.status_code == 503
                    assert len(j.jobs(unsent=True)) == 10
                    assert j.db.execute("SELECT finished, failed_count FROM runs").fetchone() == (0, 0)
                j.db.close()
