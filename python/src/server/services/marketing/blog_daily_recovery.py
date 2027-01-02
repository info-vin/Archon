"""Durable pre-audit draft checkpoint builders and atomic CAS single-consumer recovery for Daily Market Report."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from google.genai import types

from ...config.logfire_config import SafeDiagnosticError, build_safe_exc_info, get_logger
from ...repositories.blog_daily_checkpoint_repository import (
    CheckpointConflictError,
    acquire_checkpoint_recovery_lock,
    get_daily_candidate_receipt,
    save_audit_checkpoint,
    transition_candidate_stage_cas,
)
from ...repositories.blog_daily_receipt_repository import (
    DailyCandidateReceiptUnavailableError,
    DailyNotificationStatusEnum,
    DailyReceiptStatusEnum,
    close_daily_candidate_receipt,
    find_legacy_task_blog_posts,
    make_candidate_report,
    match_legacy_posts_for_candidate,
)
from .blog_daily_checkpoint_validation import (
    compute_content_sha256,
    validate_audit_payload_for_recovery,
    validate_recoverable_checkpoint,
)
from .blog_daily_finalize import finalize_review_candidate
from .blog_daily_outcomes import build_daily_run_result, compute_cross_round_stats
from .blog_daily_state import build_interrupted_usage_summary
from .blog_evidence import (
    BlogUsageTracker,
    blog_usage_scope,
    build_blog_generation_metadata,
    summarize_evidence_sources,
)
from .blog_research_audit import score_and_rewrite_draft

logger = get_logger(__name__)

_RECOVERY_STATUSES = (DailyReceiptStatusEnum.PENDING.value, DailyReceiptStatusEnum.FAILED.value)


class RecoveryDiagnosticError(SafeDiagnosticError):
    """Sanitized chain-free diagnostic exception ensuring draft body text never leaks into logs."""


def build_draft_checkpoint(
    *,
    task_id: str,
    candidate_key: str,
    candidate_index: int,
    lead_id: str | None,
    company_name: str,
    attempt_id: str,
    raw_text: str,
    result: dict[str, Any],
    full_context: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """Build service_role-only recoverable draft checkpoint persisted BEFORE quality audit/rewrite."""
    title = str(result.get("title") or "").strip()
    content = str(result.get("content") or "")
    excerpt = str(result.get("excerpt") or "")
    return {
        "version": 1,
        "stage": "draft_persisted",
        "attempt_id": attempt_id,
        "saved_at": datetime.now(UTC).isoformat(),
        "task_id": task_id,
        "candidate_key": candidate_key,
        "candidate_index": candidate_index,
        "lead_id": lead_id,
        "company_name": company_name,
        "title": title,
        "excerpt": excerpt,
        "content": content,
        "raw_text": raw_text,
        "content_sha256": compute_content_sha256(content),
        "full_context": full_context,
        "evidence_sources": summarize_evidence_sources(evidence),
        "data_shape": list(evidence.get("data_shape") or []),
        "target_company_aliases": list(evidence.get("target_company_aliases") or []),
        "has_target_company_evidence": bool(evidence.get("has_target_company_evidence")),
    }


def build_audit_checkpoint(
    draft_checkpoint: dict[str, Any],
    *,
    result: dict[str, Any],
    final_title: str,
    final_content: str,
    final_score: int,
    final_reasons: list[str],
    audit_payload: dict[str, Any],
) -> dict[str, Any]:
    """Advance checkpoint after quality audit/rewrite completes so cover/insert recovery never repeats LLM."""
    return {
        **draft_checkpoint,
        "stage": "audit_completed",
        "audited_at": datetime.now(UTC).isoformat(),
        "title": final_title,
        "excerpt": str(result.get("excerpt") or draft_checkpoint.get("excerpt") or ""),
        "content": final_content,
        "content_sha256": compute_content_sha256(final_content),
        "final_score": int(final_score),
        "final_reasons": [str(r) for r in final_reasons],
        "audit_payload": dict(audit_payload),
    }


async def recover_daily_candidate_from_checkpoint(
    generator: Any,
    *,
    task_id: str,
    candidate_key: str,
    consumer_id: str,
    sys_prompt: str,
    blog_config: Any,
    expected_lead_id: str | None = None,
    expected_company_name: str | None = None,
    expected_candidate_index: int | None = None,
) -> dict[str, Any]:
    """Explicit single-consumer CAS recovery from a verified draft/audit checkpoint (never duplicates side effects)."""
    sb = generator.supabase_client
    try:
        receipt = get_daily_candidate_receipt(sb, task_id=task_id, candidate_key=candidate_key)
        legacy_posts = find_legacy_task_blog_posts(sb, task_id)
    except DailyCandidateReceiptUnavailableError:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "receipt_store_unavailable"}

    ok, block_reason = validate_recoverable_checkpoint(
        receipt,
        task_id=task_id,
        candidate_key=candidate_key,
        expected_lead_id=expected_lead_id,
        expected_company_name=expected_company_name,
        expected_candidate_index=expected_candidate_index,
        legacy_posts=legacy_posts,
        blog_config=blog_config,
    )
    if not ok or receipt is None:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": block_reason or "unrecoverable"}

    try:
        locked = acquire_checkpoint_recovery_lock(sb, task_id=task_id, candidate_key=candidate_key, consumer_id=consumer_id)
    except DailyCandidateReceiptUnavailableError:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "recovery_lock_store_unavailable"}
    if locked is None:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "recovery_lock_already_claimed"}

    # Post-lock re-verification against fresh legacy posts and locked row state (prevents TOCTOU)
    try:
        fresh_posts = find_legacy_task_blog_posts(sb, task_id)
    except DailyCandidateReceiptUnavailableError:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "receipt_store_unavailable"}

    post_ok, post_reason = validate_recoverable_checkpoint(
        locked,
        task_id=task_id,
        candidate_key=candidate_key,
        expected_lead_id=expected_lead_id,
        expected_company_name=expected_company_name,
        expected_candidate_index=expected_candidate_index,
        allow_lock_owner=consumer_id,
        legacy_posts=fresh_posts,
        blog_config=blog_config,
    )
    if not post_ok:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": post_reason or "post_lock_validation_failed"}

    cp: dict[str, Any] = dict(locked["draft_checkpoint"])
    stage = str(locked["checkpoint_stage"])
    cand_idx = int(locked["candidate_index"])
    cand_lead_id = str(locked.get("lead_id") or "") or None
    company_label = str(locked.get("company_name") or cp.get("company_name") or "目標企業")
    prior_usage = dict(locked["usage_summary"])
    usage_tracker = BlogUsageTracker(correlation_id=f"blog:{task_id}:{cand_idx}")

    search_tools = (
        [types.Tool(google_search=types.GoogleSearch())] if blog_config.blog_enable_search_grounding else None
    )

    async def _gen_grounded(c: str, sp: str, lbl: str) -> tuple[str, dict[str, Any]]:
        raw_out, parsed_out = await generator._generate_json_with_prompt(c, sp, lbl, tools=search_tools)
        return str(raw_out), parsed_out if isinstance(parsed_out, dict) else {}

    active_stage = stage
    try:
        if stage == "draft_persisted":
            cas_audit = transition_candidate_stage_cas(
                sb,
                task_id=task_id,
                candidate_key=candidate_key,
                expected_statuses=_RECOVERY_STATUSES,
                expected_stages=("draft_persisted",),
                next_stage="quality_audit_and_rewrite",
                expected_lock_owner=consumer_id,
                extra_fields={"reasons": ["stage:quality_audit_and_rewrite", f"recovery:{consumer_id}"]},
            )
            if cas_audit is None:
                return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "cas_conflict_entering_audit"}
            active_stage = "quality_audit_and_rewrite"
            draft_res = {"title": cp["title"], "content": cp["content"], "excerpt": cp.get("excerpt", "")}
            audit_payload: dict[str, Any] = {}
            with blog_usage_scope(usage_tracker):
                result, final_title, final_content, final_score, final_reasons = await score_and_rewrite_draft(
                    draft_res,
                    str(cp.get("raw_text") or ""),
                    str(cp.get("full_context") or ""),
                    sys_prompt,
                    str(cp["title"]),
                    blog_config,
                    generate_json_fn=_gen_grounded,
                    evaluate_judge_fn=generator._evaluate_eeat_judge,
                    audit_out=audit_payload,
                    data_shape=cp.get("data_shape"),
                    target_company_aliases=cp.get("target_company_aliases"),
                    has_target_company_evidence=cp.get("has_target_company_evidence"),
                )
            usage_meta = usage_tracker.to_metadata(prior_usage=prior_usage)
            audit_cp = build_audit_checkpoint(
                cp, result=result, final_title=final_title, final_content=final_content,
                final_score=final_score, final_reasons=final_reasons, audit_payload=audit_payload,
            )
            save_audit_checkpoint(
                sb, task_id=task_id, candidate_key=candidate_key, checkpoint=audit_cp,
                usage_summary=usage_meta, reasons=["stage:audit_completed", f"recovery:{consumer_id}"],
                recovery_lock_owner=consumer_id,
            )
            cp = audit_cp
        else:
            audit_payload = dict(cp["audit_payload"])
            final_title = str(cp["title"])
            final_content = str(cp["content"])
            final_score = int(audit_payload["final_score"])
            final_reasons = [str(r) for r in (cp.get("final_reasons") or audit_payload.get("reasons") or [])]
            result = {"title": final_title, "content": final_content, "excerpt": str(cp.get("excerpt") or "")}
            usage_meta = usage_tracker.to_metadata(prior_usage=prior_usage)

        audit_valid, audit_err = validate_audit_payload_for_recovery(audit_payload, cp, blog_config=blog_config)
        if not audit_valid:
            return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": audit_err or "invalid_audit_payload"}

        active_stage = "cover_resolution"
        cover_url = await generator._resolve_cover_url(final_title, str(result.get("excerpt", "")))
    except (CheckpointConflictError, DailyCandidateReceiptUnavailableError) as cas_err:
        logger.warning("Recovery CAS/store blocked task=%s key=%s stage=%s err=%s", task_id, candidate_key, active_stage, type(cas_err).__name__)
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": f"cas_or_store_blocked:{type(cas_err).__name__}"}
    except (asyncio.CancelledError, Exception) as err:
        err_type = type(err).__name__
        reason_code = f"recovery_{active_stage}_error:{err_type}"
        logger.error(
            "Recovery interrupted task=%s key=%s stage=%s error_type=%s consumer=%s",
            task_id, candidate_key, active_stage, err_type, consumer_id,
            exc_info=build_safe_exc_info(err, summary=f"stage={active_stage} error_type={err_type}", exc_cls=RecoveryDiagnosticError),
        )
        merged_usage = usage_tracker.to_metadata(prior_usage=prior_usage) if prior_usage else build_interrupted_usage_summary(
            usage_tracker, stage=active_stage, attempt_id=consumer_id, error_type=err_type, reason_code=reason_code,
        )
        merged_usage["usage_confirmed"] = False
        merged_usage["known_cost_usd"] = None
        merged_usage["unconfirmed_reasons"] = sorted({*merged_usage.get("unconfirmed_reasons", []), reason_code})
        try:
            close_daily_candidate_receipt(
                sb, task_id=task_id, candidate_key=candidate_key, status="failed",
                has_unknown_side_effect=True, reasons=[f"stage:{active_stage}", reason_code, f"recovery:{consumer_id}"],
                usage_summary=merged_usage, checkpoint_stage=active_stage,
                expected_lock_owner=consumer_id, enforce_lock_owner=True,
            )
        except Exception:
            pass
        if isinstance(err, asyncio.CancelledError):
            raise
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": reason_code}

    # Atomic CAS into db_insert_post + final post-duplication guard BEFORE inserting blog_posts
    try:
        if match_legacy_posts_for_candidate(
            find_legacy_task_blog_posts(sb, task_id),
            lead_id=cand_lead_id, company_name=company_label, candidate_index=cand_idx, candidate_key=candidate_key,
        ):
            return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "existing_blog_post_found"}
        cas_ins = transition_candidate_stage_cas(
            sb,
            task_id=task_id,
            candidate_key=candidate_key,
            expected_statuses=_RECOVERY_STATUSES,
            expected_stages=("audit_completed",),
            next_stage="db_insert_post",
            expected_lock_owner=consumer_id,
            extra_fields={"reasons": ["stage:db_insert_post", f"recovery:{consumer_id}"]},
        )
    except DailyCandidateReceiptUnavailableError:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "cas_store_unavailable_before_insert"}
    if cas_ins is None:
        return {"outcome": "blocked_unknown_side_effect", "recovered": False, "reason": "cas_conflict_before_insert"}

    passes_gate = audit_payload.get("passed") is True
    evidence_stub: dict[str, Any] = {"rag_sources": [], "verified_sources": [], "website_summary": None}
    gen_meta = build_blog_generation_metadata(
        entry_point="daily_market_report", task_id=task_id, lead_id=cand_lead_id, company_name=company_label,
        evidence_bundle=evidence_stub, quality_audit=audit_payload, usage_tracker=None,
        data_shape=cp.get("data_shape") or None, candidate_index=cand_idx, candidate_key=candidate_key,
    )
    gen_meta["evidence_sources"] = cp.get("evidence_sources") or gen_meta["evidence_sources"]
    gen_meta["token_usage"] = usage_meta
    gen_meta["recovered_from_checkpoint"] = {"consumer_id": consumer_id, "source_stage": stage}

    new_post = {
        "title": final_title, "content": final_content, "excerpt": str(result.get("excerpt", "")),
        "status": "review" if passes_gate else "draft", "ai_score": final_score, "image_url": cover_url,
        "generation_metadata": gen_meta,
    }
    ok_ins, insert_res = generator.execute_query(sb.table("blog_posts").insert(new_post), "Recover daily market report post")  # 合法
    inserted_rows = insert_res.get("data", []) if ok_ins and isinstance(insert_res, dict) else []
    post_id = (
        str(inserted_rows[0].get("id") or "").strip()
        if isinstance(inserted_rows, list) and inserted_rows and isinstance(inserted_rows[0], dict)
        else ""
    )
    if not ok_ins or not post_id:
        fail_code = "blog_post_insert_failed" if not ok_ins else "missing_inserted_post_id"
        close_daily_candidate_receipt(
            sb, task_id=task_id, candidate_key=candidate_key, status="failed", has_unknown_side_effect=True,
            reasons=["stage:db_insert_post", fail_code, f"recovery:{consumer_id}"], usage_summary=usage_meta,
            checkpoint_stage="db_insert_post", expected_lock_owner=consumer_id, enforce_lock_owner=True,
        )
        return {"outcome": "failed", "recovered": False, "reason": fail_code}

    if not passes_gate:
        close_daily_candidate_receipt(
            sb, task_id=task_id, candidate_key=candidate_key, status="draft", has_unknown_side_effect=False,
            blog_post_id=post_id, ai_score=final_score, reasons=final_reasons, usage_summary=usage_meta,
            notification_status=DailyNotificationStatusEnum.NOT_NEEDED.value, checkpoint_stage="draft",
            expected_lock_owner=consumer_id, enforce_lock_owner=True,
        )
        rep = make_candidate_report(
            candidate_key, cand_lead_id, company_label, status="draft", reused=False, unknown=False,
            blog_post_id=post_id, ai_score=final_score, reasons=final_reasons, recovered=True,
            notification_status=DailyNotificationStatusEnum.NOT_NEEDED.value,
        )
        cr = compute_cross_round_stats(sb, task_id, None, [rep], current_usage_summaries=[usage_meta], current_unknown=False)
        generator.last_run_result = build_daily_run_result(
            outcome="held_below_gate", task_id=task_id, candidate_reports=[rep],
            usage_summaries=[usage_meta], has_unknown_side_effect=False, this_round_unknown=False, cross_round=cr,
        )
        return {"outcome": "held_below_gate", "recovered": True, "post_id": post_id, "ai_score": final_score}

    msg = await finalize_review_candidate(
        generator, sb=sb, task_id=task_id, cand_key=candidate_key, cand_lead_id=cand_lead_id,
        company_label=company_label, post_id=post_id, new_post=new_post, result=result,
        final_score=final_score, final_reasons=final_reasons, usage_meta=usage_meta,
        skipped_evidence=[], candidate_reports=[], usage_summaries=[usage_meta],
        has_unknown_side_effect=False, this_round_unknown=False, legacy_posts_cache=None,
        expected_lock_owner=consumer_id, enforce_lock_owner=True,
    )
    return {
        "outcome": str(generator.last_run_result.get("outcome") or "submitted_for_review"),
        "recovered": True, "post_id": post_id, "ai_score": final_score, "message": msg,
    }
