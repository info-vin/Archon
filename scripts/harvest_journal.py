"""One active crawl per SQLite file, serialized by the Pi runner's flock."""

import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


class HarvestJournal:
    def __init__(self, path: Path):
        # The awaited crawler thread and the event loop use this handle sequentially.
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY, config TEXT NOT NULL, finished INTEGER DEFAULT 0, run_id TEXT, failed_count INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS pages(day TEXT, keyword TEXT, page INTEGER, listing TEXT,
                done INTEGER DEFAULT 0, error TEXT, PRIMARY KEY(day, keyword, page));
            CREATE TABLE IF NOT EXISTS items(day TEXT, url TEXT, detail TEXT NOT NULL, batch INTEGER,
                PRIMARY KEY(day,url));
            CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, day TEXT, action TEXT NOT NULL, payload TEXT NOT NULL,
                response TEXT, run_id TEXT, batch_id TEXT, retry_count INTEGER DEFAULT 0, replay_blocked INTEGER DEFAULT 0, terminal_status TEXT);
        """)
        for table, col_def in (
            ("runs", "run_id TEXT"),
            ("runs", "failed_count INTEGER DEFAULT 0"),
            ("batches", "run_id TEXT"),
            ("batches", "batch_id TEXT"),
            ("batches", "retry_count INTEGER DEFAULT 0"),
            ("batches", "replay_blocked INTEGER DEFAULT 0"),
            ("batches", "terminal_status TEXT"),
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

    def begin(self, config) -> bool:
        self.day, key, self.run_id = self.validate_config(config)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO runs(day,config,run_id) VALUES(?,?,?)",
                (self.day, key, self.run_id),
            )
            self.db.execute("UPDATE runs SET run_id=COALESCE(run_id, ?) WHERE day=?", (self.run_id, self.day))
        if self.db.execute("SELECT 1 FROM batches WHERE response IS NULL").fetchone():
            raise RuntimeError("POST outcome unknown; reconcile pending batch before resuming")
        return not self.db.execute("SELECT finished FROM runs WHERE day=?", (self.day,)).fetchone()[0]

    def page(self, keyword, page):
        self.key = (self.day, keyword, page)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO pages(day,keyword,page) VALUES(?,?,?)", self.key)
        return self.db.execute("SELECT done FROM pages WHERE day=? AND keyword=? AND page=?", self.key).fetchone()[0]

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
        known = {r[0] for r in self.db.execute("SELECT url FROM items WHERE day=?", (self.day,))}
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
            for detail, batch in self.db.execute(
                "SELECT detail,batch FROM items WHERE day=? ORDER BY rowid", (self.day,)
            )
            if not unsent or batch is None
        ]

    def sending(self, payload, action="ingest"):
        with self.db:
            batch = self.db.execute(
                "INSERT INTO batches(day,action,payload,run_id,batch_id) VALUES(?,?,?,?,?)",
                (
                    self.day,
                    action,
                    json.dumps(payload),
                    payload.get("run_id") if isinstance(payload, dict) else None,
                    payload.get("batch_id") if isinstance(payload, dict) else None,
                ),
            ).lastrowid
            for job in payload.get("jobs", []):
                row = self.db.execute(
                    "UPDATE items SET batch=? WHERE day=? AND url=? AND batch IS NULL", (batch, self.day, job["url"])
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

    def unresolved_batches(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, day, action, payload, run_id, batch_id, COALESCE(retry_count, 0), COALESCE(replay_blocked, 0) "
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
        ]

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

    def finish(self, *, failed_count: int = 0):
        with self.db:
            self.db.execute(
                "UPDATE runs SET finished=1, failed_count=? WHERE day=?",
                (int(failed_count), self.day),
            )


def inspect_journal(path: Path) -> dict:
    """Read an existing journal without creating files or exposing collected job content."""
    db = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        run_cols = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
        batch_cols = {r[1] for r in db.execute("PRAGMA table_info(batches)")}
        run_select = "day,finished,run_id,COALESCE(failed_count,0) AS failed_count" if "failed_count" in run_cols else "day,finished,run_id,0 AS failed_count" if "run_id" in run_cols else "day,finished"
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
        return {
            "runs": [dict(r) for r in db.execute(f"SELECT {run_select} FROM runs ORDER BY day")],
            "unfinished_pages": [
                dict(r)
                for r in db.execute(
                    "SELECT day,keyword,page,error,listing IS NOT NULL AS listing_saved FROM pages WHERE done=0"
                )
            ],
            "items": [
                dict(r)
                for r in db.execute("""
                SELECT i.day, i.url, i.batch, CASE WHEN i.batch IS NULL THEN 'pending'
                WHEN b.response IS NULL THEN 'unknown' ELSE 'batch_response' END AS state
                FROM items i LEFT JOIN batches b ON b.id=i.batch ORDER BY i.day,i.rowid
            """)
            ],
            "unresolved_posts": [
                dict(r) for r in db.execute(f"SELECT {batch_select} FROM batches WHERE response IS NULL ORDER BY id")
            ],
            "failed_batches": failed_batches,
        }
    finally:
        db.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Inspect Pi harvest progress without sending requests")
    parser.add_argument("path", type=Path)
    print(json.dumps(inspect_journal(parser.parse_args().path), ensure_ascii=False, indent=2))
