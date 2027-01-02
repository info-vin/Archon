"""State management, stage checkpoint diagnostics, and safe interruption closure for Daily Market Report."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ...config.logfire_config import get_logger
from ...repositories.blog_daily_receipt_repository import (
    close_daily_candidate_receipt,
    find_legacy_task_blog_posts,
    make_candidate_report,
    match_legacy_posts_for_candidate,
    reconcile_existing_receipt,
    update_pending_candidate_diagnostic,
)
from .blog_daily_outcomes import build_daily_run_result, compute_cross_round_stats

logger = get_logger(__name__)


def _extract_last_stage(reasons: Any, usage_summary: Any) -> str | None:
    if isinstance(usage_summary, dict):
        diag = usage_summary.get("diagnostics")
        if isinstance(diag, dict) and diag.get("last_stage"):
            return str(diag["last_stage"])
    if isinstance(reasons, list):
        for entry in reversed(reasons):
            text = str(entry or "")
            if text.startswith("stage:"):
                return text.split(":", 1)[1].strip() or None
    return None


def extract_receipt_diagnostics(receipt_row: dict[str, Any], *, recovery_action: str) -> dict[str, Any]:
    """Build a traceable forensic snapshot from an existing candidate receipt row."""
    raw_reasons = receipt_row.get("reasons")
    reasons: list[Any] = raw_reasons if isinstance(raw_reasons, list) else []
    usage = receipt_row.get("usage_summary") if isinstance(receipt_row.get("usage_summary"), dict) else None
    return {
        "receipt_status": str(receipt_row.get("status") or "pending"),
        "has_unknown_side_effect": bool(receipt_row.get("has_unknown_side_effect", False)),
        "last_stage": _extract_last_stage(reasons, usage),
        "prior_reasons": [str(r) for r in reasons],
        "receipt_created_at": receipt_row.get("created_at"),
        "receipt_updated_at": receipt_row.get("updated_at"),
        "notification_status": receipt_row.get("notification_status"),
        "recovery_action": recovery_action,
    }


def build_interrupted_usage_summary(
    usage_tracker: Any | None,
    *,
    stage: str,
    attempt_id: str,
    error_type: str,
    reason_code: str,
) -> dict[str, Any]:
    """Preserve any recorded LLM usage while strictly marking cost unconfirmed/unknown (never $0)."""
    base: dict[str, Any] = (
        usage_tracker.to_metadata()
        if usage_tracker is not None and hasattr(usage_tracker, "to_metadata")
        else {
            "correlation_id": None,
            "usage_confirmed": False,
            "total_calls": 0,
            "known_input_tokens": 0,
            "known_output_tokens": 0,
            "known_cost_usd": None,
            "unconfirmed_reasons": [],
            "stages": [],
        }
    )
    existing_reasons = list(base.get("unconfirmed_reasons") or [])
    if reason_code not in existing_reasons:
        existing_reasons.append(reason_code)
    base["usage_confirmed"] = False
    base["known_cost_usd"] = None
    base["unconfirmed_reasons"] = sorted({str(r) for r in existing_reasons if str(r).strip()})
    base["diagnostics"] = {
        "last_stage": stage,
        "attempt_id": attempt_id,
        "error_type": error_type,
        "interrupted_at": datetime.now(UTC).isoformat(),
    }
    return base


@dataclass
class DailyRunState:
    """Mutable per-run execution state and diagnostic persistence for run_daily_market_report."""

    task_id: str
    attempt_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    newly_held: list[tuple[str, int, list[str]]] = field(default_factory=list)
    reused_held_count: int = 0
    skipped_evidence: list[dict[str, Any]] = field(default_factory=list)
    candidate_reports: list[dict[str, Any]] = field(default_factory=list)
    usage_summaries: list[dict[str, Any]] = field(default_factory=list)
    has_unknown_side_effect: bool = False
    this_round_unknown: bool = False
    reused_review_post_id: str | None = None
    reused_review_action: str | None = None
    legacy_posts_cache: list[dict[str, Any]] | None = None

    def get_legacy_posts(self, sb: Any) -> list[dict[str, Any]]:
        if self.legacy_posts_cache is None:
            self.legacy_posts_cache = find_legacy_task_blog_posts(sb, self.task_id)
        return self.legacy_posts_cache

    def checkpoint_stage(self, sb: Any, *, candidate_key: str, stage: str) -> None:
        """Best-effort checkpoint stage on pending receipt so even SIGKILL/OOM leaves a forensic trail."""
        try:
            now_iso = datetime.now(UTC).isoformat()
            update_pending_candidate_diagnostic(
                sb,
                task_id=self.task_id,
                candidate_key=candidate_key,
                reasons=[f"stage:{stage}", f"attempt:{self.attempt_id}"],
                usage_summary={
                    "usage_confirmed": False,
                    "total_calls": 0,
                    "known_input_tokens": 0,
                    "known_output_tokens": 0,
                    "known_cost_usd": None,
                    "unconfirmed_reasons": [f"in_flight:{stage}"],
                    "stages": [],
                    "diagnostics": {
                        "last_stage": stage,
                        "attempt_id": self.attempt_id,
                        "updated_at": now_iso,
                    },
                },
            )
        except Exception as cp_err:
            logger.debug("BlogGenerator: Stage checkpoint (%s) skipped: %s", stage, cp_err)

    def try_close_receipt(self, sb: Any, **kwargs: Any) -> None:
        try:
            close_daily_candidate_receipt(sb, **kwargs)
        except Exception as close_err:
            logger.error("BlogGenerator: Failed to close daily candidate receipt: %s", close_err, exc_info=True)

    def record_interrupted_candidate(
        self,
        sb: Any,
        *,
        cand_key: str,
        cand_lead_id: str | None,
        company_label: str,
        stage: str,
        exc: BaseException,
        usage_tracker: Any | None = None,
    ) -> None:
        """Persist traceable interrupted diagnostics & usage onto receipt; never assume zero cost."""
        err_type = type(exc).__name__
        reason_code = f"interrupted:{err_type}" if isinstance(exc, BaseException) and not isinstance(exc, Exception) else f"{stage}_error:{err_type}"
        self.has_unknown_side_effect = True
        self.this_round_unknown = True
        usage_meta = build_interrupted_usage_summary(
            usage_tracker, stage=stage, attempt_id=self.attempt_id, error_type=err_type, reason_code=reason_code
        )
        self.usage_summaries.append(usage_meta)
        reasons = [f"stage:{stage}", reason_code, f"attempt:{self.attempt_id}"]
        logger.error(
            "BlogGenerator: Candidate interrupted task_id=%s candidate=%s stage=%s error_type=%s attempt=%s",
            self.task_id, cand_key, stage, err_type, self.attempt_id, exc_info=True,
        )
        self.try_close_receipt(
            sb,
            task_id=self.task_id,
            candidate_key=cand_key,
            status="failed",
            has_unknown_side_effect=True,
            reasons=reasons,
            usage_summary=usage_meta,
        )
        self.candidate_reports.append(
            make_candidate_report(
                cand_key,
                cand_lead_id,
                company_label,
                status="blocked_unknown_side_effect",
                reused=False,
                unknown=True,
                reason=reason_code,
                diagnostics=usage_meta["diagnostics"],
            )
        )

    def handle_existing_receipt(
        self,
        sb: Any,
        receipt_row: dict[str, Any],
        *,
        cand_key: str,
        cand_lead_id: str | None,
        company_label: str,
        cand_index: int,
    ) -> bool:
        """Reconcile an existing receipt with traceable diagnostics without clearing pending or re-running LLM.

        Returns True iff the candidate loop should break (review post reused).
        """
        rec = reconcile_existing_receipt(
            receipt_row,
            cand_key=cand_key,
            cand_lead_id=cand_lead_id,
            company_label=company_label,
            cand_index=cand_index,
            get_legacy_posts=lambda: self.get_legacy_posts(sb),
        )
        action = str(rec["action"])
        recovery_action = (
            "blocked_manual_audit_required"
            if action == "blocked_unknown"
            else ("reused_landed_post_with_unknown_side_effect" if rec["unknown"] else action)
        )
        report = dict(rec["report"])
        report["diagnostics"] = extract_receipt_diagnostics(receipt_row, recovery_action=recovery_action)

        # Carry forward any landed post token_usage when receipt had no usage_summary
        if rec["unknown"] and action in ("reused_draft", "reused_review"):
            landed = match_legacy_posts_for_candidate(
                self.get_legacy_posts(sb), lead_id=cand_lead_id, company_name=company_label, candidate_index=cand_index
            )
            for post in landed:
                raw_meta = post.get("generation_metadata")
                if isinstance(raw_meta, dict) and isinstance(raw_meta.get("token_usage"), dict):
                    self.usage_summaries.append(dict(raw_meta["token_usage"]))

        self.has_unknown_side_effect = self.has_unknown_side_effect or bool(rec["unknown"])
        self.candidate_reports.append(report)
        if action.startswith("reused_review"):
            self.reused_review_post_id = str(rec["post_id"])
            self.reused_review_action = action
            return True
        if action == "reused_draft":
            self.reused_held_count += 1
        elif action == "reused_skip":
            self.skipped_evidence.append(rec["skip_entry"])
        return False

    def try_cross_round_stats(self, sb: Any, *, unknown_override: bool | None = None) -> dict[str, Any]:
        eff_unk = self.has_unknown_side_effect if unknown_override is None else unknown_override
        try:
            return compute_cross_round_stats(
                sb,
                self.task_id,
                self.legacy_posts_cache,
                self.candidate_reports,
                current_usage_summaries=self.usage_summaries,
                current_unknown=eff_unk,
            )
        except Exception:
            return {}

    def fail_run(self, generator: Any, sb: Any, *, reason: str, unknown: bool, msg: str) -> str:
        generator.last_skip_reasons = self.skipped_evidence
        generator.last_run_result = build_daily_run_result(
            outcome="failed",
            task_id=self.task_id,
            candidate_reports=self.candidate_reports,
            usage_summaries=self.usage_summaries,
            has_unknown_side_effect=unknown,
            this_round_unknown=unknown,
            cross_round=self.try_cross_round_stats(sb, unknown_override=unknown),
            reason=reason,
        )
        return msg
