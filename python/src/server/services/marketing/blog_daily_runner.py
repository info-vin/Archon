"""Daily Market Report & lead-driven blog drafting orchestration with persistent idempotency."""

from __future__ import annotations

import asyncio
from typing import Any

from google.genai import types

from ...config.logfire_config import SafeDiagnosticError, build_safe_exc_info, get_logger
from ...repositories.blog_daily_checkpoint_repository import (
    CheckpointConflictError,
    reconcile_legacy_posts,
    save_audit_checkpoint,
    save_draft_checkpoint,
    transition_candidate_stage_cas,
)
from ...repositories.blog_daily_receipt_repository import (
    DailyCandidateReceiptUnavailableError,
    DailyNotificationStatusEnum,
    DailyReceiptStatusEnum,
    build_candidate_key,
    claim_daily_candidate,
    close_daily_candidate_receipt,
    list_task_candidate_receipts,
    make_candidate_report,
)
from .blog_daily_finalize import (  # noqa: F401
    draft_grounded_lead_posts,
    finalize_daily_run,
    finalize_review_candidate,
)
from .blog_daily_outcomes import build_daily_run_result
from .blog_daily_recovery import build_audit_checkpoint, build_draft_checkpoint
from .blog_daily_state import DailyRunState
from .blog_evidence import (
    BlogUsageTracker,
    blog_usage_scope,
    build_blog_generation_metadata,
    collect_grounded_research_evidence,
    has_grounded_evidence_pack,
    make_evidence_skip_entry,
)
from .blog_research_audit import resolve_daily_candidate_entries, score_and_rewrite_draft

logger = get_logger(__name__)

_RUNTIME_GROUNDING_REMINDER = (
    "[Ground-Truth Alignment Rules]\n"
    "1. Explicitly cite the target company name from the context above.\n"
    "2. Never fabricate percentages or ROI ranges (e.g., unverified maintenance %); cite only verified figures.\n"
    "3. Keep general reference case studies clearly labeled as reference examples; never attribute them as the target company's own metrics.\n"
    "4. Provide substantive conditions for when NOT to adopt / when to defer adoption and concrete maintenance trade-offs (never heading-only labels)."
)


def _find_other_daily_post(generator: Any, task_id: str) -> str | None:
    try:
        res = generator._find_existing_daily_blog_post_id(exclude_task_id=task_id)
    except TypeError:
        res = generator._find_existing_daily_blog_post_id()
    return str(res) if res else None


