"""Round 5b/5c contract guards, lock OSError propagation, mac passthrough, and scheduled isolation branch tests."""

from __future__ import annotations

import fcntl
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import run_harvester  # noqa: E402
from scripts.harvest_journal_lock import harvester_lock  # noqa: E402
from scripts.harvester_isolation import isolate_pending_batch, resume_unsent_for_run  # noqa: E402
from scripts.mac_run_harvester import build_child_args  # noqa: E402
from scripts.reconcile_lead_run import extract_unresolved_batch_details  # noqa: E402
from scripts.reconcile_lead_run import main as reconcile_main  # noqa: E402

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from src.server.services.crawling.clients.job104_client import Job104Crawler  # noqa: E402
from tests.server.p2_pending_isolation_helpers import (  # noqa: E402
    make_config,
    seed_20_completed_10_pending_20_unsent,
)


@pytest.mark.asyncio
async def test_5b_contract_guards_full_json_overlap_downstream_lock_and_reconcile_visibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Items 1-5 counterexamples: config/batch_size mismatch, no-isolation refusal, failed downstream no-retrigger, full JSON & overlap checks, lock OSError propagation, mac passthrough, reconcile visibility."""
    j_path = tmp_path / "guards5b.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path)
    downstream_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal downstream_calls
        body = json.loads(request.content.decode()) if request.content else None
        if request.url.path == "/internal/leads/receipt-status":
            bid = body.get("batch_id") or DOWNSTREAM_BATCH_ID
            if body["action"] == "ingest" and bid == seeded["pending_batch_id"]:
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "ingest",
                        "run_id": seeded["run_id"],
                        "batch_id": bid,
                        "status": "pending",
                        "response": None,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": bid,
                    "status": "failed" if body["action"] == "ingest" else "not_found",
                    "response": (
                        {
                            "status": "failed",
                            "received": 1,
                            "saved": 0,
                            "rejected": 0,
                            "skipped_existing": 0,
                            "failed": 1,
                            "has_unknown_side_effect": False,
                            "failed_items": [{"item_index": 0, "url": "u", "has_unknown_side_effect": False}],
                            "model_usage": {"usage_confirmed": True},
                        }
                        if body["action"] == "ingest"
                        else None
                    ),
                },
            )
        if request.url.path == "/internal/leads/trigger-downstream":
            downstream_calls += 1
            return httpx.Response(503, json={"detail": "down"})
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        with pytest.raises(RuntimeError, match="no explicitly isolated pending batch"):
            await resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )

        with pytest.raises(RuntimeError, match="Destination api_url mismatch"):
            await isolate_pending_batch(
                journal, "https://other.invalid", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=client,
            )

        orig_payload = journal.db.execute("SELECT payload FROM batches WHERE id=?", (seeded["pending_batch_pk"],)).fetchone()[0]
        tampered_obj = json.loads(orig_payload)
        tampered_obj["jobs"][0]["title"] = "Tampered Title"
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (json.dumps(tampered_obj), seeded["pending_batch_pk"]))
        with pytest.raises(RuntimeError, match="does not match local SQLite item detail"):
            await isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=client,
            )
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (orig_payload, seeded["pending_batch_pk"]))

        await isolate_pending_batch(
            journal, "http://testserver", "tok",
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="audit 5b", http_client=client,
        )

        details = extract_unresolved_batch_details(j_path)
        assert len(details) == 1
        assert details[0]["batch_id"] == seeded["pending_batch_id"]
        assert details[0]["isolated_pending"] is True
        assert details[0]["isolation_reason"] == "audit 5b"
        monkeypatch.setattr(sys, "argv", ["reconcile_lead_run.py", "--journal", str(j_path)])
        assert reconcile_main() == 0
        out_json = json.loads(capsys.readouterr().out)
        assert len(out_json["journal"]["isolated_pending_batches"]) == 1
        assert len(out_json["unresolved_batches"]) == 1
        assert "lead_receipt_items" in out_json["reconciliation_sql"]

        with pytest.raises(RuntimeError, match="Destination api_url mismatch"):
            await resume_unsent_for_run(
                journal, "https://wrong.invalid", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        with pytest.raises(RuntimeError, match="batch_size mismatch"):
            await resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], batch_size=25, http_client=client, wait_for_ready=False
            )

        dup_url = seeded["all_jobs"][0].url
        dup_detail = seeded["all_jobs"][0].model_dump_json()
        with journal.db:
            journal.db.execute(
                "INSERT OR REPLACE INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,NULL,0)",
                (seeded["day"], dup_url + "#never", dup_detail),
            )
        with pytest.raises(RuntimeError, match="fields or URL mismatch"):
            await resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        with journal.db:
            journal.db.execute("DELETE FROM items WHERE url=?", (dup_url + "#never",))
            journal.db.execute("DELETE FROM items WHERE url=?", (seeded["all_jobs"][0].url,))
            journal.db.execute(
                "INSERT INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,NULL,0)",
                (seeded["day"], seeded["all_jobs"][0].url, dup_detail),
            )
        with pytest.raises(RuntimeError, match="overlaps with historical ingest batch"):
            await resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        with journal.db:
            journal.db.execute("DELETE FROM items WHERE url=?", (seeded["all_jobs"][0].url,))
            journal.db.execute(
                "INSERT INTO items(day, url, detail, batch, isolated) VALUES(?,?,?,1,0)",
                (seeded["day"], seeded["all_jobs"][0].url, dup_detail),
            )

        with journal.db:
            journal.db.execute("DELETE FROM items WHERE day=? AND batch IS NULL", (seeded["day"],))
            journal.db.execute(
                "INSERT INTO batches(day, action, payload, response, run_id, batch_id, replay_blocked) VALUES(?,?,?,?,?,?,1)",
                (seeded["day"], "trigger-downstream", json.dumps({"run_id": seeded["run_id"]}), None, seeded["run_id"], DOWNSTREAM_BATCH_ID),
            )
        with pytest.raises(RuntimeError, match="automatic replay disabled"):
            await resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        assert downstream_calls == 0

    journal.db.close()

    lock_path = tmp_path / "harvester.lock"
    lfd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        monkeypatch.setenv("HARVESTER_LOCK_FD", str(lfd))
        with pytest.raises(FileNotFoundError, match="caller OSError must propagate"):
            with harvester_lock(tmp_path):
                raise FileNotFoundError("caller OSError must propagate")
    finally:
        fcntl.flock(lfd, fcntl.LOCK_UN)
        os.close(lfd)

    assert build_child_args(["--run"]) == ["scripts/grok_vm_lead_harvester.py", "--batch-size", "10", "--ingest-timeout", "180"]
    assert build_child_args(
        ["--isolate-pending", "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "why"]
    ) == [
        "scripts/grok_vm_lead_harvester.py", "--isolate-pending",
        "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "why", "--ingest-timeout", "180",
    ]
    assert build_child_args(["--resume-unsent", "--run-id", "r1"]) == [
        "scripts/grok_vm_lead_harvester.py", "--resume-unsent", "--run-id", "r1", "--batch-size", "10", "--ingest-timeout", "180",
    ]
    for bad_argv in (
        ["--isolate-pending", "--run-id", "r1", "--batch-id", "b1", "--audit-reason", "w", "--journal", "/tmp/x"],
        ["--resume-unsent", "--run-id", "r1", "--batch-size", "99"],
        ["--resume-unsent", "--run-id", "r1", "--ingest-timeout", "1"],
        ["--resume-unsent", "--run-id", "r1", "--api-url", "https://evil"],
        ["--run", "--extra"],
    ):
        with pytest.raises(SystemExit):
            build_child_args(bad_argv)


@pytest.mark.asyncio
async def test_5c_scheduled_run_harvester_on_isolated_run_never_replays_not_found(tmp_path: Path) -> None:
    """Ordinary scheduled run_harvester MUST branch to safe resume BEFORE general reconcile so not_found is never replayed."""
    j_path = tmp_path / "harvest5c.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path)
    cfg = make_config()
    posted_actions: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content.decode()) if request.content else None
        if path == "/internal/leads/receipt-status":
            bid = body.get("batch_id") or DOWNSTREAM_BATCH_ID
            if body["action"] == "ingest" and bid == seeded["pending_batch_id"]:
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "ingest",
                        "run_id": seeded["run_id"],
                        "batch_id": bid,
                        "status": "pending",
                        "response": None,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": bid,
                    "status": "not_found",
                    "response": None,
                },
            )
        posted_actions.append(path)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://testserver") as client:
        await isolate_pending_batch(
            journal, cfg.api_url, cfg.internal_token,
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="5c audit", http_client=client,
        )
        batch4_jobs = [j.model_dump(mode="json") for j in seeded["all_jobs"][30:40]]
        journal.sending({"run_id": seeded["run_id"], "batch_id": "batch-4-dropped", "jobs": batch4_jobs}, action="ingest")

        crawler = Job104Crawler()
        crawler._fetch_from_104_sync = MagicMock(side_effect=AssertionError("Must not crawl"))
        crawler._fetch_job_detail_payload_sync = MagicMock(side_effect=AssertionError("Must not fetch details"))

        with pytest.raises(RuntimeError, match="automatic replay disabled in resume-unsent"):
            await run_harvester(cfg, crawler=crawler, http_client=client, wait_for_ready=False, journal=journal)

    assert posted_actions == []
    crawler._fetch_from_104_sync.assert_not_called()
    journal.db.close()
