"""Pending-batch isolation state machine and item-matching guards for HarvestJournal."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS


def parse_and_match_batch_items(
    db: sqlite3.Connection,
    *,
    batch_pk: int,
    day: str,
    action: str,
    raw_payload: str,
    run_id: str | None,
    batch_id: str | None,
    require_isolated: bool | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Verify batch payload jobs strictly match local SQLite item rows and canonical JobData."""
    from src.server.services.crawling.clients.job104_client import JobData

    if action != "ingest" or not (run_id or "").strip() or not (batch_id or "").strip():
        raise RuntimeError("Only ingest batches with complete run_id and batch_id are eligible")
    try:
        payload = json.loads(raw_payload)
    except ValueError as exc:
        raise RuntimeError("Batch payload is corrupted JSON") from exc
    if not isinstance(payload, dict) or payload.get("run_id") != run_id or payload.get("batch_id") != batch_id:
        raise RuntimeError("Batch payload run_id/batch_id mismatch")
    jobs = payload.get("jobs")
    if not isinstance(jobs, list) or not jobs or not all(isinstance(j, dict) for j in jobs):
        raise RuntimeError("Batch payload jobs missing or empty")

    payload_by_url: dict[str, dict[str, Any]] = {}
    job_urls: list[str] = []
    for raw_job in jobs:
        try:
            canonical_job = JobData.model_validate(raw_job).model_dump(mode="json")
        except Exception as exc:
            raise RuntimeError("Batch payload job failed JobData schema validation") from exc
        if raw_job != canonical_job:
            raise RuntimeError("Batch payload job JSON does not match canonical JobData schema")
        u = str(canonical_job.get("url") or "").strip()
        if not u or u in payload_by_url:
            raise RuntimeError("Batch payload contains missing or duplicate job URLs")
        payload_by_url[u] = canonical_job
        job_urls.append(u)

    item_rows = db.execute(
        "SELECT url, detail, COALESCE(isolated, 0) FROM items WHERE batch=? AND day=? ORDER BY rowid",
        (batch_pk, day),
    ).fetchall()
    total_for_batch = db.execute("SELECT COUNT(*) FROM items WHERE batch=?", (batch_pk,)).fetchone()[0]
    if total_for_batch != len(item_rows) or len(item_rows) != len(job_urls):
        raise RuntimeError("Local SQLite items count does not match batch payload jobs")
    item_urls = [str(r[0] or "").strip() for r in item_rows]
    if set(item_urls) != set(job_urls):
        raise RuntimeError("Local SQLite items URLs do not match batch payload jobs")
    for u, detail_raw, iso_flag in item_rows:
        if require_isolated is True and iso_flag != 1:
            raise RuntimeError("Isolated batch has un-isolated item row")
        if require_isolated is False and iso_flag != 0:
            raise RuntimeError("Item row is already marked isolated")
        try:
            detail_obj = json.loads(detail_raw)
            canonical_detail = JobData.model_validate(detail_obj).model_dump(mode="json")
        except Exception as exc:
            raise RuntimeError("Local item detail JSON is invalid") from exc
        if not isinstance(detail_obj, dict) or detail_obj != canonical_detail or canonical_detail.get("url") != u:
            raise RuntimeError("Local item detail URL or schema mismatch")
        if canonical_detail != payload_by_url[u]:
            raise RuntimeError("Batch payload job JSON does not match local SQLite item detail")
    return jobs, item_urls


def is_valid_isolated_row(db: sqlite3.Connection, row: tuple[Any, ...]) -> bool:
    """Return True iff a batches row satisfies all isolated_pending invariants and item parity."""
    batch_pk, day, action, raw_payload, run_id, batch_id, _retry, replay_blocked, term_status, reason, isolated_at = row
    if (
        term_status != ISOLATED_PENDING_STATUS
        or action != "ingest"
        or replay_blocked != 1
        or not (run_id or "").strip()
        or not (batch_id or "").strip()
        or not (reason or "").strip()
        or not (isolated_at or "").strip()
    ):
        return False
    try:
        parse_and_match_batch_items(
            db,
            batch_pk=batch_pk,
            day=day,
            action=action,
            raw_payload=raw_payload,
            run_id=run_id,
            batch_id=batch_id,
            require_isolated=True,
        )
    except RuntimeError:
        return False
    return True