async def run_daily_market_report(
    generator: Any,
    *,
    task_id: str,
    task_data: dict[str, Any],
    sys_prompt: str,
    blog_config: Any,
) -> str:
    """Execute Daily Market Report with persistent per-candidate receipts, stage diagnostics, and cross-round usage."""
    generator.last_skip_reasons = []
    generator.last_run_result = {}
    clean_task_id = str(task_id or "").strip()
    if not clean_task_id:
        generator.last_run_result = build_daily_run_result(
            outcome="failed", task_id="", candidate_reports=[], usage_summaries=[],
            has_unknown_side_effect=False, reason="missing_task_id",
        )
        return "Failed to draft daily market report: missing task_id."

    sb = generator.supabase_client
    state = DailyRunState(task_id=clean_task_id)

    try:
        existing_task_receipts = list_task_candidate_receipts(sb, clean_task_id)
        if not existing_task_receipts:
            existing_post_id = _find_other_daily_post(generator, clean_task_id)
            if existing_post_id:
                logger.info("BlogGenerator: Daily market report already exists (%s); skipping.", existing_post_id)
                generator.last_run_result = build_daily_run_result(
                    outcome="skipped_duplicate", task_id=clean_task_id, candidate_reports=[],
                    usage_summaries=[], has_unknown_side_effect=False, existing_post_id=existing_post_id,
                )
                return f"Skipped duplicate daily market report (existing post: {existing_post_id})."

        default_title = str(task_data.get("title", "Daily Market Intelligence"))
        candidates = resolve_daily_candidate_entries(task_data, default_title)[
            : max(1, blog_config.blog_candidate_fallback_limit)
        ]
        search_tools = (
            [types.Tool(google_search=types.GoogleSearch())] if blog_config.blog_enable_search_grounding else None
        )

        async def _gen_grounded(c: str, sp: str, lbl: str) -> tuple[str, dict[str, Any]]:
            raw_out, parsed_out = await generator._generate_json_with_prompt(c, sp, lbl, tools=search_tools)
            return str(raw_out), parsed_out if isinstance(parsed_out, dict) else {}

        for idx, cand in enumerate(candidates):
            company_label = str(cand["company_name"])
            cand_desc = str(cand["description"])
            cand_lead_id = cand.get("lead_id")
            cand_meta = cand.get("metadata", {}) if isinstance(cand.get("metadata"), dict) else {}
            cand_task_data = {**task_data, "metadata": cand_meta}
            cand_key = build_candidate_key(idx, cand_lead_id, company_label)

            claim_state, receipt_row = claim_daily_candidate(
                sb, task_id=clean_task_id, candidate_key=cand_key, candidate_index=idx,
                lead_id=cand_lead_id, company_name=company_label,
            )

            if claim_state == "existing":
                if state.handle_existing_receipt(
                    sb, receipt_row, cand_key=cand_key, cand_lead_id=cand_lead_id,
                    company_label=company_label, cand_index=idx,
                ):
                    break
                continue

            stage = "legacy_reconcile"
            usage_tracker: BlogUsageTracker | None = None
            try:
                legacy_rec = reconcile_legacy_posts(
                    sb, task_id=clean_task_id, cand_key=cand_key, cand_lead_id=cand_lead_id,
                    company_label=company_label, cand_index=idx, legacy_posts=state.get_legacy_posts(sb),
                )
                if legacy_rec is not None:
                    state.candidate_reports.append(legacy_rec["report"])
                    if legacy_rec["action"] == "reused_review":
                        state.reused_review_post_id = str(legacy_rec["post_id"])
                        state.reused_review_action = "reused_review"
                        break
                    state.reused_held_count += 1
                    continue

                stage = "evidence_collection"
                state.checkpoint_stage(sb, candidate_key=cand_key, stage=stage)
                evidence = await collect_grounded_research_evidence(
                    cand_desc, task_data=cand_task_data, supabase_client=sb, target_company_name=company_label
                )
                stage = "evidence_gate"
                full_context = str(evidence["full_context"])
                if not has_grounded_evidence_pack(cand_task_data, full_context, evidence_bundle=evidence, supabase_client=sb):
                    skip_entry = make_evidence_skip_entry(company_label, cand_lead_id, evidence)
                    state.skipped_evidence.append(skip_entry)
                    close_daily_candidate_receipt(
                        sb, task_id=clean_task_id, candidate_key=cand_key, status="skipped_no_evidence",
                        has_unknown_side_effect=False, skip_reason=skip_entry["reason"],
                    )
                    state.candidate_reports.append(make_candidate_report(
                        cand_key, cand_lead_id, company_label, status="skipped_no_evidence", reused=False,
                        unknown=False, skip_reason=skip_entry["reason"],
                    ))
                    continue

                cand_data_shape = evidence.get("data_shape")
                target_aliases = evidence.get("target_company_aliases")
                has_target_ev = evidence.get("has_target_company_evidence")
                usage_tracker = BlogUsageTracker(correlation_id=f"blog:{clean_task_id}:{idx}")
                prompt_payload = (
                    f"Generate the daily market report based on this instruction:\n\n"
                    f"{full_context}\n\n{_RUNTIME_GROUNDING_REMINDER}"
                )
                stage = "llm_draft"
                state.checkpoint_stage(sb, candidate_key=cand_key, stage=stage)
                with blog_usage_scope(usage_tracker):
                    raw_text, result = await _gen_grounded(
                        prompt_payload, sys_prompt, "BlogGenerator.draft_daily_market_report",
                    )
                    if not raw_text:
                        usage_meta = usage_tracker.to_metadata()
                        state.usage_summaries.append(usage_meta)
                        close_daily_candidate_receipt(
                            sb, task_id=clean_task_id, candidate_key=cand_key, status="failed",
                            has_unknown_side_effect=False, reasons=["AI 回傳空白內容"], usage_summary=usage_meta,
                        )
                        state.candidate_reports.append(make_candidate_report(
                            cand_key, cand_lead_id, company_label, status="failed", reused=False,
                            unknown=False, reasons=["AI 回傳空白內容"],
                        ))
                        continue
                    draft_cp = build_draft_checkpoint(
                        task_id=clean_task_id, candidate_key=cand_key, candidate_index=idx,
                        lead_id=cand_lead_id, company_name=company_label, attempt_id=state.attempt_id,
                        raw_text=raw_text, result=result, full_context=full_context, evidence=evidence,
                    )
                    draft_usage_meta = usage_tracker.to_metadata()
                    save_draft_checkpoint(
                        sb, task_id=clean_task_id, candidate_key=cand_key,
                        checkpoint=draft_cp, usage_summary=draft_usage_meta,
                        checkpoint_stage="draft_persisted",
                        reasons=["stage:draft_persisted", f"attempt:{state.attempt_id}"],
                    )
                    cas_audit = transition_candidate_stage_cas(
                        sb,
                        task_id=clean_task_id,
                        candidate_key=cand_key,
                        expected_statuses=(DailyReceiptStatusEnum.PENDING.value,),
                        expected_stages=("draft_persisted",),
                        next_stage="quality_audit_and_rewrite",
                        expected_lock_owner=None,
                        extra_fields={"reasons": ["stage:quality_audit_and_rewrite", f"attempt:{state.attempt_id}"]},
                    )
                    if cas_audit is None:
                        raise CheckpointConflictError(f"CAS conflict entering audit for {clean_task_id}/{cand_key}")
                    stage = "quality_audit_and_rewrite"
                    audit_payload: dict[str, Any] = {}
                    result, final_title, final_content, final_score, final_reasons = await score_and_rewrite_draft(
                        result, raw_text, full_context, sys_prompt, default_title, blog_config,
                        generate_json_fn=_gen_grounded, evaluate_judge_fn=generator._evaluate_eeat_judge,
                        audit_out=audit_payload, data_shape=cand_data_shape,
                        target_company_aliases=target_aliases, has_target_company_evidence=has_target_ev,
                    )
                    audit_cp = build_audit_checkpoint(
                        draft_cp, result=result, final_title=final_title, final_content=final_content,
                        final_score=final_score, final_reasons=final_reasons, audit_payload=audit_payload,
                    )
                    save_audit_checkpoint(
                        sb, task_id=clean_task_id, candidate_key=cand_key,
                        checkpoint=audit_cp, usage_summary=usage_tracker.to_metadata(),
                        reasons=["stage:audit_completed", f"attempt:{state.attempt_id}"],
                    )

                stage = "cover_resolution"
                cover_url = await generator._resolve_cover_url(final_title, str(result.get("excerpt", "")))
            except CheckpointConflictError:
                # Winner owns the receipt; MUST NOT proceed to next side effect or overwrite winner's receipt!
                state.has_unknown_side_effect = True
                state.this_round_unknown = True
                logger.warning("BlogGenerator: CAS conflict on %s/%s at stage=%s; aborting without overwriting winner.", clean_task_id, cand_key, stage)
                state.candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="blocked_unknown_side_effect", reused=False,
                    unknown=True, reason=f"cas_conflict:{stage}",
                ))
                continue
            except asyncio.CancelledError as cancel_err:
                state.record_interrupted_candidate(
                    sb, cand_key=cand_key, cand_lead_id=cand_lead_id, company_label=company_label,
                    stage=stage, exc=cancel_err, usage_tracker=usage_tracker,
                )
                raise
            except DailyCandidateReceiptUnavailableError:
                raise
            except Exception as cand_err:
                state.record_interrupted_candidate(
                    sb, cand_key=cand_key, cand_lead_id=cand_lead_id, company_label=company_label,
                    stage=stage, exc=cand_err, usage_tracker=usage_tracker,
                )
                continue

            usage_meta = usage_tracker.to_metadata()
            state.usage_summaries.append(usage_meta)
            passes_gate = audit_payload.get("passed") is True
            cas_ins = transition_candidate_stage_cas(
                sb,
                task_id=clean_task_id,
                candidate_key=cand_key,
                expected_statuses=(DailyReceiptStatusEnum.PENDING.value,),
                expected_stages=("audit_completed",),
                next_stage="db_insert_post",
                expected_lock_owner=None,
                extra_fields={"reasons": ["stage:db_insert_post", f"attempt:{state.attempt_id}"]},
            )
            if cas_ins is None:
                state.has_unknown_side_effect = True
                state.this_round_unknown = True
                logger.warning("BlogGenerator: CAS conflict before blog_posts insert on %s/%s; aborting without insert.", clean_task_id, cand_key)
                state.candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="blocked_unknown_side_effect", reused=False,
                    unknown=True, reason="cas_conflict:db_insert_post",
                ))
                continue

            new_post = {
                "title": final_title, "content": final_content, "excerpt": str(result.get("excerpt", "")),
                "status": "review" if passes_gate else "draft", "ai_score": final_score, "image_url": cover_url,
                "generation_metadata": build_blog_generation_metadata(
                    entry_point="daily_market_report", task_id=clean_task_id, lead_id=cand_lead_id,
                    company_name=company_label, evidence_bundle=evidence, quality_audit=audit_payload,
                    usage_tracker=usage_tracker, skip_reasons=state.skipped_evidence or None,
                    data_shape=cand_data_shape, candidate_index=idx, candidate_key=cand_key,
                ),
            }
            ok, insert_res = generator.execute_query(sb.table("blog_posts").insert(new_post), "Insert daily market report")  # 合法
            inserted_rows = insert_res.get("data", []) if ok and isinstance(insert_res, dict) else []
            post_id = (
                str(inserted_rows[0].get("id") or "").strip()
                if isinstance(inserted_rows, list) and inserted_rows and isinstance(inserted_rows[0], dict)
                else ""
            )
            if not ok or not post_id:
                fail_code = "blog_post_insert_failed" if not ok else "missing_inserted_post_id"
                state.has_unknown_side_effect = True
                state.this_round_unknown = True
                logger.error("BlogGenerator: Insert daily market report failed (%s) task=%s key=%s", fail_code, clean_task_id, cand_key)
                state.try_close_receipt(
                    sb, task_id=clean_task_id, candidate_key=cand_key, status="failed",
                    has_unknown_side_effect=True, reasons=["stage:db_insert_post", fail_code],
                    usage_summary=usage_meta, checkpoint_stage="db_insert_post",
                    expected_lock_owner=None, enforce_lock_owner=True,
                )
                state.candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="failed", reused=False,
                    unknown=True, reasons=[fail_code],
                ))
                generator.last_skip_reasons = state.skipped_evidence
                generator.last_run_result = build_daily_run_result(
                    outcome="failed", task_id=clean_task_id, candidate_reports=state.candidate_reports,
                    usage_summaries=state.usage_summaries, has_unknown_side_effect=True, this_round_unknown=True,
                    cross_round=state.try_cross_round_stats(sb, unknown_override=True),
                    reason=fail_code,
                )
                return "Failed to insert Daily Market Intelligence blog post."

            if not passes_gate:
                close_daily_candidate_receipt(
                    sb, task_id=clean_task_id, candidate_key=cand_key, status="draft",
                    has_unknown_side_effect=False, blog_post_id=post_id, ai_score=final_score,
                    reasons=final_reasons, usage_summary=usage_meta,
                    notification_status=DailyNotificationStatusEnum.NOT_NEEDED.value,
                    checkpoint_stage="draft", expected_lock_owner=None, enforce_lock_owner=True,
                )
                state.candidate_reports.append(make_candidate_report(
                    cand_key, cand_lead_id, company_label, status="draft", reused=False, unknown=False,
                    blog_post_id=post_id, ai_score=final_score, reasons=final_reasons,
                    notification_status=DailyNotificationStatusEnum.NOT_NEEDED.value,
                ))
                state.newly_held.append((company_label, final_score, final_reasons))
                logger.warning("BlogGenerator: Draft %s (%s) scored %s (< %s); held as 'draft'.", post_id, company_label, final_score, blog_config.blog_min_send_score)
                continue

            return await finalize_review_candidate(
                generator, sb=sb, task_id=clean_task_id, cand_key=cand_key, cand_lead_id=cand_lead_id,
                company_label=company_label, post_id=post_id, new_post=new_post, result=result,
                final_score=final_score, final_reasons=final_reasons, usage_meta=usage_meta,
                skipped_evidence=state.skipped_evidence, candidate_reports=state.candidate_reports,
                usage_summaries=state.usage_summaries, has_unknown_side_effect=state.has_unknown_side_effect,
                this_round_unknown=state.this_round_unknown, legacy_posts_cache=state.legacy_posts_cache,
                expected_lock_owner=None, enforce_lock_owner=True,
            )

        return await finalize_daily_run(
            generator, sb=sb, task_id=clean_task_id, blog_config=blog_config,
            newly_held=state.newly_held, reused_held_count=state.reused_held_count,
            skipped_evidence=state.skipped_evidence, candidate_reports=state.candidate_reports,
            usage_summaries=state.usage_summaries, has_unknown_side_effect=state.has_unknown_side_effect,
            this_round_unknown=state.this_round_unknown, reused_review_post_id=state.reused_review_post_id,
            reused_review_action=state.reused_review_action, legacy_posts_cache=state.legacy_posts_cache,
        )
    except DailyCandidateReceiptUnavailableError as receipt_err:
        logger.error(
            "BlogGenerator: Daily candidate receipt store unavailable (fail closed): %s",
            type(receipt_err).__name__,
            exc_info=build_safe_exc_info(receipt_err, summary=f"receipt_store:{type(receipt_err).__name__}", exc_cls=SafeDiagnosticError),
        )
        return state.fail_run(generator, sb, reason="daily_candidate_receipt_store_unavailable", unknown=bool(state.has_unknown_side_effect or state.usage_summaries), msg=f"Failed to draft daily market report: receipt store unavailable ({type(receipt_err).__name__}).")
    except Exception as e:
        logger.error(
            "Error drafting daily market report physical: %s",
            type(e).__name__,
            exc_info=build_safe_exc_info(e, summary=f"daily_runner:{type(e).__name__}", exc_cls=SafeDiagnosticError),
        )
        return state.fail_run(generator, sb, reason=f"exception:{type(e).__name__}", unknown=True, msg=f"Failed to draft daily market report ({type(e).__name__}).")
