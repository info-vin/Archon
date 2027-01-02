#!/usr/bin/env python3
"""Read-only inspector & manual SQL generator for reconciling legacy pending lead batches and ROI.

Does NOT execute mutations against production Supabase or send replay requests.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYTHON_DIR = _REPO_ROOT / "python"
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.harvest_journal_inspect import inspect_journal  # noqa: E402
from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS  # noqa: E402
from scripts.reconcile_lead_run_sql import generate_reconciliation_sql  # noqa: E402, F401
from src.server.services.lead_receipt_audit import compute_verifiable_roi  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402


def extract_unresolved_batch_details(journal_path: Path) -> list[dict[str, Any]]:
    """Read unresolved and isolated-pending POST batches, payload hashes, and item URLs from SQLite in read-only mode."""
    summary = inspect_journal(journal_path)
    db = sqlite3.connect(journal_path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        batch_cols = {r[1] for r in db.execute("PRAGMA table_info(batches)")}
        extra_cols = [
            col if col in batch_cols else f"NULL AS {col}"
            for col in ("terminal_status", "isolation_reason", "isolated_at", "closed_audit_reason", "closed_at")
        ]
        select_cols = "id, day, action, payload, run_id, batch_id, replay_blocked, " + ", ".join(extra_cols)
        candidate_ids = sorted(
            {
                post["id"]
                for post in (
                    list(summary.get("unresolved_posts", []))
                    + list(summary.get("isolated_pending_batches", []))
                )
            }
        )
        details: list[dict[str, Any]] = []
        for bid_pk in candidate_ids:
            row = db.execute(f"SELECT {select_cols} FROM batches WHERE id=?", (bid_pk,)).fetchone()
            if not row:
                continue
            payload = json.loads(row["payload"])
            jobs = payload.get("jobs", []) if isinstance(payload, dict) else []
            urls = [str(j.get("url")) for j in jobs if isinstance(j, dict) and j.get("url")]
            payload_hash = compute_payload_hash(jobs) if row["action"] == "ingest" else None
            details.append(
                {
                    "sqlite_batch_pk": row["id"],
                    "day": row["day"],
                    "action": row["action"],
                    "run_id": row["run_id"],
                    "batch_id": row["batch_id"],
                    "payload_hash": payload_hash,
                    "replay_blocked": bool(row["replay_blocked"]),
                    "terminal_status": row["terminal_status"],
                    "isolated_pending": row["terminal_status"] == ISOLATED_PENDING_STATUS,
                    "isolation_reason": row["isolation_reason"],
                    "isolated_at": row["isolated_at"],
                    "item_count": len(jobs),
                    "urls": urls,
                }
            )
        return details
    finally:
        db.close()


def select_target_ingest_batch(
    unresolved_batches: list[dict[str, Any]],
    *,
    run_id: str | None = None,
    batch_id: str | None = None,
) -> dict[str, Any] | None:
    """Select the exact unresolved ingest batch; fail fast on ambiguity instead of guessing [0]."""
    ingest_batches = [b for b in unresolved_batches if b.get("action") == "ingest"]
    if run_id is not None:
        ingest_batches = [b for b in ingest_batches if b.get("run_id") == run_id]
    if batch_id is not None:
        ingest_batches = [b for b in ingest_batches if b.get("batch_id") == batch_id]
    if not ingest_batches:
        return None
    if len(ingest_batches) > 1:
        ids = [f"{b.get('run_id')}/{b.get('batch_id')}" for b in ingest_batches]
        raise ValueError(f"Multiple unresolved ingest batches found; specify --batch-id explicitly: {ids}")
    return ingest_batches[0]


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect pending lead journal and generate safe reconciliation SQL / ROI.")
    parser.add_argument("--journal", type=Path, help="Path to harvest.sqlite3 (opened strictly read-only)")
    parser.add_argument("--run-id", type=str, help="Run ID for SQL generation")
    parser.add_argument("--batch-id", type=str, help="Batch ID for SQL generation")
    parser.add_argument("--payload-hash", type=str, help="Expected payload_hash (auto-computed from SQLite when --journal is used)")
    parser.add_argument("--window-start", type=str, help="Explicit UTC start ISO for legacy uncorrelated usage query")
    parser.add_argument("--window-end", type=str, help="Explicit UTC end ISO for legacy uncorrelated usage query")
    parser.add_argument("--confirm-manual-audit", action="store_true", help="Explicitly confirm human audit before emitting UPDATE SQL")
    parser.add_argument("--confirm-usage", action="store_true", help="Explicitly confirm all token/API charges are accounted for")
    parser.add_argument("--confirm-saved", type=int, default=None)
    parser.add_argument("--confirm-rejected", type=int, default=None)
    parser.add_argument("--confirm-skipped", type=int, default=0)
    parser.add_argument("--confirm-failed", type=int, default=None)
    parser.add_argument("--failed-url", action="append", default=[])
    parser.add_argument("--failed-stage", type=str, default=None)
    parser.add_argument("--failed-error-code", type=str, default=None)
    parser.add_argument("--item-audits-json", type=Path, default=None, help="JSON file containing verified per-item audit list")
    parser.add_argument("--model-usage-json", type=Path, default=None, help="JSON file containing verified model_usage summary")
    parser.add_argument("--token-cost-usd", type=float, default=None)
    parser.add_argument("--dev-deploy-hours", type=float, default=None)
    parser.add_argument("--maintenance-hours", type=float, default=None)
    parser.add_argument("--hourly-rate-usd", type=float, default=None)
    parser.add_argument("--infra-cost-usd", type=float, default=None)
    parser.add_argument("--saved-manual-hours", type=float, default=None)
    parser.add_argument("--manual-hourly-rate-usd", type=float, default=None)
    parser.add_argument("--avoided-dup-cost-usd", type=float, default=0.0)
    args = parser.parse_args()

    out: dict[str, Any] = {}
    urls: list[str] = []
    day: str | None = None
    payload_hash = args.payload_hash
    if args.journal:
        out["journal"] = inspect_journal(args.journal)
        out["unresolved_batches"] = extract_unresolved_batch_details(args.journal)
        selected = select_target_ingest_batch(
            out["unresolved_batches"],
            run_id=args.run_id,
            batch_id=args.batch_id,
        )
        if selected is not None:
            args.run_id = selected.get("run_id")
            args.batch_id = selected.get("batch_id")
            selected_hash = selected.get("payload_hash")
            if not selected_hash:
                raise ValueError("Selected journal ingest batch is missing canonical payload_hash")
            if payload_hash is not None and payload_hash != selected_hash:
                raise ValueError(
                    f"Explicit --payload-hash ({payload_hash}) conflicts with selected journal batch payload_hash ({selected_hash})"
                )
            payload_hash = selected_hash
            urls = selected.get("urls", [])
            day = selected.get("day")

    if args.run_id and args.batch_id:
        if not payload_hash:
            raise ValueError("Missing payload_hash; provide --journal or --payload-hash")
        item_audits = json.loads(args.item_audits_json.read_text(encoding="utf-8")) if args.item_audits_json else None
        model_usage = json.loads(args.model_usage_json.read_text(encoding="utf-8")) if args.model_usage_json else None
        out["reconciliation_sql"] = generate_reconciliation_sql(
            run_id=args.run_id,
            batch_id=args.batch_id,
            payload_hash=payload_hash,
            urls=urls,
            day=day,
            window_start=args.window_start,
            window_end=args.window_end,
            saved=args.confirm_saved,
            rejected=args.confirm_rejected,
            skipped_existing=args.confirm_skipped,
            failed=args.confirm_failed,
            failed_urls=args.failed_url,
            failed_stage=args.failed_stage,
            failed_error_code=args.failed_error_code,
            manual_audit_confirmed=args.confirm_manual_audit,
            usage_confirmed=args.confirm_usage,
            item_audits=item_audits,
            model_usage=model_usage,
        )

    out["roi"] = compute_verifiable_roi(
        token_cost_usd=args.token_cost_usd,
        dev_deploy_hours=args.dev_deploy_hours,
        maintenance_hours=args.maintenance_hours,
        hourly_rate_usd=args.hourly_rate_usd,
        infra_incremental_cost_usd=args.infra_cost_usd,
        saved_manual_hours=args.saved_manual_hours,
        manual_hourly_rate_usd=args.manual_hourly_rate_usd,
        avoided_duplicate_cost_usd=args.avoided_dup_cost_usd,
        usage_confirmed=(args.confirm_usage and args.token_cost_usd is not None),
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
