"""One active crawl per SQLite file, serialized by the Pi runner's flock."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.harvest_journal_closure import HarvestJournalClosureMixin  # noqa: E402
from scripts.harvest_journal_isolation import (  # noqa: E402
    HarvestJournalIsolationMixin,
    is_valid_isolated_row,
)
from scripts.harvest_journal_lock import init_journal_db  # noqa: E402


class HarvestJournal(HarvestJournalIsolationMixin, HarvestJournalClosureMixin):
    """Durable SQLite journal for crawl progress, batch outbox receipts, and isolation."""

    def __init__(self, path: Path):
        self.db = init_journal_db(path)
        self.deadline: datetime | None = None

    def check_deadline(self) -> None:
        """Stop before new work while preserving responses to requests already sent."""
        if self.deadline is not None and datetime.now(UTC) >= self.deadline:
            raise TimeoutError(f"Harvest cutoff reached at {self.deadline.isoformat()}")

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

    def listing(self, fetch):
        self.check_deadline()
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
        self.check_deadline()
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
            day_row = self.db.execute("SELECT day FROM batches WHERE id=?", (batch,)).fetchone()
            if day_row and day_row[0]:
                target_day = day_row[0]
                failed_rows = self.db.execute(
                    "SELECT response FROM batches "
                    "WHERE day=? AND action='ingest' AND response IS NOT NULL AND terminal_status='failed'",
                    (target_day,),
                ).fetchall()
                failed_total = sum(int(json.loads(r[0]).get("failed", 0)) for r in failed_rows)
                self.db.execute("UPDATE runs SET failed_count=? WHERE day=?", (failed_total, target_day))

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
            if not is_valid_isolated_row(self.db, r)
        ]

    def mark_replay_blocked(self, batch_pk: int) -> None:
        with self.db:
            self.db.execute("UPDATE batches SET replay_blocked=1 WHERE id=?", (batch_pk,))

    def increment_retry(self, batch_pk: int) -> int:
        self.check_deadline()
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


if __name__ == "__main__":
    import argparse

    from scripts.harvest_journal_inspect import inspect_journal

    parser = argparse.ArgumentParser(description="Inspect Pi harvest progress without sending requests")
    parser.add_argument("path", type=Path)
    print(json.dumps(inspect_journal(parser.parse_args().path), ensure_ascii=False, indent=2))
