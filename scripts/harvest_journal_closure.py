"""Run-contract verification, unsent-item validation, and isolated-batch closure for HarvestJournal."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from scripts.harvest_journal_isolation import parse_and_match_batch_items
from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS


class HarvestJournalClosureMixin:
    """Run-contract validation and isolated-batch closure methods composed into HarvestJournal."""

    db: sqlite3.Connection
    day: str
    run_id: str

    def isolated_urls(self) -> set[str]:
        raise NotImplementedError

    def attach_run(self, run_id: str) -> str:
        """Attach journal to an existing run_id without resetting config or starting a new run."""
        rid = (run_id or "").strip()
        if not rid:
            raise ValueError("run_id is required")
        rows = self.db.execute("SELECT day, config, run_id FROM runs WHERE run_id=?", (rid,)).fetchall()
        if not rows:
            raise RuntimeError(f"Run {rid!r} not found in harvest journal")
        if len(rows) > 1:
            raise RuntimeError(f"Ambiguous run_id {rid!r} matched {len(rows)} rows in harvest journal")
        self.day = rows[0][0]
        self.run_id = rid
        return self.day

    def validate_run_contract(
        self,
        *,
        run_id: str,
        api_url: str,
        batch_size: int | None = None,
        expected_day: str | None = None,
    ) -> dict[str, Any]:
        """Verify run_id exists in runs and matches original runs.config destination api_url and batch_size."""
        rid = (run_id or "").strip()
        if not rid:
            raise ValueError("run_id is required")
        rows = self.db.execute(
            "SELECT day, config, finished, run_id FROM runs WHERE run_id=?",
            (rid,),
        ).fetchall()
        if not rows:
            raise RuntimeError(f"Run {rid!r} not found in runs table")
        if len(rows) > 1:
            raise RuntimeError(f"Ambiguous run_id {rid!r} matched {len(rows)} runs rows")
        day, raw_config, finished, _ = rows[0]
        if expected_day is not None and day != expected_day:
            raise RuntimeError(f"Run {rid!r} day ({day!r}) does not match target batch day ({expected_day!r})")
        try:
            cfg = json.loads(raw_config)
        except ValueError as exc:
            raise RuntimeError("Corrupted runs.config JSON") from exc
        if not isinstance(cfg, list) or len(cfg) < 7 or not isinstance(cfg[0], str):
            raise RuntimeError("Invalid runs.config format")
        orig_api_url = cfg[0].strip().rstrip("/")
        orig_batch_size = cfg[6]
        if not orig_api_url or not isinstance(orig_batch_size, int) or isinstance(orig_batch_size, bool):
            raise RuntimeError("Invalid destination or batch_size in runs.config")
        if api_url.strip().rstrip("/") != orig_api_url:
            raise RuntimeError(
                f"Destination api_url mismatch against runs.config: expected {orig_api_url!r}, got {api_url!r}"
            )
        if batch_size is not None and batch_size != orig_batch_size:
            raise RuntimeError(
                f"batch_size mismatch against runs.config: expected {orig_batch_size}, got {batch_size}"
            )
        return {
            "day": day,
            "run_id": rid,
            "api_url": orig_api_url,
            "batch_size": orig_batch_size,
            "finished": bool(finished),
        }

    def _historical_ingest_urls(self, *, day: str, run_id: str | None = None) -> set[str]:
        if run_id:
            rows = self.db.execute(
                "SELECT payload FROM batches WHERE action='ingest' AND (day=? OR run_id=?)",
                (day, run_id),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT payload FROM batches WHERE action='ingest' AND day=?",
                (day,),
            ).fetchall()
        urls: set[str] = set()
        for (raw_payload,) in rows:
            try:
                payload = json.loads(raw_payload)
            except ValueError as exc:
                raise RuntimeError("Corrupted historical batch payload JSON") from exc
            for job in payload.get("jobs", []) if isinstance(payload, dict) else []:
                if isinstance(job, dict) and job.get("url"):
                    urls.add(str(job["url"]).strip())
        return urls

    def validate_unsent_items(self, *, day: str | None = None, run_id: str | None = None) -> list[Any]:
        """Validate all unsent items in SQLite: full JobData integrity and zero overlap with historical batches."""
        from src.server.services.crawling.clients.job104_client import JobData

        target_day = day if day is not None else self.day
        target_run_id = run_id if run_id is not None else getattr(self, "run_id", None)
        historical_urls = self._historical_ingest_urls(day=target_day, run_id=target_run_id) | self.isolated_urls()
        rows = self.db.execute(
            "SELECT url, detail, COALESCE(isolated,0) FROM items WHERE day=? AND batch IS NULL ORDER BY rowid",
            (target_day,),
        ).fetchall()
        validated_jobs = []
        seen_unsent: set[str] = set()
        for item_url, detail_raw, iso_flag in rows:
            if iso_flag:
                continue
            url_str = str(item_url or "").strip()
            if not url_str or url_str in seen_unsent:
                raise RuntimeError("Unsent item has missing or duplicate URL")
            seen_unsent.add(url_str)
            if url_str in historical_urls:
                raise RuntimeError(f"Unsent item URL overlaps with historical ingest batch in run: {url_str}")
            try:
                detail_obj = json.loads(detail_raw)
            except ValueError as exc:
                raise RuntimeError(f"Unsent item detail JSON is corrupted for {url_str}") from exc
            job = JobData.model_validate(detail_obj)
            canonical = job.model_dump(mode="json")
            if detail_obj != canonical or canonical.get("url") != url_str:
                raise RuntimeError(f"Unsent item detail fields or URL mismatch for {url_str}")
            if not job.real_id or not str(job.real_id).strip():
                raise RuntimeError(f"Unsent item missing real_id for {url_str}")
            validated_jobs.append(job)
        return validated_jobs

    def validate_close_isolated_candidate(
        self,
        *,
        run_id: str,
        batch_id: str,
        audit_reason: str,
    ) -> dict[str, Any]:
        """Validate an isolated_pending batch (or already closed-from-isolation batch) before cloud verification."""
        rid = (run_id or "").strip()
        bid = (batch_id or "").strip()
        reason = (audit_reason or "").strip()
        if not rid or not bid or not reason:
            raise ValueError("Explicit --run-id, --batch-id, and --audit-reason are all required")
        rows = self.db.execute(
            "SELECT id, day, action, payload, response, run_id, batch_id, COALESCE(replay_blocked,0), "
            "terminal_status, isolation_reason, isolated_at, closed_audit_reason, closed_at "
            "FROM batches WHERE run_id=? AND batch_id=? ORDER BY id",
            (rid, bid),
        ).fetchall()
        if not rows:
            raise RuntimeError(f"Batch not found in SQLite journal for run_id={rid!r}, batch_id={bid!r}")
        if len(rows) > 1:
            raise RuntimeError(f"Ambiguous multiple batch rows matched run_id={rid!r}, batch_id={bid!r}")
        (
            batch_pk, day, action, raw_payload, response, row_rid, row_bid,
            replay_blocked, term_status, iso_reason, iso_at, closed_reason, closed_at,
        ) = rows[0]
        if action != "ingest":
            raise RuntimeError(f"Only ingest batches can be closed via isolation audit (got action={action!r})")

        if closed_at is not None and response is not None and term_status in ("completed", "failed"):
            jobs, item_urls = parse_and_match_batch_items(
                self.db,
                batch_pk=batch_pk, day=day, action=action, raw_payload=raw_payload,
                run_id=row_rid, batch_id=row_bid, require_isolated=False,
            )
            return {
                "already_closed": True,
                "batch_pk": batch_pk,
                "day": day,
                "run_id": rid,
                "batch_id": bid,
                "terminal_status": term_status,
                "response": json.loads(response),
                "isolation_reason": iso_reason,
                "isolated_at": iso_at,
                "closed_audit_reason": closed_reason,
                "closed_at": closed_at,
                "jobs": jobs,
                "item_urls": item_urls,
            }

        if term_status != ISOLATED_PENDING_STATUS or response is not None or replay_blocked != 1:
            raise RuntimeError(
                f"Batch {rid}/{bid} is not in isolated_pending state (terminal_status={term_status!r})"
            )
        if not (iso_reason or "").strip() or not (iso_at or "").strip():
            raise RuntimeError("Isolated batch is missing original isolation audit metadata")
        jobs, item_urls = parse_and_match_batch_items(
            self.db,
            batch_pk=batch_pk, day=day, action=action, raw_payload=raw_payload,
            run_id=row_rid, batch_id=row_bid, require_isolated=True,
        )
        return {
            "already_closed": False,
            "batch_pk": batch_pk,
            "day": day,
            "run_id": rid,
            "batch_id": bid,
            "audit_reason": reason,
            "isolation_reason": iso_reason,
            "isolated_at": iso_at,
            "jobs": jobs,
            "item_urls": item_urls,
        }

    def commit_isolated_closure(
        self,
        *,
        batch_pk: int,
        day: str,
        run_id: str,
        batch_id: str,
        terminal_status: str,
        response_body: dict[str, Any],
        closed_audit_reason: str,
        expected_urls: list[str],
    ) -> dict[str, Any]:
        """Atomically close a verified isolated_pending batch in SQLite, preserving isolation audit trail."""
        if terminal_status not in ("completed", "failed"):
            raise ValueError(f"Invalid closure terminal_status: {terminal_status!r}")
        reason = closed_audit_reason.strip()
        closed_at = datetime.now(timezone.utc).isoformat()
        if self.db.in_transaction:
            raise RuntimeError("Unexpected uncommitted SQLite transaction before isolated closure commit")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT action, payload, response, run_id, batch_id, terminal_status, isolation_reason, isolated_at "
                "FROM batches WHERE id=? AND day=?",
                (batch_pk, day),
            ).fetchone()
            if not row:
                raise RuntimeError("Target batch disappeared before closure commit")
            action, raw_payload, response, row_rid, row_bid, term_status, iso_reason, iso_at = row
            if (
                action != "ingest"
                or response is not None
                or term_status != ISOLATED_PENDING_STATUS
                or row_rid != run_id
                or row_bid != batch_id
            ):
                raise RuntimeError("Target isolated batch state changed concurrently before closure commit")
            _, item_urls = parse_and_match_batch_items(
                self.db,
                batch_pk=batch_pk, day=day, action=action, raw_payload=raw_payload,
                run_id=row_rid, batch_id=row_bid, require_isolated=True,
            )
            if set(item_urls) != set(expected_urls) or len(item_urls) != len(expected_urls):
                raise RuntimeError("Batch items changed concurrently before closure commit")

            replay_blocked_val = 1 if terminal_status == "failed" else 0
            b_res = self.db.execute(
                "UPDATE batches SET response=?, terminal_status=?, replay_blocked=?, "
                "closed_audit_reason=?, closed_at=? "
                "WHERE id=? AND response IS NULL AND terminal_status=?",
                (json.dumps(response_body), terminal_status, replay_blocked_val, reason, closed_at, batch_pk, ISOLATED_PENDING_STATUS),
            )
            if b_res.rowcount != 1:
                raise RuntimeError("Failed to close isolated batch cleanly")
            i_res = self.db.execute(
                "UPDATE items SET isolated=0 WHERE batch=? AND day=? AND COALESCE(isolated,0)=1",
                (batch_pk, day),
            )
            if i_res.rowcount != len(expected_urls):
                raise RuntimeError("Failed to clear isolated flag on all closed batch items")

            # Atomically synchronize runs.failed_count and runs.isolated_count
            failed_rows = self.db.execute(
                "SELECT response FROM batches WHERE day=? AND action='ingest' AND response IS NOT NULL AND terminal_status='failed'",
                (day,),
            ).fetchall()
            failed_total = sum(int(json.loads(r[0]).get("failed", 0)) for r in failed_rows)
            remaining_iso_items = self.db.execute(
                "SELECT COUNT(*) FROM items WHERE day=? AND COALESCE(isolated,0)=1",
                (day,),
            ).fetchone()[0]
            self.db.execute(
                "UPDATE runs SET failed_count=?, isolated_count=? WHERE day=?",
                (failed_total, remaining_iso_items, day),
            )
        return {
            "batch_pk": batch_pk,
            "day": day,
            "run_id": run_id,
            "batch_id": batch_id,
            "terminal_status": terminal_status,
            "closed_items": len(expected_urls),
            "isolation_reason": iso_reason,
            "isolated_at": iso_at,
            "closed_audit_reason": reason,
            "closed_at": closed_at,
        }
