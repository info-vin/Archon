"""WorkflowEngine HTTP bridge, in-process fallback, and completion handlers for AgentService."""

from collections.abc import Awaitable, Callable
from typing import Any

from ..config.logfire_config import get_logger
from .shared_constants import TaskFeatureEnum

AwardXpFn = Callable[[str, dict[str, Any], str], Awaitable[None]]


class _TaskPersistError(RuntimeError):
    """Raised when persisting a finished workflow task fails; must not trigger fallback Telegram."""


def format_fallback_header(err_msg: str) -> str:
    """Format a user-facing warning header for fallback Daily summaries."""
    clean_err = " ".join(str(err_msg or "Unknown error").split())[:160]
    if "timeout" in clean_err.lower() or "超時" in clean_err or "時限" in clean_err:
        return "⚠️ **【注意】多 Agent 協同討論未能在時限內收斂 (Fallback 降級報告)**"
    return f"⚠️ **【注意】多 Agent 協同執行失敗：{clean_err} (Fallback 降級報告)**"


def _build_daily_usage_audit(
    tracker: Any,
    *,
    workflow_usage_unconfirmed: list[str] | None,
    workflow_usage_events_count: int,
    workflow_reported_events: int,
    workflow_reported_cost_usd: float | None,
    is_in_process: bool,
) -> dict[str, Any]:
    """Combine workflow + gate usage receipts into an explicit Daily usage_audit payload."""
    for reason in workflow_usage_unconfirmed or []:
        tracker.mark_unconfirmed(None, str(reason))
    if is_in_process:
        if len(tracker.records) == 0:
            tracker.mark_unconfirmed(None, "no_report_llm_usage_recorded")
        summary = tracker.summary()
        return {
            "total_calls": summary["total_calls"],
            "cost_usd": summary["cost_usd"],
            "cost_status": summary["cost_status"],
            "usage_confirmed": summary["usage_confirmed"],
            "unconfirmed_reasons": summary["unconfirmed_reasons"],
        }

    if workflow_usage_events_count <= 0 and len(tracker.records) == 0:
        tracker.mark_unconfirmed(None, "no_report_llm_usage_recorded")
    elif workflow_usage_events_count > 0:
        if workflow_reported_events < workflow_usage_events_count:
            tracker.mark_unconfirmed(None, "usage_events_unreported")
        if workflow_reported_cost_usd is None:
            tracker.mark_unconfirmed(None, "workflow_cost_unknown")

    summary = tracker.summary()
    confirmed = bool(summary["usage_confirmed"])
    local_cost = float(summary["cost_usd"]) if confirmed and isinstance(summary["cost_usd"], (int, float)) else 0.0
    remote_cost = float(workflow_reported_cost_usd) if confirmed and isinstance(workflow_reported_cost_usd, (int, float)) else 0.0
    return {
        "total_calls": int(summary["total_calls"]) + max(0, workflow_reported_events),
        "cost_usd": round(local_cost + remote_cost, 6) if confirmed else None,
        "cost_status": "confirmed" if confirmed else "unknown",
        "usage_confirmed": confirmed,
        "unconfirmed_reasons": summary["unconfirmed_reasons"],
    }


