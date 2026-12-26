"""One active crawl per SQLite file, serialized by the Pi runner's flock."""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ISOLATED_PENDING_STATUS = "isolated_pending"


def _try_reuse_inherited_lock(lock_path: Path) -> bool:
    """Validate and verify flock on an inherited HARVESTER_LOCK_FD without wrapping yield in try/except."""
    env_fd = os.getenv("HARVESTER_LOCK_FD")
    if not (env_fd and env_fd.isdigit()):
        return False
    inherited_fd = int(env_fd)
    try:
        fd_stat = os.fstat(inherited_fd)
        path_stat = os.lstat(lock_path)
        if (fd_stat.st_dev, fd_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
            return False
        fcntl.flock(inherited_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextmanager
def harvester_lock(state_dir: Path) -> Iterator[None]:
    """Acquire non-blocking exclusive flock on harvester.lock (or reuse validated inherited fd)."""
    if state_dir.is_symlink() or not state_dir.is_dir():
        raise RuntimeError(f"Unsafe or unavailable harvester storage: {state_dir}")
    journal_path = state_dir / "harvest.sqlite3"
    if journal_path.is_symlink():
        raise RuntimeError(f"Unsafe symlink journal path: {journal_path}")
    lock_path = state_dir / "harvester.lock"
    if lock_path.is_symlink():
        raise RuntimeError(f"Unsafe symlink lock path: {lock_path}")

    if _try_reuse_inherited_lock(lock_path):
        yield
        return

    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f"Another harvest or maintenance command is running ({lock_path})") from exc
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


class HarvestJournal:
    def __init__(self, path: Path):
        # The awaited crawler thread and the event loop use this handle sequentially.
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY, config TEXT NOT NULL, finished INTEGER DEFAULT 0, run_id TEXT, failed_count INTEGER DEFAULT 0, isolated_count INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS pages(day TEXT, keyword TEXT, page INTEGER, listing TEXT,
                done INTEGER DEFAULT 0, error TEXT, PRIMARY KEY(day, keyword, page));
            CREATE TABLE IF NOT EXISTS items(day TEXT, url TEXT, detail TEXT NOT NULL, batch INTEGER, isolated INTEGER DEFAULT 0,
                PRIMARY KEY(day,url));
            CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, day TEXT, action TEXT NOT NULL, payload TEXT NOT NULL,
                response TEXT, run_id TEXT, batch_id TEXT, retry_count INTEGER DEFAULT 0, replay_blocked INTEGER DEFAULT 0,
                terminal_status TEXT, isolation_reason TEXT, isolated_at TEXT, closed_audit_reason TEXT, closed_at TEXT);
        """)
        for table, col_def in (
            ("runs", "run_id TEXT"),
            ("runs", "failed_count INTEGER DEFAULT 0"),
            ("runs", "isolated_count INTEGER DEFAULT 0"),
            ("items", "isolated INTEGER DEFAULT 0"),
            ("batches", "run_id TEXT"),
            ("batches", "batch_id TEXT"),
            ("batches", "retry_count INTEGER DEFAULT 0"),
            ("batches", "replay_blocked INTEGER DEFAULT 0"),
            ("batches", "terminal_status TEXT"),
            ("batches", "isolation_reason TEXT"),
            ("batches", "isolated_at TEXT"),
            ("batches", "closed_audit_reason TEXT"),
            ("batches", "closed_at TEXT"),
        ):
            col_name = col_def.split()[0]
            cols = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            if col_name not in cols:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col_def}")

    def validate_config(self, config) -> tuple[str, str, str]:
        today = datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
        key = json.dumps(
            [
                config.api_url,
                config.keywords,
                config.area_codes,
                config.limit,
                config.max_pages,
                config.max_total,
                config.batch_size,
            ]
        )
        row = self.db.execute("SELECT day, config, run_id FROM runs WHERE finished=0").fetchone()
        if row and row[1] != key:
            raise RuntimeError("Pending harvest has a different source or destination configuration")
        day = row[0] if row else today
        run_id = (row[2] if row and row[2] else None) or f"run-{day}-{uuid.uuid4()}"
        return day, key, run_id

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

    def has_unfinished_pages(self, *, day: str | None = None) -> bool:
        target_day = day if day is not None else self.day
        return (
            self.db.execute("SELECT 1 FROM pages WHERE day=? AND done=0", (target_day,)).fetchone()
            is not None
        )

    def has_any_batch(self, action: str, *, day: str | None = None) -> bool:
        target_day = day if day is not None else self.day
        return (
            self.db.execute("SELECT 1 FROM batches WHERE day=? AND action=?", (target_day, action)).fetchone()
            is not None
        )

    def is_run_finished(self, run_id: str) -> bool:
        row = self.db.execute("SELECT finished FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return bool(row and row[0])

    def get_batch_by_action(self, action: str, *, day: str | None = None) -> dict[str, Any] | None:
        target_day = day if day is not None else self.day
        row = self.db.execute(
            "SELECT id, day, action, payload, response, run_id, batch_id, COALESCE(retry_count,0), "
            "COALESCE(replay_blocked,0), terminal_status "
            "FROM batches WHERE day=? AND action=? ORDER BY id LIMIT 1",
            (target_day, action),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "day": row[1],
            "action": row[2],
            "payload": json.loads(row[3]),
            "response": json.loads(row[4]) if row[4] is not None else None,
            "run_id": row[5],
            "batch_id": row[6],
            "retry_count": row[7],
            "replay_blocked": bool(row[8]),
            "terminal_status": row[9],
        }

    def isolated_item_count(self, *, day: str | None = None) -> int:
        target_day = day if day is not None else self.day
        return int(
            self.db.execute(
                "SELECT COUNT(*) FROM items WHERE day=? AND COALESCE(isolated,0)=1",
                (target_day,),
            ).fetchone()[0]
        )

    def day_item_count(self, *, day: str | None = None) -> int:
        target_day = day if day is not None else self.day
        return int(
            self.db.execute("SELECT COUNT(*) FROM items WHERE day=?", (target_day,)).fetchone()[0]
        )

    def has_unsent_items(self, *, day: str | None = None) -> bool:
        target_day = day if day is not None else self.day
        return (
            self.db.execute(
                "SELECT 1 FROM items WHERE day=? AND batch IS NULL AND COALESCE(isolated,0)=0 LIMIT 1",
                (target_day,),
            ).fetchone()
            is not None
        )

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

    def begin(self, config) -> bool:
        self.day, key, self.run_id = self.validate_config(config)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO runs(day,config,run_id) VALUES(?,?,?)",
                (self.day, key, self.run_id),
            )
            self.db.execute("UPDATE runs SET run_id=COALESCE(run_id, ?) WHERE day=?", (self.run_id, self.day))
        if self.unresolved_batches():
            raise RuntimeError("POST outcome unknown; reconcile pending batch before resuming")
        return not self.db.execute("SELECT finished FROM runs WHERE day=?", (self.day,)).fetchone()[0]

    def page(self, keyword, page):
        self.key = (self.day, keyword, page)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO pages(day,keyword,page) VALUES(?,?,?)", self.key)
        return self.db.execute("SELECT done FROM pages WHERE day=? AND keyword=? AND page=?", self.key).fetchone()[0]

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

    def listing(self, fetch):
        from src.server.services.crawling.clients.job104_client import JobData

        row = self.db.execute("SELECT listing FROM pages WHERE day=? AND keyword=? AND page=?", self.key).fetchone()
        if row[0] is None:
            jobs = fetch()
            if any(not j.url or not j.real_id for j in jobs):
                raise ValueError("Invalid 104 job identity")
            with self.db:
                self.db.execute(
                    "UPDATE pages SET listing=? WHERE day=? AND keyword=? AND page=?",
                    (json.dumps([j.model_dump(mode="json") for j in jobs]), *self.key),
                )
        else:
            jobs = [JobData.model_validate(j) for j in json.loads(row[0])]
        known = {r[0] for r in self.db.execute("SELECT url FROM items WHERE day=?", (self.day,))} | self.isolated_urls()
        pending = {}
        for job in jobs:
            if job.url not in known:
                pending.setdefault(job.url, job)
        return list(pending.values())

    def save(self, job):
        from src.server.services.crawling.clients.job104_client import JobData

        job.keyword = self.key[1]
        detail = JobData.model_validate(job.model_dump()).model_dump_json()
        with self.db:
            self.db.execute(
                "INSERT INTO items(day,url,detail) VALUES(?,?,?) ON CONFLICT(day,url) DO NOTHING",
                (self.day, job.url, detail),
            )

    def mark(self, error=None):
        with self.db:
            self.db.execute(
                "UPDATE pages SET done=?,error=? WHERE day=? AND keyword=? AND page=?",
                (error is None, error, *self.key),
            )

    def jobs(self, *, unsent=False):
        from src.server.services.crawling.clients.job104_client import JobData

        return [
            JobData.model_validate_json(detail)
            for detail, batch, isolated in self.db.execute(
                "SELECT detail,batch,COALESCE(isolated,0) FROM items WHERE day=? ORDER BY rowid", (self.day,)
            )
            if not isolated and (not unsent or batch is None)
        ]

    def sending(self, payload, action="ingest"):
        historical = (
            self._historical_ingest_urls(day=self.day, run_id=getattr(self, "run_id", None))
            if action == "ingest" and isinstance(payload, dict) and payload.get("jobs")
            else set()
        )
        with self.db:
            batch = self.db.execute(
                "INSERT INTO batches(day,action,payload,run_id,batch_id,replay_blocked) VALUES(?,?,?,?,?,?)",
                (
                    self.day,
                    action,
                    json.dumps(payload),
                    payload.get("run_id") if isinstance(payload, dict) else None,
                    payload.get("batch_id") if isinstance(payload, dict) else None,
                    1 if action == "trigger-downstream" else 0,
                ),
            ).lastrowid
            for job in payload.get("jobs", []):
                job_url = str(job.get("url") or "").strip()
                if job_url in historical:
                    raise RuntimeError(f"Refusing to re-send URL already present in historical batch: {job_url}")
                row = self.db.execute(
                    "UPDATE items SET batch=? WHERE day=? AND url=? AND batch IS NULL AND COALESCE(isolated,0)=0",
                    (batch, self.day, job["url"]),
                )
                if row.rowcount != 1:
                    raise RuntimeError("Ingest item missing or already assigned")
        return batch

    def received(self, batch, body):
        with self.db:
            self.db.execute(
                "UPDATE batches SET response=?, terminal_status='completed' WHERE id=?",
                (json.dumps(body), batch),
            )

    def received_failed(self, batch, body):
        with self.db:
            self.db.execute(
                "UPDATE batches SET response=?, terminal_status='failed', replay_blocked=1 WHERE id=?",
                (json.dumps(body), batch),
            )

    def _parse_and_match_batch_items(
        self,
        *,
        batch_pk: int,
        day: str,
        action: str,
        raw_payload: str,
        run_id: str | None,
        batch_id: str | None,
        require_isolated: bool | None = None,
    ) -> tuple[list[dict[str, Any]], list[str]]:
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

        item_rows = self.db.execute(
            "SELECT url, detail, COALESCE(isolated, 0) FROM items WHERE batch=? AND day=? ORDER BY rowid",
            (batch_pk, day),
        ).fetchall()
        total_for_batch = self.db.execute(
            "SELECT COUNT(*) FROM items WHERE batch=?", (batch_pk,)
        ).fetchone()[0]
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

    def _is_valid_isolated_row(self, row: tuple[Any, ...]) -> bool:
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
            self._parse_and_match_batch_items(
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
        jobs, item_urls = self._parse_and_match_batch_items(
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
            _, item_urls = self._parse_and_match_batch_items(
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
            jobs, item_urls = self._parse_and_match_batch_items(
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
        jobs, item_urls = self._parse_and_match_batch_items(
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
            _, item_urls = self._parse_and_match_batch_items(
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

    def record_downstream_receipt(self, payload: dict[str, Any], body: dict[str, Any]) -> None:
        """Record a server-verified completed trigger-downstream receipt locally without issuing a duplicate POST."""
        if self.has_any_batch("trigger-downstream"):
            return
        with self.db:
            self.db.execute(
                "INSERT INTO batches(day,action,payload,response,run_id,batch_id,terminal_status) VALUES(?,?,?,?,?,?,?)",
                (
                    self.day,
                    "trigger-downstream",
                    json.dumps(payload),
                    json.dumps(body),
                    payload.get("run_id") if isinstance(payload, dict) else self.run_id,
                    None,
                    "completed",
                ),
            )

    def unresolved_batches(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, day, action, payload, run_id, batch_id, COALESCE(retry_count, 0), "
            "COALESCE(replay_blocked, 0), terminal_status, isolation_reason, isolated_at "
            "FROM batches WHERE response IS NULL ORDER BY id"
        ).fetchall()
        return [
            {
                "id": r[0],
                "day": r[1],
                "action": r[2],
                "payload": json.loads(r[3]),
                "run_id": r[4],
                "batch_id": r[5],
                "retry_count": r[6],
                "replay_blocked": bool(r[7]),
            }
            for r in rows
            if not self._is_valid_isolated_row(r)
        ]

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
            if not self._is_valid_isolated_row(raw_iso):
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

    def mark_replay_blocked(self, batch_pk: int) -> None:
        with self.db:
            self.db.execute("UPDATE batches SET replay_blocked=1 WHERE id=?", (batch_pk,))

    def increment_retry(self, batch_pk: int) -> int:
        with self.db:
            self.db.execute("UPDATE batches SET retry_count=COALESCE(retry_count, 0) + 1 WHERE id=?", (batch_pk,))
        return self.db.execute("SELECT retry_count FROM batches WHERE id=?", (batch_pk,)).fetchone()[0]

    def totals(self):
        rows = self.db.execute(
            "SELECT response FROM batches WHERE day=? AND action='ingest' AND response IS NOT NULL", (self.day,)
        )
        responses = [json.loads(row[0]) for row in rows]
        return {key: sum(int(body.get(key, 0)) for body in responses) for key in ("received", "saved")}

    def failure_summary(self):
        rows = self.db.execute(
            "SELECT id, batch_id, response FROM batches "
            "WHERE day=? AND action='ingest' AND response IS NOT NULL AND terminal_status='failed' ORDER BY id",
            (self.day,),
        ).fetchall()
        total_failed = 0
        failed_items = []
        for _, bid, raw in rows:
            body = json.loads(raw)
            total_failed += int(body.get("failed", 0))
            for item in body.get("failed_items") or []:
                if isinstance(item, dict):
                    failed_items.append({"batch_id": bid, **item})
        return {"failed": total_failed, "failed_batches": len(rows), "failed_items": failed_items}

    def acknowledged(self, action):
        return (
            self.db.execute(
                "SELECT 1 FROM batches WHERE day=? AND action=? AND response IS NOT NULL", (self.day, action)
            ).fetchone()
            is not None
        )

    def finish(self, *, failed_count: int = 0, isolated_count: int = 0):
        with self.db:
            self.db.execute(
                "UPDATE runs SET finished=1, failed_count=?, isolated_count=? WHERE day=?",
                (int(failed_count), int(isolated_count), self.day),
            )


def inspect_journal(path: Path) -> dict:
    """Read an existing journal without creating files or exposing collected job content."""
    db = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        run_cols = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
        item_cols = {r[1] for r in db.execute("PRAGMA table_info(items)")}
        batch_cols = {r[1] for r in db.execute("PRAGMA table_info(batches)")}
        run_fields = ["day", "finished"]
        if "run_id" in run_cols:
            run_fields.append("run_id")
        run_fields.append("COALESCE(failed_count,0) AS failed_count" if "failed_count" in run_cols else "0 AS failed_count")
        run_fields.append(
            "COALESCE(isolated_count,0) AS isolated_count" if "isolated_count" in run_cols else "0 AS isolated_count"
        )
        run_select = ",".join(run_fields)

        batch_select = (
            "day,id,action,run_id,batch_id,COALESCE(replay_blocked,0) AS replay_blocked"
            if {"run_id", "batch_id", "replay_blocked"} <= batch_cols
            else "day,id,action"
        )
        failed_batches = (
            [
                dict(r)
                for r in db.execute(
                    "SELECT day,id,action,run_id,batch_id,response FROM batches WHERE terminal_status='failed' ORDER BY id"
                )
            ]
            if "terminal_status" in batch_cols
            else []
        )

        has_isolation_cols = {"terminal_status", "isolation_reason", "isolated_at"} <= batch_cols
        isolated_pending_batches = []
        if has_isolation_cols:
            for r in db.execute(
                "SELECT day,id,action,run_id,batch_id,COALESCE(replay_blocked,0) AS replay_blocked,"
                "terminal_status,isolation_reason,isolated_at,payload "
                "FROM batches WHERE terminal_status=? ORDER BY id",
                (ISOLATED_PENDING_STATUS,),
            ):
                row_d = dict(r)
                raw_payload = row_d.pop("payload", "{}")
                try:
                    jobs = json.loads(raw_payload).get("jobs", [])
                    item_count = len(jobs) if isinstance(jobs, list) else 0
                except ValueError:
                    item_count = 0
                row_d["item_count"] = item_count
                row_d["response"] = None
                row_d["usage_confirmed"] = False
                isolated_pending_batches.append(row_d)

        iso_item_expr = "COALESCE(i.isolated,0)=1" if "isolated" in item_cols else "0"
        iso_batch_expr = (
            f"b.terminal_status='{ISOLATED_PENDING_STATUS}'" if "terminal_status" in batch_cols else "0"
        )
        item_state_sql = f"""
            SELECT i.day, i.url, i.batch, CASE
                WHEN {iso_item_expr} OR ({iso_batch_expr}) THEN 'isolated_pending'
                WHEN i.batch IS NULL THEN 'pending'
                WHEN b.response IS NULL THEN 'unknown'
                ELSE 'batch_response'
            END AS state
            FROM items i LEFT JOIN batches b ON b.id=i.batch ORDER BY i.day,i.rowid
        """
        items_list = [dict(r) for r in db.execute(item_state_sql)]

        if "terminal_status" in batch_cols:
            unresolved_posts = [
                dict(r)
                for r in db.execute(
                    f"SELECT {batch_select} FROM batches "
                    f"WHERE response IS NULL AND COALESCE(terminal_status,'') != ? ORDER BY id",
                    (ISOLATED_PENDING_STATUS,),
                )
            ]
        else:
            unresolved_posts = [
                dict(r) for r in db.execute(f"SELECT {batch_select} FROM batches WHERE response IS NULL ORDER BY id")
            ]

        closed_isolated_batches = []
        if {"closed_audit_reason", "closed_at", "isolation_reason", "isolated_at"} <= batch_cols:
            for r in db.execute(
                "SELECT day,id,action,run_id,batch_id,terminal_status,isolation_reason,isolated_at,closed_audit_reason,closed_at,response "
                "FROM batches WHERE closed_at IS NOT NULL ORDER BY id"
            ):
                row_d = dict(r)
                closed_isolated_batches.append(row_d)

        completed_rows = db.execute(
            "SELECT response, COALESCE(terminal_status,'completed') FROM batches WHERE action='ingest' AND response IS NOT NULL"
        ).fetchall()
        completed_responses = [json.loads(r[0]) for r in completed_rows]
        summary = {
            "completed_batches": sum(1 for _, ts in completed_rows if ts != "failed"),
            "received_leads": sum(int(body.get("received", 0)) for body in completed_responses),
            "saved_leads": sum(int(body.get("saved", 0)) for body in completed_responses),
            "failed_batches": len(failed_batches),
            "failed_items": sum(int(json.loads(b["response"]).get("failed", 0)) for b in failed_batches if b.get("response")),
            "isolated_pending_batches": len(isolated_pending_batches),
            "isolated_pending_items": sum(b["item_count"] for b in isolated_pending_batches),
            "closed_isolated_batches": len(closed_isolated_batches),
            "unresolved_batches": len(unresolved_posts),
            "unsent_items": sum(1 for it in items_list if it["state"] == "pending"),
        }
        return {
            "runs": [dict(r) for r in db.execute(f"SELECT {run_select} FROM runs ORDER BY day")],
            "unfinished_pages": [
                dict(r)
                for r in db.execute(
                    "SELECT day,keyword,page,error,listing IS NOT NULL AS listing_saved FROM pages WHERE done=0"
                )
            ],
            "items": items_list,
            "unresolved_posts": unresolved_posts,
            "failed_batches": failed_batches,
            "isolated_pending_batches": isolated_pending_batches,
            "closed_isolated_batches": closed_isolated_batches,
            "summary": summary,
        }
    finally:
        db.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Inspect Pi harvest progress without sending requests")
    parser.add_argument("path", type=Path)
    print(json.dumps(inspect_journal(parser.parse_args().path), ensure_ascii=False, indent=2))
