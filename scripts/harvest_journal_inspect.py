"""Read-only SQLite inspector for the Pi/Mini harvest journal."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS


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
                closed_isolated_batches.append(dict(r))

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
