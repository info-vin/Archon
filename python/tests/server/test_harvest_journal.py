"""Real SQLite files, simulated 104 transport and HTTP response loss."""

import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvest_journal import HarvestJournal  # noqa: E402
from scripts.harvest_journal_inspect import inspect_journal  # noqa: E402
from scripts.harvester_client import push_leads_to_archon  # noqa: E402
from scripts.harvester_crawl import harvest_jobs, make_remote_skip_urls_fn  # noqa: E402

from src.server.services.crawling.clients.job104_client import (  # noqa: E402
    CrawlerBlockedException,
    Job104Crawler,
    JobData,
)


@pytest.fixture
def config():
    return SimpleNamespace(
        api_url="https://example.invalid",
        keywords=["one"],
        area_codes="",
        limit=2,
        max_pages=1,
        max_total=2,
        batch_size=1,
    )


def crawler(monkeypatch):
    c = Job104Crawler()
    session = MagicMock()
    session.get.return_value.status_code = 200
    monkeypatch.setattr(c, "create_session", lambda **kw: nullcontext(session))
    return c, session


def item(key):
    return JobData(title="job", company="test", real_id=key, url="https://example.invalid/" + key)


@pytest.mark.asyncio
async def test_resume_after_detail_interruption(tmp_path, config, monkeypatch):
    c, _ = crawler(monkeypatch)
    c._fetch_from_104_sync = MagicMock(return_value=[item("a"), item("b")])
    c._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": "A"}, None, {"description": "B"}])
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    path = tmp_path / "journal"
    journal = HarvestJournal(path)
    assert journal.begin(config)
    assert journal.db.execute("PRAGMA synchronous").fetchone() == (2,)
    with pytest.raises(ValueError, match="Incomplete"):
        await harvest_jobs(["one"], 2, 1, c, journal=journal)
    assert journal.db.execute("SELECT done,error FROM pages").fetchone() == (0, "ValueError")
    journal.db.close()
    journal = HarvestJournal(path)
    assert journal.begin(config)
    assert [j.real_id for j in journal.jobs()] == ["a"]
    jobs = await harvest_jobs(["one"], 2, 1, c, journal=journal)
    assert [j.description_full for j in jobs] == ["A", "B"]
    assert journal.db.execute("SELECT done,error FROM pages").fetchone() == (1, None)
    c._fetch_from_104_sync.assert_called_once()
    assert [call.args[1] for call in c._fetch_job_detail_payload_sync.call_args_list] == ["a", "b", "b"]
    journal.db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,body,error",
    [(500, {}, ValueError), (200, {}, KeyError), (429, {}, CrawlerBlockedException), (200, {"data": []}, None)],
)
async def test_only_valid_empty_page_is_done(tmp_path, config, monkeypatch, status, body, error):
    c, session = crawler(monkeypatch)
    session.get.return_value = httpx.Response(status, json=body)
    journal = HarvestJournal(tmp_path / "journal")
    journal.begin(config)
    with pytest.raises(error) if error else nullcontext():
        await harvest_jobs(["one"], 2, 1, c, journal=journal)
    assert journal.db.execute("SELECT done FROM pages").fetchone() == (int(not error),)
    journal.db.close()


