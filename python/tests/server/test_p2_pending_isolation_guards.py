"""Rejection counterexamples, tamper guards, flock concurrency, and CLI exit code tests for P2 isolation."""

from __future__ import annotations

import fcntl
import json
import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.grok_vm_lead_harvester import main as harvester_main  # noqa: E402
from scripts.harvester_isolation import isolate_pending_batch, resume_unsent_for_run  # noqa: E402

from src.server.auth.internal_auth import DOWNSTREAM_BATCH_ID, RECEIPT_PROTOCOL_VERSION  # noqa: E402
from tests.server.p2_pending_isolation_helpers import seed_20_completed_10_pending_20_unsent  # noqa: E402


@pytest.mark.asyncio
async def test_isolation_rejection_counterexamples_and_tamper_guards(tmp_path: Path) -> None:
    """Reject missing IDs/reason, downstream action, local mismatch, non-pending server status, other unresolved, and tampered isolation rows."""
    j_path = tmp_path / "guards.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path)

    ds_pk = journal.sending({"run_id": seeded["run_id"]}, action="trigger-downstream")

    def make_handler(server_status: str = "pending", server_resp: Any = None, http_code: int = 200):
        def _h(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode())
            if http_code != 200:
                return httpx.Response(http_code, json={"detail": "conflict or unavailable"})
            return httpx.Response(
                200,
                json={
                    "protocol_version": RECEIPT_PROTOCOL_VERSION,
                    "action": body["action"],
                    "run_id": body["run_id"],
                    "batch_id": body.get("batch_id") or DOWNSTREAM_BATCH_ID,
                    "status": server_status,
                    "response": server_resp,
                },
            )

        return _h

    async with httpx.AsyncClient(transport=httpx.MockTransport(make_handler()), base_url="http://testserver") as ok_client:
        for kwargs in (
            {"run_id": "", "batch_id": seeded["pending_batch_id"], "audit_reason": "r"},
            {"run_id": seeded["run_id"], "batch_id": " ", "audit_reason": "r"},
            {"run_id": seeded["run_id"], "batch_id": seeded["pending_batch_id"], "audit_reason": "   "},
        ):
            with pytest.raises(ValueError, match="required"):
                await isolate_pending_batch(journal, "http://testserver", "tok", http_client=ok_client, **kwargs)

        with journal.db:
            journal.db.execute("UPDATE batches SET batch_id=? WHERE id=?", (DOWNSTREAM_BATCH_ID, ds_pk))
        with pytest.raises(RuntimeError, match="Only ingest batches"):
            await isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=DOWNSTREAM_BATCH_ID, audit_reason="nope", http_client=ok_client,
            )
        with journal.db:
            journal.db.execute("DELETE FROM batches WHERE id=?", (ds_pk,))

        orig_payload = journal.db.execute("SELECT payload FROM batches WHERE id=?", (seeded["pending_batch_pk"],)).fetchone()[0]
        bad_payload = json.dumps({**json.loads(orig_payload), "run_id": "wrong-run"})
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (bad_payload, seeded["pending_batch_pk"]))
        with pytest.raises(RuntimeError, match="payload run_id/batch_id mismatch"):
            await isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=ok_client,
            )
        with journal.db:
            journal.db.execute("UPDATE batches SET payload=? WHERE id=?", (orig_payload, seeded["pending_batch_pk"]))

        removed_row = journal.db.execute(
            "SELECT day, url, detail, batch FROM items WHERE batch=? LIMIT 1", (seeded["pending_batch_pk"],)
        ).fetchone()
        with journal.db:
            journal.db.execute("DELETE FROM items WHERE day=? AND url=?", (removed_row[0], removed_row[1]))
        with pytest.raises(RuntimeError, match="items count does not match"):
            await isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=ok_client,
            )
        with journal.db:
            journal.db.execute("INSERT INTO items(day,url,detail,batch) VALUES(?,?,?,?)", removed_row)

    for status_name, resp_obj, code in (
        ("completed", {"status": "success", "received": 10, "saved": 10}, 200),
        ("failed", {"status": "failed", "received": 10, "saved": 0, "failed": 1}, 200),
        ("not_found", None, 200),
        ("pending", {"unexpected": True}, 200),
        ("pending", None, 409),
        ("pending", None, 503),
    ):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(make_handler(status_name, resp_obj, code)), base_url="http://testserver"
        ) as bad_client:
            with pytest.raises(RuntimeError):
                await isolate_pending_batch(
                    journal, "http://testserver", "tok",
                    run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="r", http_client=bad_client,
                )
        row_after = journal.db.execute(
            "SELECT response, terminal_status FROM batches WHERE id=?", (seeded["pending_batch_pk"],)
        ).fetchone()
        assert row_after == (None, None)

    async with httpx.AsyncClient(transport=httpx.MockTransport(make_handler()), base_url="http://testserver") as ok_client:
        await isolate_pending_batch(
            journal, "http://testserver", "tok",
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="verified", http_client=ok_client,
        )
        with pytest.raises(RuntimeError, match="already isolated"):
            await isolate_pending_batch(
                journal, "http://testserver", "tok",
                run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="verified2", http_client=ok_client,
            )

    with journal.db:
        journal.db.execute("UPDATE batches SET replay_blocked=0 WHERE id=?", (seeded["pending_batch_pk"],))
    assert len(journal.unresolved_batches()) == 1
    with journal.db:
        journal.db.execute("UPDATE batches SET replay_blocked=1 WHERE id=?", (seeded["pending_batch_pk"],))
    assert len(journal.unresolved_batches()) == 0

    other_chunk = [j.model_dump(mode="json") for j in seeded["all_jobs"][30:40]]
    journal.sending({"run_id": seeded["run_id"], "batch_id": "batch-4-other", "jobs": other_chunk}, action="ingest")
    assert len(journal.unresolved_batches()) == 1
    journal.db.close()


