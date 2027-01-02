#!/usr/bin/env python3
"""Read-only diagnostic reconciler for legacy pending Bob daily market report receipts.

Strictly read-only: NEVER writes to Supabase, NEVER triggers LLM/Telegram, and NEVER declares
success or zero cost from token_usage rows alone.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYTHON_DIR = _REPO_ROOT / "python"
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from src.server.services.marketing.blog_daily_reconcile import (  # noqa: E402
    reconcile_pending_candidate_evidence,
    reconcile_pending_candidate_readonly,
)


def reconcile_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Run strictly offline read-only reconciliation against a JSON snapshot dict (no silent index coercion)."""
    return reconcile_pending_candidate_evidence(
        task_id=str(snapshot.get("task_id") or ""),
        candidate_key=str(snapshot.get("candidate_key") or ""),
        candidate_index=snapshot.get("candidate_index"),
        lead_id=str(snapshot["lead_id"]) if snapshot.get("lead_id") else None,
        company_name=str(snapshot.get("company_name") or ""),
        receipt_row=snapshot.get("receipt_row"),
        blog_posts=list(snapshot.get("blog_posts") or []),
        token_usage_rows=list(snapshot.get("token_usage_rows") or []),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Bob daily candidate receipt reconciler.")
    parser.add_argument("--snapshot-json", type=Path, help="Offline JSON snapshot containing receipt_row, blog_posts, token_usage_rows")
    parser.add_argument("--task-id", type=str, help="Exact archon_tasks.id (for live read-only query)")
    parser.add_argument("--candidate-key", type=str, help="Exact candidate_key in blog_daily_candidate_receipts")
    parser.add_argument("--candidate-index", type=int, default=0, help="0-based candidate_index")
    args = parser.parse_args(argv)

    if args.snapshot_json is not None:
        snap = json.loads(args.snapshot_json.read_text(encoding="utf-8"))
        report = reconcile_from_snapshot(snap)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    if not args.task_id or not args.candidate_key:
        parser.error("Provide --snapshot-json OR both --task-id and --candidate-key")

    from src.server.utils import get_supabase_client

    report = reconcile_pending_candidate_readonly(
        get_supabase_client(),
        task_id=args.task_id,
        candidate_key=args.candidate_key,
        candidate_index=args.candidate_index,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