@pytest.mark.asyncio
async def test_post_lost_after_first_batch_no_replay(tmp_path, config):
    path = tmp_path / "journal"
    journal = HarvestJournal(path)
    journal.begin(config)
    journal.page("one", 1)
    for key in ("a", "b"):
        journal.save(item(key))
    journal.mark()
    received = []

    def endpoint(request):
        received.append(request.content)
        if len(received) == 2:
            raise httpx.RemoteProtocolError("response lost")
        return httpx.Response(200, json={"status": "success", "received": 1, "saved": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(endpoint)) as client:
        with pytest.raises(httpx.RemoteProtocolError):
            await push_leads_to_archon(
                journal.jobs(), config.api_url, "test", batch_size=1, journal=journal, http_client=client
            )
    journal.db.close()
    journal = HarvestJournal(path)
    with pytest.raises(RuntimeError, match="outcome unknown"):
        journal.begin(config)
    assert journal.db.execute("SELECT count(*),count(response) FROM batches").fetchone() == (2, 1)
    report = inspect_journal(path)
    assert [r["state"] for r in report["items"]] == ["batch_response", "unknown"]
    assert [r["action"] for r in report["unresolved_posts"]] == ["ingest"]
    assert len(received) == 2 and received[0] != received[1]
    journal.db.close()


def test_process_exit_rolls_back_only_uncommitted_work(tmp_path, config):
    path = tmp_path / "journal"
    code = """
import os, sys, json
from types import SimpleNamespace
sys.path.insert(0, "python")
from src.server.services.crawling.clients.job104_client import JobData
from scripts.harvest_journal import HarvestJournal
journal = HarvestJournal(sys.argv[1])
journal.begin(SimpleNamespace(**json.loads(sys.argv[2])))
journal.page("one",1)
job = JobData(title="test",company="fixture",url="https://example.invalid/a",real_id="a")
journal.listing(lambda: [job])
journal.save(job)
journal.db.execute("UPDATE pages SET done=1")
os._exit(23)
"""
    import json

    stopped = subprocess.run(
        [sys.executable, "-c", code, str(path), json.dumps(vars(config))],
        cwd=Path(__file__).resolve().parents[3],
        check=False,
    )
    assert stopped.returncode == 23
    journal = HarvestJournal(path)
    assert journal.begin(config)
    assert inspect_journal(path)["unfinished_pages"][0]["listing_saved"] == 1
    assert not journal.page("one", 1)
    assert [j.real_id for j in journal.jobs()] == ["a"]
    assert journal.listing(lambda: pytest.fail("reloaded page")) == []
    journal.db.close()


@pytest.mark.asyncio
async def test_lookup_outage_does_not_complete_or_fetch_details(tmp_path, config, monkeypatch):
    c, _ = crawler(monkeypatch)
    c._fetch_from_104_sync = MagicMock(return_value=[item("a")])
    c._skip_urls_fn = make_remote_skip_urls_fn(config.api_url, "test", strict=True)
    c._fetch_job_detail_payload_sync = MagicMock()
    monkeypatch.setattr(httpx.Client, "post", MagicMock(side_effect=httpx.ConnectError("offline")))
    journal = HarvestJournal(tmp_path / "journal")
    journal.begin(config)
    with pytest.raises(httpx.ConnectError):
        await harvest_jobs(["one"], 2, 1, c, journal=journal)
    assert journal.db.execute("SELECT done,error,listing IS NOT NULL FROM pages").fetchone() == (0, "ConnectError", 1)
    c._fetch_job_detail_payload_sync.assert_not_called()
    assert journal.jobs() == []
    journal.db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", ["trigger-downstream", "mark-closed", None])
async def test_full_cycle_does_not_reissue_post(tmp_path, config, monkeypatch, lost):
    config.dry_run = False
    config.internal_token = "test-only"
    config.ingest_timeout_secs = 1
    config.delay_min = config.delay_max = 0
    c, _ = crawler(monkeypatch)
    c._fetch_from_104_sync = MagicMock(return_value=[item("a"), item("a")])
    c._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "A"})
    c.check_job_is_open_sync = MagicMock(return_value=False)
    path = tmp_path / "journal"
    posts = []

    def endpoint(request):
        action = request.url.path.split("/")[-1]
        if request.method == "POST":
            posts.append(action)
        if action == lost:
            raise httpx.ReadTimeout("lost response")
        return httpx.Response(
            200,
            json={
                "ingest": {"status": "success", "received": 1, "saved": 1},
                "trigger-downstream": {"status": "triggered", "triggered": ["one"]},
                "active-urls": {"urls": [item("a").url]},
                "mark-closed": {"archived": 1},
            }[action],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(endpoint)) as client:
        journal = HarvestJournal(path)
        with pytest.raises(httpx.ReadTimeout) if lost else nullcontext():
            result = await run_harvester(config, crawler=c, http_client=client, journal=journal)
            assert result["saved"] == result["harvested"] == 1
            assert result["downstream_triggered"] and result["liveness"]["archived"] == 1
        journal.db.close()
        journal = HarvestJournal(path)
        with pytest.raises(RuntimeError, match="outcome unknown") if lost else nullcontext():
            result = await run_harvester(config, crawler=c, http_client=client, journal=journal)
            assert result["status"] == "already_completed"
        journal.db.close()
    assert posts == ["ingest", "trigger-downstream"] + ([] if lost == "trigger-downstream" else ["mark-closed"])
    c._fetch_job_detail_payload_sync.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429, 503])
@pytest.mark.parametrize("persistent", [False, True])
@pytest.mark.parametrize("endpoint", ["search", "detail"])
async def test_blocked_api_stops_harvest(tmp_path, config, monkeypatch, status, persistent, endpoint):
    client, session = crawler(monkeypatch)
    blocked = httpx.Response(status)
    listing = httpx.Response(200, json={"data": [{"link": {"job": "//www.104.com.tw/job/abc"}}]})
    session.get.side_effect = [blocked] if endpoint == "search" else [listing, blocked]
    journal = HarvestJournal(tmp_path / "journal") if persistent else None
    if journal:
        journal.begin(config)
    try:
        with pytest.raises(CrawlerBlockedException, match=f"HTTP {status}"):
            await harvest_jobs(["one"], 2, 1, client, journal=journal)
        expected = [client.base_url]
        if endpoint == "detail":
            expected.append(client.detail_base_url + "abc")
        assert [call.args[0] for call in session.get.call_args_list] == expected
        if journal:
            assert journal.db.execute("SELECT done FROM pages").fetchone() == (0,)
    finally:
        if journal:
            journal.db.close()