class HarvestJournalIsolationMixin:
    """Isolation quarantine and query methods composed into HarvestJournal."""

    db: sqlite3.Connection
    day: str

    def isolated_item_count(self, *, day: str | None = None) -> int:
        target_day = day if day is not None else self.day
        return int(
            self.db.execute(
                "SELECT COUNT(*) FROM items WHERE day=? AND COALESCE(isolated,0)=1",
                (target_day,),
            ).fetchone()[0]
        )

    def isolated_urls(self) -> set[str]:
        """Return all job URLs quarantined under explicit isolated_pending batches across all days."""
        urls = {
            str(r[0])
            for r in self.db.execute("SELECT url FROM items WHERE COALESCE(isolated, 0)=1")
            if r[0]
        }
        rows = self.db.execute(
            "SELECT payload FROM batches WHERE terminal_status=? AND action='ingest'",
            (ISOLATED_PENDING_STATUS,),
        ).fetchall()
        for (raw_payload,) in rows:
            try:
                payload = json.loads(raw_payload)
            except ValueError:
                continue
            for job in payload.get("jobs", []) if isinstance(payload, dict) else []:
                if isinstance(job, dict) and job.get("url"):
                    urls.add(str(job["url"]))
        return urls

    def validate_isolation_candidate(
        self,
        *,
        run_id: str,
        batch_id: str,
        audit_reason: str,
    ) -> dict[str, Any]:
        """Validate a single unresolved pending ingest batch before verifying HF receipt-status."""
        rid = (run_id or "").strip()
        bid = (batch_id or "").strip()
        reason = (audit_reason or "").strip()
        if not rid or not bid or not reason:
            raise ValueError("Explicit --run-id, --batch-id, and --audit-reason are all required")
        rows = self.db.execute(
            "SELECT id, day, action, payload, response, run_id, batch_id, terminal_status "
            "FROM batches WHERE run_id=? AND batch_id=? ORDER BY id",
            (rid, bid),
        ).fetchall()
        if not rows:
            raise RuntimeError(f"Batch not found in SQLite journal for run_id={rid!r}, batch_id={bid!r}")
        if len(rows) > 1:
            raise RuntimeError(f"Ambiguous multiple batch rows matched run_id={rid!r}, batch_id={bid!r}")
        batch_pk, day, action, raw_payload, response, row_rid, row_bid, term_status = rows[0]
        if action != "ingest":
            raise RuntimeError(f"Only ingest batches can be isolated (got action={action!r})")
        if response is not None:
            raise RuntimeError("Batch already has a stored response and is not pending")
        if term_status == ISOLATED_PENDING_STATUS:
            raise RuntimeError(f"Batch {rid}/{bid} is already isolated")
        if term_status is not None:
            raise RuntimeError(f"Batch already has terminal_status={term_status!r}")
        jobs, item_urls = parse_and_match_batch_items(
            self.db,
            batch_pk=batch_pk,
            day=day,
            action=action,
            raw_payload=raw_payload,
            run_id=row_rid,
            batch_id=row_bid,
            require_isolated=False,
        )
        return {
            "batch_pk": batch_pk,
            "day": day,
            "run_id": rid,
            "batch_id": bid,
            "audit_reason": reason,
            "jobs": jobs,
            "item_urls": item_urls,
        }

    def commit_isolation(
        self,
        *,
        batch_pk: int,
        day: str,
        run_id: str,
        batch_id: str,
        audit_reason: str,
        expected_urls: list[str],
    ) -> dict[str, Any]:
        """Atomically quarantine the verified pending ingest batch in SQLite (response remains NULL)."""
        reason = audit_reason.strip()
        isolated_at = datetime.now(timezone.utc).isoformat()
        if self.db.in_transaction:
            raise RuntimeError("Unexpected uncommitted SQLite transaction before isolation commit")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT action, payload, response, run_id, batch_id, terminal_status "
                "FROM batches WHERE id=? AND day=?",
                (batch_pk, day),
            ).fetchone()
            if not row:
                raise RuntimeError("Target batch disappeared before isolation commit")
            action, raw_payload, response, row_rid, row_bid, term_status = row
            if (
                action != "ingest"
                or response is not None
                or term_status is not None
                or row_rid != run_id
                or row_bid != batch_id
            ):
                raise RuntimeError("Target batch state changed concurrently before isolation commit")
            _, item_urls = parse_and_match_batch_items(
                self.db,
                batch_pk=batch_pk,
                day=day,
                action=action,
                raw_payload=raw_payload,
                run_id=row_rid,
                batch_id=row_bid,
                require_isolated=False,
            )
            if set(item_urls) != set(expected_urls) or len(item_urls) != len(expected_urls):
                raise RuntimeError("Batch items changed concurrently before isolation commit")

            b_res = self.db.execute(
                "UPDATE batches SET terminal_status=?, replay_blocked=1, isolation_reason=?, isolated_at=? "
                "WHERE id=? AND response IS NULL AND terminal_status IS NULL",
                (ISOLATED_PENDING_STATUS, reason, isolated_at, batch_pk),
            )
            if b_res.rowcount != 1:
                raise RuntimeError("Failed to mark batch isolated_pending cleanly")
            i_res = self.db.execute(
                "UPDATE items SET isolated=1 WHERE batch=? AND day=? AND COALESCE(isolated,0)=0",
                (batch_pk, day),
            )
            if i_res.rowcount != len(expected_urls):
                raise RuntimeError("Failed to mark all batch items isolated cleanly")
        return {
            "batch_pk": batch_pk,
            "day": day,
            "run_id": run_id,
            "batch_id": batch_id,
            "isolated_items": len(expected_urls),
            "isolation_reason": reason,
            "isolated_at": isolated_at,
        }

    def isolated_batches(self, *, run_id: str | None = None, day: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT id, day, run_id, batch_id, payload, isolation_reason, isolated_at "
            "FROM batches WHERE terminal_status=? AND response IS NULL"
        )
        params: list[Any] = [ISOLATED_PENDING_STATUS]
        if run_id is not None:
            query += " AND run_id=?"
            params.append(run_id)
        if day is not None:
            query += " AND day=?"
            params.append(day)
        query += " ORDER BY id"
        results: list[dict[str, Any]] = []
        for bpk, bday, rid, bid, raw_payload, reason, iso_at in self.db.execute(query, params).fetchall():
            try:
                jobs = json.loads(raw_payload).get("jobs", [])
                count = len(jobs) if isinstance(jobs, list) else 0
            except ValueError:
                count = 0
            results.append(
                {
                    "id": bpk,
                    "day": bday,
                    "run_id": rid,
                    "batch_id": bid,
                    "item_count": count,
                    "isolation_reason": reason,
                    "isolated_at": iso_at,
                    "response": None,
                    "usage_confirmed": False,
                }
            )
        return results

    def verify_isolated_batches(self, *, run_id: str, day: str | None = None) -> list[dict[str, Any]]:
        """Validate all isolated_pending batches for a run and return them; fail fast on invariant corruption."""
        rid = (run_id or "").strip()
        if not rid:
            raise ValueError("run_id is required")
        target_day = day if day is not None else getattr(self, "day", None)
        query = (
            "SELECT id, day, action, payload, run_id, batch_id, COALESCE(retry_count,0), "
            "COALESCE(replay_blocked,0), terminal_status, isolation_reason, isolated_at "
            "FROM batches WHERE run_id=? AND terminal_status=?"
        )
        params: list[Any] = [rid, ISOLATED_PENDING_STATUS]
        if target_day is not None:
            query += " AND day=?"
            params.append(target_day)
        rows = self.db.execute(query + " ORDER BY id", params).fetchall()
        for raw_iso in rows:
            if not is_valid_isolated_row(self.db, raw_iso):
                raise RuntimeError("Isolated batch invariant check failed; refusing unsafe resume")
        return self.isolated_batches(run_id=rid, day=target_day)

    def has_isolated_pending(self, *, run_id: str, day: str | None = None) -> bool:
        """Return True iff the target run has at least one verified isolated_pending batch."""
        return bool(self.verify_isolated_batches(run_id=run_id, day=day))

    def isolated_summary(self, *, day: str | None = None) -> dict[str, Any]:
        target_day = day if day is not None else getattr(self, "day", None)
        batches = self.isolated_batches(day=target_day)
        return {
            "isolated_pending_batches": len(batches),
            "isolated_pending_items": sum(int(b["item_count"]) for b in batches),
            "batches": batches,
        }
