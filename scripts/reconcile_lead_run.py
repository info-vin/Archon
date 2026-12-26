#!/usr/bin/env python3
"""Read-only inspector & manual SQL generator for reconciling legacy pending lead batches and ROI.

Does NOT execute mutations against production Supabase or send replay requests.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYTHON_DIR = _REPO_ROOT / "python"
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.harvest_journal_inspect import inspect_journal  # noqa: E402
from scripts.harvest_journal_lock import ISOLATED_PENDING_STATUS  # noqa: E402
from src.server.services.lead_receipt_audit import compute_verifiable_roi  # noqa: E402
from src.server.services.lead_receipts import compute_payload_hash  # noqa: E402


def _sql_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _taipei_day_utc_window(day_str: str) -> tuple[str, str]:
    tz = ZoneInfo("Asia/Taipei")
    start_local = datetime.fromisoformat(f"{day_str}T00:00:00").replace(tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    utc = ZoneInfo("UTC")
    return start_local.astimezone(utc).isoformat(), end_local.astimezone(utc).isoformat()


def extract_unresolved_batch_details(journal_path: Path) -> list[dict[str, Any]]:
    """Read unresolved and isolated-pending POST batches, payload hashes, and item URLs from SQLite in read-only mode."""
    summary = inspect_journal(journal_path)
    db = sqlite3.connect(journal_path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        batch_cols = {r[1] for r in db.execute("PRAGMA table_info(batches)")}
        extra_cols = []
        for col in ("terminal_status", "isolation_reason", "isolated_at", "closed_audit_reason", "closed_at"):
            extra_cols.append(col if col in batch_cols else f"NULL AS {col}")
        select_cols = (
            "id, day, action, payload, run_id, batch_id, replay_blocked, "
            + ", ".join(extra_cols)
        )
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
            row = db.execute(
                f"SELECT {select_cols} FROM batches WHERE id=?",
                (bid_pk,),
            ).fetchone()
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


def generate_reconciliation_sql(
    *,
    run_id: str,
    batch_id: str,
    payload_hash: str,
    urls: list[str],
    day: str | None = None,
    window_start: str | None = None,
    window_end: str | None = None,
    saved: int | None = None,
    rejected: int | None = None,
    skipped_existing: int = 0,
    failed: int | None = None,
    failed_urls: list[str] | None = None,
    failed_stage: str | None = None,
    failed_error_code: str | None = None,
    manual_audit_confirmed: bool = False,
    usage_confirmed: bool = False,
) -> str:
    """Generate read-only audit queries and, only when explicitly human-confirmed, closure SQL."""
    if not payload_hash:
        raise ValueError("payload_hash is required to select exact lead_receipts row")
    quoted_urls = ", ".join(_sql_quote(u) for u in urls) if urls else "''"
    if window_start and window_end:
        w_start, w_end = window_start, window_end
    elif day:
        w_start, w_end = _taipei_day_utc_window(day)
    else:
        w_start, w_end = "<UTC_START_ISO>", "<UTC_END_ISO>"

    lines = [
        "-- Step 1: Read-only audit queries for Supabase SQL Editor",
        (
            "SELECT action, run_id, batch_id, payload_hash, status, response, created_at "
            f"FROM public.lead_receipts WHERE action = 'ingest' AND run_id = {_sql_quote(run_id)} "
            f"AND batch_id = {_sql_quote(batch_id)} AND payload_hash = {_sql_quote(payload_hash)};"
        ),
        (
            "SELECT item_index, source_job_url, item_status, decision, stage, error_code, "
            "has_unknown_side_effect, lead_id, model_calls "
            f"FROM public.lead_receipt_items WHERE action = 'ingest' AND run_id = {_sql_quote(run_id)} "
            f"AND batch_id = {_sql_quote(batch_id)} ORDER BY item_index;"
        ),
        f"SELECT id, company_name, job_title, status, source_job_url, created_at FROM public.leads WHERE source_job_url IN ({quoted_urls});",
        (
            "SELECT created_at, level, message, details->>'stage' AS stage, details->>'url' AS url, "
            "details->>'reason' AS reason FROM public.archon_logs "
            f"WHERE source = 'job_board_service_triage' AND details->>'url' IN ({quoted_urls}) ORDER BY created_at;"
        ),
        (
            "-- Correlated usage for this run/batch (exact key; unpaginated):"
            "\nSELECT created_at, model, provider, input_tokens, output_tokens, cost_usd, "
            "context_type, run_id, batch_id, item_index FROM public.token_usage "
            f"WHERE run_id = {_sql_quote(run_id)} AND batch_id = {_sql_quote(batch_id)} ORDER BY created_at;"
        ),
        (
            "-- Legacy uncorrelated usage in window (run_id IS NULL remains UNKNOWN unless manually verified):"
            "\nSELECT created_at, model, provider, input_tokens, output_tokens, cost_usd, context_type "
            "FROM public.token_usage WHERE run_id IS NULL AND context_type LIKE 'lead_evaluator_%' "
            f"AND created_at >= {_sql_quote(w_start)} AND created_at < {_sql_quote(w_end)} ORDER BY created_at;"
        ),
    ]

    has_counts = saved is not None and rejected is not None and failed is not None
    if manual_audit_confirmed or has_counts:
        if not manual_audit_confirmed:
            raise ValueError("Explicit --confirm-manual-audit is required before emitting closure SQL")
        if saved is None or rejected is None or failed is None:
            raise ValueError("--confirm-saved, --confirm-rejected, and --confirm-failed are required")
        if saved < 0 or rejected < 0 or skipped_existing < 0 or failed < 1:
            raise ValueError("Counts must be non-negative and failed must be >= 1 for failed closure")
        received = saved + rejected + skipped_existing + failed
        if not urls or received != len(urls):
            raise ValueError(f"Four-category sum ({received}) must equal batch URL count ({len(urls)})")
        failed_url_list = list(failed_urls or [])
        if len(failed_url_list) != failed:
            raise ValueError(f"Expected {failed} --failed-url entries, got {len(failed_url_list)}")
        if not failed_stage or not failed_stage.strip() or not failed_error_code or not failed_error_code.strip():
            raise ValueError("Explicit --failed-stage and --failed-error-code are required (never hardcoded)")

        failed_items = []
        used_indices: set[int] = set()
        for u in failed_url_list:
            matched_idx = next((i for i, candidate in enumerate(urls) if candidate == u and i not in used_indices), None)
            if matched_idx is None:
                raise ValueError(f"Failed URL not found (or duplicated) in batch URLs: {u}")
            used_indices.add(matched_idx)
            failed_items.append(
                {
                    "item_index": matched_idx,
                    "url": u,
                    "stage": failed_stage.strip(),
                    "error_code": failed_error_code.strip(),
                    "has_unknown_side_effect": not usage_confirmed,
                }
            )
        closure_json = json.dumps(
            {
                "status": "failed",
                "received": received,
                "saved": saved,
                "rejected": rejected,
                "skipped_existing": skipped_existing,
                "failed": failed,
                "has_unknown_side_effect": not usage_confirmed,
                "error_code": failed_error_code.strip(),
                "failed_items": failed_items,
                "model_usage": {"usage_confirmed": usage_confirmed, "manual_audit": True},
                "reconciled_manually": True,
            },
            ensure_ascii=False,
        )
        lines.extend(
            [
                "",
                "-- Step 2: Human-confirmed closure SQL (usage_confirmed="
                + ("true" if usage_confirmed else "false — remains blocked on resume")
                + ")",
                "BEGIN;",
                "UPDATE public.lead_receipts",
                f"SET status = 'failed', response = {_sql_quote(closure_json)}::jsonb, updated_at = now()",
                (
                    f"WHERE action = 'ingest' AND run_id = {_sql_quote(run_id)} "
                    f"AND batch_id = {_sql_quote(batch_id)} "
                    f"AND payload_hash = {_sql_quote(payload_hash)} AND status = 'pending';"
                ),
                "COMMIT;",
            ]
        )
    return "\n".join(lines)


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