async def handle_workflow_success(
    *,
    task_id: str,
    agent_id: str,
    task_type: str | None,
    task_title: str,
    task_data: dict[str, Any],
    final_result: Any,
    messages: list[Any],
    step_count: int,
    award_xp_fn: AwardXpFn,
    source_label: str = "",
    workflow_usage_unconfirmed: list[str] | None = None,
    workflow_usage_events_count: int = 0,
    workflow_reported_events: int = 0,
    workflow_reported_cost_usd: float | None = None,
    usage_tracker: Any = None,
    is_in_process: bool = False,
) -> None:
    """Persist agent output, run Daily quality gate writeback, and dispatch completion notifications."""
    from .projects.task_service import task_service

    logger = get_logger(__name__)
    save_payload = {"content": final_result, "messages": messages, "step_count": step_count}
    save_ok, save_res = await task_service.save_agent_output(task_id, save_payload, agent_id)
    if not save_ok:
        err_detail = save_res.get("error", "Unknown error") if isinstance(save_res, dict) else save_res
        logger.error(
            "WorkflowEngine: Failed to save agent output for task %s (%s); aborting completion.",
            task_id,
            err_detail,
        )
        raise _TaskPersistError(f"Failed to save agent output for task {task_id}: {err_detail}")

    if task_type == TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value:
        from .report_service import report_service
        from .token_usage_service import ReceiptUsageTracker, receipt_usage_scope

        logger.info(
            f"ReportService: Dispatching finished Daily Executive Summary{source_label} to Telegram for task {task_id}"
        )
        tracker = usage_tracker if usage_tracker is not None else ReceiptUsageTracker()
        with receipt_usage_scope(run_id=task_id, batch_id=None, tracker=tracker):
            gated_daily, passed, audit = await report_service.enforce_daily_quality_gate_with_audit(
                str(final_result), str(task_data.get("description", ""))
            )
        usage_audit = _build_daily_usage_audit(
            tracker,
            workflow_usage_unconfirmed=workflow_usage_unconfirmed,
            workflow_usage_events_count=workflow_usage_events_count,
            workflow_reported_events=workflow_reported_events,
            workflow_reported_cost_usd=workflow_reported_cost_usd,
            is_in_process=is_in_process,
        )
        upd_ok, upd_res = await task_service.update_task(
            task_id,
            {
                "description": gated_daily,
                "status": "done" if passed else "review",
                "metadata": {
                    "quality_audit": audit,
                    "held_for_review": not passed,
                    "usage_audit": usage_audit,
                },
            },
        )
        if not upd_ok:
            err_detail = upd_res.get("error", "Unknown error") if isinstance(upd_res, dict) else upd_res
            logger.error(
                "ReportService: Failed to persist Daily quality audit for task %s (%s); skipping XP & Telegram.",
                task_id,
                err_detail,
            )
            raise _TaskPersistError(f"Failed to persist Daily report task {task_id}: {err_detail}")
        if passed:
            await award_xp_fn(agent_id, task_data, gated_daily)
            await report_service.send_summary_telegram(
                title_prefix="Daily", content=gated_daily, task_id=task_id
            )
        else:
            logger.warning(f"ReportService: Daily task {task_id} held for review (score={audit['final_score']}).")
    else:
        from .system.telegram_bot_gateway import telegram_bot_gateway

        upd_ok, upd_res = await task_service.update_task(task_id, {"status": "done"})
        if not upd_ok:
            err_detail = upd_res.get("error", "Unknown error") if isinstance(upd_res, dict) else upd_res
            logger.error("WorkflowEngine: Failed to persist completion status for task %s (%s).", task_id, err_detail)
            raise _TaskPersistError(f"Failed to persist task {task_id}: {err_detail}")
        await award_xp_fn(agent_id, task_data, str(final_result))
        await telegram_bot_gateway.notify_task_completion(
            task_id=task_id, task_title=task_title, content=str(final_result), success=True
        )


async def handle_workflow_failure(
    *,
    task_id: str,
    task_type: str | None,
    task_data: dict[str, Any],
    log_label: str,
    fallback_header: str,
) -> None:
    """Mark task failed and emit a fallback Daily report when applicable."""
    from .projects.task_service import task_service

    logger = get_logger(__name__)
    await task_service.update_task(task_id, {"status": "failed"})
    if task_type == TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value:
        from .report_service import report_service

        logger.warning(f"{log_label}. Dispatching fallback summary to Telegram for task {task_id}")
        fallback_content = (
            f"{fallback_header}\n\n"
            f"以下為今日系統收集之原始指標與運營摘要：\n\n"
            f"{task_data.get('description', '無可用描述')}"
        )
        await report_service.send_summary_telegram(
            title_prefix="Daily (Fallback)", content=fallback_content, task_id=task_id
        )