@pytest.mark.asyncio
async def test_concurrency_flock_and_mid_resume_interruption_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Harvester lock prevents concurrent CLI mutation; mid-resume drop recovers cleanly without touching isolated batch."""
    j_path = tmp_path / "harvest.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path)

    lock_file = tmp_path / "harvester.lock"
    fd = os.open(lock_file, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
        monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok")
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "grok_vm_lead_harvester.py",
                "--isolate-pending",
                "--journal",
                str(j_path),
                "--run-id",
                seeded["run_id"],
                "--batch-id",
                seeded["pending_batch_id"],
                "--audit-reason",
                "locked test",
            ],
        )
        with pytest.raises(RuntimeError, match="Another harvest or maintenance command is running"):
            harvester_main()
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    drop_once = {"batch4": True}
    batch4_server_state = {"status": "not_found"}
    ingested_urls: list[str] = []
    downstream_calls = 0

    def flaky_handler(request: httpx.Request) -> httpx.Response:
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
            if body["action"] == "ingest" and batch4_server_state["status"] == "completed":
                return httpx.Response(
                    200,
                    json={
                        "protocol_version": RECEIPT_PROTOCOL_VERSION,
                        "action": "ingest",
                        "run_id": seeded["run_id"],
                        "batch_id": bid,
                        "status": "completed",
                        "response": {"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])},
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
        if request.url.path == "/internal/leads/ingest":
            if drop_once["batch4"]:
                drop_once["batch4"] = False
                raise httpx.RemoteProtocolError("simulated response lost")
            ingested_urls.extend(j["url"] for j in body["jobs"])
            return httpx.Response(200, json={"status": "success", "received": len(body["jobs"]), "saved": len(body["jobs"])})
        if request.url.path == "/internal/leads/trigger-downstream":
            downstream_calls += 1
            return httpx.Response(200, json={"status": "triggered", "triggered": ["alice"]})
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(flaky_handler), base_url="http://testserver") as client:
        await isolate_pending_batch(
            journal, "http://testserver", "tok",
            run_id=seeded["run_id"], batch_id=seeded["pending_batch_id"], audit_reason="audited", http_client=client,
        )
        with pytest.raises(httpx.RemoteProtocolError):
            await resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        assert journal.db.execute("SELECT finished FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone()[0] == 0
        assert downstream_calls == 1

        with pytest.raises(RuntimeError, match="automatic replay disabled in resume-unsent"):
            await resume_unsent_for_run(
                journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
            )
        assert ingested_urls == []
        assert downstream_calls == 1

        batch4_server_state["status"] = "completed"
        ingested_urls.extend(j.url for j in seeded["all_jobs"][30:40])
        recovered = await resume_unsent_for_run(
            journal, "http://testserver", "tok", run_id=seeded["run_id"], http_client=client, wait_for_ready=False
        )
        assert recovered["saved"] == 40
        assert recovered["status"] == "completed_with_pending_audit"
        assert downstream_calls == 1
        assert sorted(ingested_urls) == sorted(j.url for j in seeded["all_jobs"][30:50])
        assert journal.db.execute("SELECT finished, isolated_count FROM runs WHERE run_id=?", (seeded["run_id"],)).fetchone() == (1, 10)
    journal.db.close()


def test_cli_exit_codes_for_isolate_resume_and_combined_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI main() routes --isolate-pending (exit 0), --resume-unsent (exit 5), and failures+pending (exit 6)."""
    j_path = tmp_path / "harvest.sqlite3"
    journal, seeded = seed_20_completed_10_pending_20_unsent(j_path)
    journal.db.close()

    monkeypatch.setenv("ARCHON_API_URL", "http://testserver")
    monkeypatch.setenv("ARCHON_INTERNAL_TOKEN", "tok")

    monkeypatch.setattr(sys, "argv", ["grok_vm_lead_harvester.py", "--isolate-pending", "--resume-unsent"])
    with pytest.raises(ValueError, match="mutually exclusive"):
        harvester_main()

    with patch(
        "scripts.grok_vm_lead_harvester.isolate_pending_batch",
        AsyncMock(return_value={"status": "isolated_pending"}),
    ):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "grok_vm_lead_harvester.py",
                "--isolate-pending",
                "--journal",
                str(j_path),
                "--run-id",
                seeded["run_id"],
                "--batch-id",
                seeded["pending_batch_id"],
                "--audit-reason",
                "cli test",
            ],
        )
        assert harvester_main() == 0

    with patch(
        "scripts.grok_vm_lead_harvester.resume_unsent_for_run",
        AsyncMock(return_value={"status": "completed_with_pending_audit", "isolated_pending_batches": 1}),
    ):
        monkeypatch.setattr(
            sys,
            "argv",
            ["grok_vm_lead_harvester.py", "--resume-unsent", "--journal", str(j_path), "--run-id", seeded["run_id"]],
        )
        assert harvester_main() == 5

    with patch(
        "scripts.grok_vm_lead_harvester.resume_unsent_for_run",
        AsyncMock(return_value={"status": "completed_with_failures_and_pending_audit", "failed": 1, "isolated_pending_batches": 1}),
    ):
        monkeypatch.setattr(
            sys,
            "argv",
            ["grok_vm_lead_harvester.py", "--resume-unsent", "--journal", str(j_path), "--run-id", seeded["run_id"]],
        )
        assert harvester_main() == 6