@pytest.fixture
def g14_env(tmp_path, config, monkeypatch):
    from fastapi import FastAPI

    from src.server.api_routes.internal_api import router as internal_router

    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "test-only")
    monkeypatch.setattr("src.server.services.crawling.clients.job104_client.random.uniform", lambda *_: 0)
    config.dry_run = False
    config.internal_token = "test-only"
    config.ingest_timeout_secs = 5
    config.delay_min = config.delay_max = 0

    c, _ = crawler(monkeypatch)
    c.check_job_is_open_sync = MagicMock(return_value=True)

    app = FastAPI()
    app.include_router(internal_router)
    return SimpleNamespace(
        config=config,
        crawler=c,
        transport=httpx.ASGITransport(app=app),
        journal_path=tmp_path / "journal",
    )


@pytest.mark.asyncio
async def test_g14_partial_success_triggers_downstream_once_and_blocks_restart(g14_env):
    from unittest.mock import AsyncMock, patch

    from src.server.services.job_board_service import LeadTriageError

    g14_env.crawler._fetch_from_104_sync = MagicMock(return_value=[item("a"), item("b")])
    g14_env.crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": "A"}, {"description": "B"}])

    mock_service = MagicMock()
    mock_service.identify_leads_and_save = AsyncMock(side_effect=[1, LeadTriageError("batch 2 triage failed")])
    mock_scheduler = MagicMock()
    mock_scheduler._scheduler = MagicMock(running=True)
    mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

    with (
        patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
    ):
        async with httpx.AsyncClient(transport=g14_env.transport, base_url="http://testserver") as client:
            journal = HarvestJournal(g14_env.journal_path)
            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                await run_harvester(g14_env.config, crawler=g14_env.crawler, http_client=client, journal=journal)
            assert exc_info.value.response.status_code == 503
            assert journal.acknowledged("trigger-downstream") is True
            assert journal.db.execute("SELECT COUNT(*) FROM batches WHERE response IS NULL").fetchone()[0] == 1
            journal.db.close()

            journal = HarvestJournal(g14_env.journal_path)
            with pytest.raises(RuntimeError, match="outcome unknown"):
                await run_harvester(g14_env.config, crawler=g14_env.crawler, http_client=client, journal=journal)
            journal.db.close()

    assert mock_scheduler.trigger_lead_downstream_events.call_count == 1


@pytest.mark.asyncio
async def test_g14_all_zero_saved_does_not_trigger_downstream(g14_env):
    from unittest.mock import AsyncMock, patch

    g14_env.crawler._fetch_from_104_sync = MagicMock(return_value=[item("a")])
    g14_env.crawler._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "A"})

    mock_service = MagicMock()
    mock_service.identify_leads_and_save = AsyncMock(return_value=0)
    mock_scheduler = MagicMock()
    mock_scheduler._scheduler = MagicMock(running=True)
    mock_scheduler.trigger_lead_downstream_events = MagicMock(return_value=["alice_sales_radar"])

    with (
        patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
    ):
        async with httpx.AsyncClient(transport=g14_env.transport, base_url="http://testserver") as client:
            journal = HarvestJournal(g14_env.journal_path)
            result = await run_harvester(g14_env.config, crawler=g14_env.crawler, http_client=client, journal=journal)
            assert result["saved"] == 0
            journal.db.close()

    assert mock_scheduler.trigger_lead_downstream_events.call_count == 0


@pytest.mark.asyncio
async def test_g14_downstream_failure_does_not_mask_original_503(g14_env):
    from unittest.mock import AsyncMock, patch

    from src.server.services.job_board_service import LeadTriageError

    g14_env.crawler._fetch_from_104_sync = MagicMock(return_value=[item("a"), item("b")])
    g14_env.crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=[{"description": "A"}, {"description": "B"}])

    mock_service = MagicMock()
    mock_service.identify_leads_and_save = AsyncMock(side_effect=[1, LeadTriageError("batch 2 triage failed")])
    mock_scheduler = MagicMock()
    mock_scheduler._scheduler = None  # trigger-downstream returns 503

    with (
        patch("src.server.services.job_board_service.JobBoardService", return_value=mock_service),
        patch("src.server.services.scheduler_service.scheduler_service", mock_scheduler),
    ):
        async with httpx.AsyncClient(transport=g14_env.transport, base_url="http://testserver") as client:
            journal = HarvestJournal(g14_env.journal_path)
            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                await run_harvester(g14_env.config, crawler=g14_env.crawler, http_client=client, journal=journal)
            assert exc_info.value.response.status_code == 503
            assert "/internal/leads/ingest" in str(exc_info.value.request.url)
            assert journal.acknowledged("trigger-downstream") is False
            assert journal.db.execute("SELECT COUNT(*) FROM batches WHERE action='ingest' AND response IS NULL").fetchone()[0] == 1
            assert journal.db.execute("SELECT COUNT(*) FROM batches WHERE action='trigger-downstream' AND response IS NULL").fetchone()[0] == 1
            journal.db.close()