async def run_workflow_engine_task(
    *,
    task_id: str,
    task_data: dict[str, Any],
    agent_id: str,
    award_xp_fn: AwardXpFn,
) -> None:
    """Bridge execution to the isolated archon-agents WorkflowEngine container with in-process fallback."""
    import httpx

    from ..schemas.settings import NetworkConfig
    from .settings_service import SettingsService

    logger = get_logger(__name__)
    task_feature = task_data.get("feature")
    task_title = task_data.get("title", "")
    task_type = TaskFeatureEnum.GENERAL.value

    if task_feature == TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY:
        task_type = TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value
    elif task_feature == TaskFeatureEnum.MARKETING_DATA_DEEP_DIVE:
        task_type = TaskFeatureEnum.MARKETING_DATA_DEEP_DIVE.value
    elif "Marketing Data Deep Dive" in task_title or "行銷數據" in task_title:  # 合法
        task_type = TaskFeatureEnum.MARKETING_DATA_DEEP_DIVE.value
    elif "[Daily Report]" in task_title or "[Daily]" in task_title:  # 合法
        task_type = TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value

    prompt = f"Task: {task_title}\n\nDetails: {task_data.get('description', '')}"

    try:
        net_config = NetworkConfig.model_validate(SettingsService().get_all_settings())
        agents_url = net_config.agents_service_url
    except Exception:
        agents_url = NetworkConfig().agents_service_url

    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.post(
                f"{agents_url}/agents/workflow/run",
                json={"prompt": prompt, "context": {"task_type": task_type, "task_id": task_id}},
            )
            response.raise_for_status()
            data = response.json()

            if data.get("success"):
                meta = data.get("metadata") or {}
                raw_unconf = meta.get("usage_unconfirmed_reasons")
                raw_cost = meta.get("reported_cost_usd")
                await handle_workflow_success(
                    task_id=task_id, agent_id=agent_id, task_type=task_type,
                    task_title=task_title, task_data=task_data,
                    final_result=data.get("result", ""),
                    messages=meta.get("messages", []), step_count=meta.get("step_count", 0),
                    award_xp_fn=award_xp_fn,
                    workflow_usage_unconfirmed=list(raw_unconf) if isinstance(raw_unconf, list) else [],
                    workflow_usage_events_count=int(meta.get("usage_events_count") or 0),
                    workflow_reported_events=int(meta.get("reported_usage_events") or 0),
                    workflow_reported_cost_usd=float(raw_cost) if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool) else None,
                    is_in_process=False,
                )
            else:
                err_msg = data.get("error", "Unknown workflow error")
                logger.error(f"WorkflowEngine failed: {err_msg}")
                await handle_workflow_failure(
                    task_id=task_id, task_type=task_type, task_data=task_data,
                    log_label="WorkflowEngine failed for Daily Summary",
                    fallback_header=format_fallback_header(str(err_msg)),
                )
    except httpx.RequestError as net_err:
        logger.warning(
            f"WorkflowEngine HTTP bridge ({agents_url}) unreachable ({net_err}). "
            f"Activating In-Process WorkflowEngine Fallback..."
        )
        try:
            from src.agents.checkpoint_manager import AgentCheckpointManager
            from src.agents.workflow.engine import WorkflowEngine

            from .token_usage_service import ReceiptUsageTracker, TokenUsageService, receipt_usage_scope

            inproc_tracker = ReceiptUsageTracker()

            async def _in_process_usage_reporter(ev: dict[str, Any]) -> None:
                await TokenUsageService.log_usage(
                    request_id=str(ev["request_id"]),
                    model=str(ev["model"]),
                    provider=str(ev.get("provider") or "google"),
                    input_tokens=int(ev["input_tokens"]),
                    output_tokens=int(ev["output_tokens"]),
                    context_type=str(ev["context_type"]),
                    run_id=ev.get("run_id") or task_id,
                )

            with receipt_usage_scope(run_id=task_id, batch_id=None, tracker=inproc_tracker):
                wf_result = await WorkflowEngine().run_workflow(
                    prompt,
                    task_type=task_type,
                    conversation_id=task_id,
                    checkpoint_mgr=AgentCheckpointManager(),
                    usage_reporter=_in_process_usage_reporter,
                )
            if wf_result.get("success"):
                raw_unconf = wf_result.get("usage_unconfirmed_reasons")
                await handle_workflow_success(
                    task_id=task_id, agent_id=agent_id, task_type=task_type,
                    task_title=task_title, task_data=task_data,
                    final_result=wf_result.get("final_result", ""),
                    messages=wf_result.get("messages", []), step_count=wf_result.get("step_count", 0),
                    award_xp_fn=award_xp_fn, source_label=" (In-Process Fallback)",
                    workflow_usage_unconfirmed=list(raw_unconf) if isinstance(raw_unconf, list) else [],
                    workflow_usage_events_count=int(wf_result.get("usage_events_count") or 0),
                    workflow_reported_events=int(wf_result.get("reported_usage_events") or 0),
                    usage_tracker=inproc_tracker,
                    is_in_process=True,
                )
                return
            err_msg = wf_result.get("error", "Unknown in-process workflow error")
            logger.error(f"In-process WorkflowEngine failed: {err_msg}")
            await handle_workflow_failure(
                task_id=task_id, task_type=task_type, task_data=task_data,
                log_label="In-process WorkflowEngine failed for Daily Summary",
                fallback_header=format_fallback_header(str(err_msg)),
            )
        except _TaskPersistError:
            raise
        except Exception as in_proc_err:
            logger.error(f"In-process WorkflowEngine execution failed: {in_proc_err}")
            await handle_workflow_failure(
                task_id=task_id, task_type=task_type, task_data=task_data,
                log_label="In-process WorkflowEngine exception",
                fallback_header="⚠️ **【注意】多 Agent 服務執行異常 (Fallback 降級報告)**",
            )
    except _TaskPersistError:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in WorkflowEngine execution: {e}")
        await handle_workflow_failure(
            task_id=task_id, task_type=task_type, task_data=task_data,
            log_label="WorkflowEngine unexpected error",
            fallback_header="⚠️ **【注意】系統執行異常 (Fallback 降級報告)**",
        )
