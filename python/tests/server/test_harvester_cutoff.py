"""Scheduled readiness, interruption and restart safety using an isolated SQLite journal."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.harvest_journal import HarvestJournal
from scripts.harvester_client import ReceiptProbeAuthError, push_leads_to_archon
from scripts.harvester_hf_wait import wait_for_hf_ready_and_settle

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION
from src.server.services.crawling.clients.job104_client import JobData


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "event,expected",
    [
        ("old", "cutoff"),
        ("switch", 1500),
        ("switch_at_end", 1800),
        ("revert", 1560),
        ("receipt_503", 1515),
        ("401", "401"),
        ("403", "403"),
        ("exact", "cutoff"),
        ("late_switch", "cutoff"),
        ("stable", 900),
    ],
)
async def test_scheduled_gate(event, expected):
    elapsed = 0
    restarted = datetime(2026, 12, 29, 2, 0, tzinfo=UTC)
    start = (
        restarted + timedelta(hours=2, minutes=15 if event == "exact" else 10)
        if event in {"exact", "late_switch"}
        else restarted
    )
    stamp = restarted.isoformat()
    health_calls = 0

    async def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds

    def handler(req):
        nonlocal health_calls
        if req.url.path.endswith("/runs"):
            return httpx.Response(
                200,
                json={"workflow_runs": [{"id": 1, "event": "schedule", "status": "completed", "created_at": stamp}]},
            )
        if req.url.path.endswith("/jobs"):
            step = {"name": "Perform Action", "status": "completed", "conclusion": "success", "completed_at": stamp}
            return httpx.Response(200, json={"jobs": [{"name": "manage-space", "steps": [step]}]})
        if req.url.path == "/health":
            health_calls += 1
            if event in {"401", "403"}:
                return httpx.Response(int(event))
            offset = 0
            if event == "old":
                offset = -60
            elif event in {"switch", "late_switch"} and elapsed >= 600:
                offset = 600
            elif event == "revert" and elapsed == 600:
                offset = 600
            elif event == "switch_at_end" and elapsed >= 900:
                offset = 900
            return httpx.Response(
                200,
                json={
                    "started_at": (restarted + timedelta(seconds=offset)).isoformat(),
                    "git_sha": "same",
                    "ready": True,
                    "schema_valid": True,
                },
            )
        assert req.url.path.endswith("/receipt-status")
        if event == "receipt_503" and elapsed == 600:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "protocol_version": RECEIPT_PROTOCOL_VERSION,
                "action": "trigger-downstream",
                "run_id": "protocol-probe",
                "batch_id": DOWNSTREAM_BATCH_ID,
                "status": "not_found",
                "response": None,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        probe = wait_for_hf_ready_and_settle(
            "https://example.invalid",
            "test",
            http_client=client,
            github_http_client=client,
            clock_fn=lambda: elapsed,
            wall_clock_fn=lambda: start + timedelta(seconds=elapsed),
            sleep_fn=sleep,
            max_wait_secs=2000,
        )
        if expected == "cutoff":
            with pytest.raises(TimeoutError, match="(?i)cutoff"):
                await probe
        elif event in {"401", "403"}:
            with pytest.raises(ReceiptProbeAuthError, match=event):
                await probe
            assert health_calls == 1 and elapsed == 0
        else:
            result = await probe
            assert result["waited_settle_secs"] == 900 and elapsed == expected


@pytest.mark.asyncio
async def test_deadline_between_batches_keeps_unsent_for_restart(tmp_path):
    path = tmp_path / "journal"
    cfg = SimpleNamespace(
        api_url="https://example.invalid",
        keywords=["one"],
        area_codes="",
        limit=2,
        max_pages=1,
        max_total=2,
        batch_size=1,
    )
    journal = HarvestJournal(path)
    assert journal.begin(cfg)
    journal.page("one", 1)
    for key in ("a", "b"):
        journal.save(JobData(title="job", company="test", real_id=key, url=cfg.api_url + "/" + key))
    journal.mark()
    calls = []

    def handler(request):
        calls.append(request.content)
        journal.deadline = datetime.now(UTC) - timedelta(seconds=1)
        return httpx.Response(200, json={"status": "success", "received": 1, "saved": 0})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TimeoutError, match="(?i)cutoff"):
            await push_leads_to_archon(
                journal.jobs(), cfg.api_url, "test", batch_size=1, journal=journal, http_client=client
            )
        assert len(calls) == 1 and not journal.unresolved_batches()
        with pytest.raises(TimeoutError, match="(?i)cutoff"):
            journal.sending({}, "trigger-downstream")
        with pytest.raises(TimeoutError, match="(?i)cutoff"):
            journal.increment_retry(1)
        journal.db.close()
        journal = HarvestJournal(path)
        assert journal.begin(cfg)
        assert [j.real_id for j in journal.jobs(unsent=True)] == ["b"]
        await push_leads_to_archon(
            journal.jobs(unsent=True), cfg.api_url, "test", batch_size=1, journal=journal, http_client=client
        )
        assert len(set(calls)) == 2 and not journal.jobs(unsent=True)
        assert journal.db.execute("SELECT count(*),count(response) FROM batches").fetchone() == (2, 2)
        journal.db.close()


@pytest.mark.asyncio
async def test_cutoff_during_detail_keeps_page_and_resumes_without_duplicate(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import MagicMock

    from scripts.harvester_crawl import harvest_jobs

    from src.server.services.crawling.clients.job104_client import Job104Crawler

    path = tmp_path / "journal"
    cfg = SimpleNamespace(
        api_url="https://example.invalid",
        keywords=["one"],
        area_codes="",
        limit=2,
        max_pages=1,
        max_total=2,
        batch_size=1,
    )
    journal = HarvestJournal(path)
    assert journal.begin(cfg)
    crawler = Job104Crawler()
    jobs = [JobData(title="job", company="test", real_id=k, url=cfg.api_url + "/" + k) for k in ("a", "b")]
    listing = MagicMock(return_value=jobs)
    seen = []

    def detail(session, real_id, url, **kwargs):
        seen.append(real_id)
        if real_id == "a":
            journal.deadline = datetime.now(UTC) - timedelta(seconds=1)
        return {"description": real_id}

    monkeypatch.setattr(crawler, "create_session", lambda **kw: nullcontext(object()))
    monkeypatch.setattr(crawler, "_fetch_from_104_sync", listing)
    monkeypatch.setattr(crawler, "_fetch_job_detail_payload_sync", detail)
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(TimeoutError, match="cutoff"):
        await harvest_jobs(["one"], 2, 1, crawler, journal=journal)
    assert seen == ["a"] and journal.has_unfinished_pages()
    journal.db.close()
    journal = HarvestJournal(path)
    assert journal.begin(cfg)
    result = await harvest_jobs(["one"], 2, 1, crawler, journal=journal)
    assert [job.real_id for job in result] == seen == ["a", "b"]
    listing.assert_called_once()
    assert not journal.has_unfinished_pages()
    journal.db.close()


@pytest.mark.asyncio
async def test_run_propagates_deadline_before_crawl(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from scripts.harvester_config import load_harvester_config
    from scripts.harvester_schedule_ssot import scheduled_run_env_overrides

    from scripts import grok_vm_lead_harvester as runner

    monkeypatch.setenv("ARCHON_API_URL", "https://example.invalid")
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test")
    for key, value in scheduled_run_env_overrides(["--run"]).items():
        monkeypatch.setenv(key, value)
    cfg = load_harvester_config(dry_run=False, keywords_arg="test")
    assert cfg.require_hf_restart and cfg.hf_ready_settle_secs == 900
    journal = HarvestJournal(tmp_path / "journal")
    wait = AsyncMock(return_value={"deadline": datetime.now(UTC) - timedelta(seconds=1)})
    crawl = AsyncMock(side_effect=AssertionError("started after cutoff"))
    monkeypatch.setattr(runner, "wait_for_hf_ready_and_settle", wait)
    monkeypatch.setattr(runner, "harvest_jobs", crawl)
    with pytest.raises(TimeoutError, match="cutoff"):
        await runner.run_harvester(cfg, journal=journal, wait_for_ready=True)
    assert wait.await_args.kwargs["require_today_restart"] is True
    crawl.assert_not_awaited()
    assert journal.db.execute("SELECT count(*) FROM runs").fetchone() == (0,)
    journal.db.close()
