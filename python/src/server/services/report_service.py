"""
Report Service (Phase 5.9.5: L2 Code Governance Refactoring)
Handles business data context gathering, Map-Reduce workflows, and periodic summaries.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict, cast
from zoneinfo import ZoneInfo

from supabase import Client

from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.services.report_context import (
    LeadRecordDTO,
    build_executive_outcome_summary,
    fetch_leads_context,
    fetch_logs_context,
    fetch_tasks_context,
    fetch_token_context,
    format_lead_line,
)
from src.server.services.report_facts import build_timeline_causality_section
from src.server.services.shared_constants import AgentUUIDs, PromptNameEnum

logger = get_logger(__name__)
CST = ZoneInfo("Asia/Taipei")


class SummaryLogDetailsDTO(TypedDict):
    type: str
    status: NotRequired[str | None]
    input_tokens: NotRequired[int | None]
    output_tokens: NotRequired[int | None]
    model: NotRequired[str | None]
    run_id: NotRequired[str | None]
    usage_summary: NotRequired[dict[str, Any] | None]


class ReportService(BaseRepository):
    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client)

    def _format_lead_line(self, lead: LeadRecordDTO) -> str:
        return format_lead_line(lead)

    def _get_leads_context(self, cutoff_date: str, *, days: int = 7, collector: dict[str, Any] | None = None) -> str:
        return fetch_leads_context(self, cutoff_date, days=days, collector=collector)

    def _get_token_context(self, cutoff_date: str, *, days: int = 7, collector: dict[str, Any] | None = None) -> str:
        return fetch_token_context(self, cutoff_date, days=days, collector=collector)

    def _get_logs_context(self, cutoff_date: str, *, collector: dict[str, Any] | None = None) -> str:
        return fetch_logs_context(self, cutoff_date, collector=collector)

    def _get_tasks_context(self, cutoff_date: str, *, days: int = 7) -> str:
        return fetch_tasks_context(self, cutoff_date, days=days)

    @staticmethod
    def _build_summary_window_and_title(days: int, title_prefix: str) -> tuple[datetime, datetime, str]:
        end_date = datetime.now(CST)
        start_date = end_date - timedelta(days=days)
        title = f"[{title_prefix}] Executive Summary ({start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')})"
        return start_date, end_date, title

    def _find_existing_summary_task_id(self, task_title: str) -> str | None:
        dedup_ok, dedup_res = self.execute_query(
            self.supabase_client.table("archon_tasks").select("id, status").eq("title", task_title).neq("status", "failed").limit(1),  # 合法
            "Check existing summary task", require_data=False,
        )
        if not dedup_ok:
            err = dedup_res.get("error", dedup_res) if isinstance(dedup_res, dict) else dedup_res
            raise RuntimeError(f"ReportService: Failed to check duplicate summary task '{task_title}': {err}")
        if not isinstance(dedup_res, dict) or not isinstance(dedup_res.get("data"), list):
            raise RuntimeError(f"ReportService: Malformed duplicate check response for '{task_title}'")
        existing = dedup_res["data"]
        if existing:
            return str(existing[0].get("id")) if isinstance(existing[0], dict) else str(existing[0])
        return None

    async def gather_report_context(self, days: int) -> str:
        """Gathers database metrics and events from the last N days to ground periodic summaries."""
        logger.info(f"📊 Gathering report context for the past {days} day(s)...")
        try:
            now = datetime.now(UTC)
            cutoff_date = (now - timedelta(days=days)).isoformat()
            collector: dict[str, Any] = {}
            leads_summary = self._get_leads_context(cutoff_date, days=days, collector=collector)
            token_summary = self._get_token_context(cutoff_date, days=days, collector=collector)
            logs_summary = self._get_logs_context(cutoff_date, collector=collector)
            tasks_summary = self._get_tasks_context(cutoff_date, days=days)

            from src.server.services.prompt_service import prompt_service

            base_context = prompt_service.get_prompt("REPORT_CONTEXT_PROMPT").format(
                end_date_str=now.strftime("%Y-%m-%d"), start_date_str=(now - timedelta(days=days)).strftime("%Y-%m-%d"),
                days=days, leads_summary=leads_summary, token_summary=token_summary,
                logs_summary=logs_summary, tasks_summary=tasks_summary,
            )
            extras = [build_executive_outcome_summary(collector, days)]
            if timeline := build_timeline_causality_section(collector.get("leads", []), collector.get("logs", [])):
                extras.append(timeline)
            return base_context + "\n\n" + "\n\n".join(extras)
        except Exception as e:
            logger.error(f"Failed to gather report context: {e}", exc_info=True)
            from src.server.services.prompt_service import prompt_service

            return prompt_service.get_prompt("REPORT_CONTEXT_FALLBACK")

    async def _create_summary_task_and_log(
        self, days: int, title_prefix: str, task_desc: str, log_details: SummaryLogDetailsDTO | dict[str, Any],
        auto_complete: bool = False, dispatch_agent: bool = False, feature: str | None = None,
        quality_audit: dict[str, Any] | None = None, usage_audit: dict[str, Any] | None = None,
    ) -> None:
        import asyncio

        from src.server.services.projects.task_service import task_service
        from src.server.services.scheduler.utils import get_default_project_id

        p_id = get_default_project_id(self.supabase_client, "Failed to get projects")
        if not p_id:
            logger.warning(f"ReportService: No projects found to attach {title_prefix} summary task.")
            return
        start_date, end_date, task_title = self._build_summary_window_and_title(days, title_prefix)
        if (existing_id := self._find_existing_summary_task_id(task_title)) is not None:
            logger.info(f"⏭️ ReportService: Skipping duplicate {title_prefix} summary; existing task {existing_id}")
            return

        success, tr = await task_service.create_task(
            project_id=p_id, title=task_title, description=task_desc, assignee_id=AgentUUIDs.SUPERVISOR, feature=feature
        )
        if not success:
            error_msg = f"ReportService: Failed to create {title_prefix} summary task."
            logger.error(f"❌ {error_msg} Task service returned success=False.")
            raise Exception(error_msg)

        task_id = tr["task"]["id"]
        update_payload: dict[str, Any] = {}
        meta_updates: dict[str, Any] = {}
        if quality_audit is not None:
            meta_updates["quality_audit"] = quality_audit
            meta_updates["held_for_review"] = not bool(quality_audit.get("passed", True))
        if usage_audit is not None:
            meta_updates["usage_audit"] = usage_audit
        if meta_updates:
            update_payload["metadata"] = meta_updates
        if auto_complete:
            update_payload["status"] = "done"
        elif quality_audit is not None and not quality_audit.get("passed", True):
            update_payload["status"] = "review"
        if update_payload:
            await asyncio.sleep(0)
            upd_ok, upd_res = await task_service.update_task(task_id, update_payload)
            if not upd_ok:
                err_detail = upd_res.get("error", "Unknown error") if isinstance(upd_res, dict) else upd_res
                error_msg = f"ReportService: Failed to update {title_prefix} summary task {task_id}: {err_detail}"
                logger.error(f"❌ {error_msg}")
                raise RuntimeError(error_msg)

        logger.info(f"✅ ReportService: Created {title_prefix} Executive Summary task {task_id}.")
        details_out = dict(cast(dict[str, Any], log_details))
        if quality_audit is not None:
            details_out["quality_audit"] = quality_audit
        self.execute_query(
            self.supabase_client.table("archon_logs").insert({  # 合法
                "source": "report-service", "level": "INFO",
                "message": f"{title_prefix} Executive Summary processed. Task: {task_id}", "details": details_out,
            }),
            "Failed to record summary log",
        )
        if not dispatch_agent and (quality_audit is None or quality_audit.get("passed", True)):
            await self.send_summary_telegram(
                title_prefix=title_prefix, content=task_desc, task_id=task_id, start_date=start_date, end_date=end_date
            )

    async def send_summary_telegram(
        self, title_prefix: str, content: str, task_id: str,
        start_date: datetime | None = None, end_date: datetime | None = None,
    ) -> bool:
        """Dispatches finished executive summary content to Telegram as clean HTML with Admin UI link."""
        from html import escape

        from src.server.schemas.settings import NetworkConfig
        from src.server.services.report_enrichment_service import report_enrichment_service
        from src.server.services.system.telegram_executive_card import dispatch_daily_action_bar
        from src.server.services.system.telegram_formatting import markdown_report_to_telegram_html
        from src.server.services.system.telegram_service import telegram_service

        frontend_url = NetworkConfig().frontend_url.rstrip("/")
        date_str = f"📅 區間: {start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')}\n\n" if start_date and end_date else ""
        header = escape(f"🚨 [Archon 系統通知] 星環 {title_prefix} 已產出", quote=False)
        body_html = markdown_report_to_telegram_html(content.strip())
        dashboard_url = escape(f"{frontend_url}/#/dashboard?taskId={task_id}", quote=True)
        telegram_msg = f'<b>{header}</b>\n{date_str}{body_html}\n\n👉 完整數據與儀表板請至 Admin UI 查看：<a href="{dashboard_url}">點擊前往</a>'
        is_sent = await telegram_service.send_message(telegram_msg, parse_mode="HTML", record_delivery=title_prefix.startswith("Daily"))
        if title_prefix == "Daily":
            await report_enrichment_service.dispatch_dual_voice_briefings(content)
            await dispatch_daily_action_bar(self.supabase_client)
        elif "Fallback" in title_prefix:
            await report_enrichment_service.trigger_emergency_voice_alert(content)
        return is_sent

    def _inject_steering_focus(self, context_md: str) -> str:
        """Appends Management Steering Focus from settings if configured."""
        from src.server.schemas.settings import SchedulerConfig
        from src.server.services.settings_service import SettingsService

        steering_focus: str | None = None
        try:
            all_settings = SettingsService(self.supabase_client).get_all_settings()
            if isinstance(all_settings, dict):
                raw_focus = all_settings.get("MANAGEMENT_STEERING_FOCUS")
                steering_focus = raw_focus.strip() if isinstance(raw_focus, str) and raw_focus.strip() else SchedulerConfig.model_validate(all_settings).management_steering_focus
        except Exception as conf_err:
            logger.warning(f"ReportService: Failed to parse SchedulerConfig for steering focus: {conf_err}")
        if steering_focus and steering_focus.strip():
            context_md += f"\n\n### 🎯 管理者戰略關注焦點 (Management Steering Focus)\n{steering_focus.strip()}\n"
        return context_md

    async def generate_daily_executive_summary(self) -> None:
        """Triggers Star-topology Group Chat for Daily Executive Summary."""
        logger.info("📊 ReportService: Triggering Daily Executive Summary (Group Chat)...")
        try:
            _, _, task_title = self._build_summary_window_and_title(1, "Daily")
            if (existing_id := self._find_existing_summary_task_id(task_title)) is not None:
                logger.info(f"⏭️ ReportService: Skipping duplicate Daily summary before gathering; existing task {existing_id}")
                return
            from src.server.services.prompt_service import prompt_service
            from src.server.services.shared_constants import TaskFeatureEnum

            context_md = self._inject_steering_focus(await self.gather_report_context(1))
            task_desc = prompt_service.get_prompt("DAILY_EXECUTIVE_SUMMARY_PROMPT").format(context_md=context_md)
            await self._create_summary_task_and_log(
                days=1, title_prefix="Daily", task_desc=task_desc,
                log_details={"type": "daily_executive_summary", "status": "dispatched"},
                dispatch_agent=True, feature=TaskFeatureEnum.DAILY_EXECUTIVE_SUMMARY.value,
            )
        except Exception as e:
            logger.error(f"💥 ReportService: Daily Executive Summary generation failed: {e}", exc_info=True)
            raise e

    async def _rewrite_summary_once(
        self, *, sys_prompt_key: str, context_text: str, draft: str, min_score: int,
        score: int, reasons: list[str], label: str, run_id: str | None = None,
    ) -> str | None:
        from src.server.services.report_guardrail import rewrite_summary_once

        return await rewrite_summary_once(
            sys_prompt_key=sys_prompt_key, context_text=context_text, draft=draft,
            min_score=min_score, score=score, reasons=reasons, label=label, run_id=run_id,
        )

    async def enforce_daily_quality_gate_with_audit(
        self, content: str, context_text: str = "", *, run_id: str | None = None
    ) -> tuple[str, bool, dict[str, Any]]:
        from src.server.services.report_guardrail import enforce_daily_report_gate

        return await enforce_daily_report_gate(
            supabase_client=self.supabase_client, content=content, context_text=context_text,
            rewrite_fn=self._rewrite_summary_once, run_id=run_id,
        )

    async def enforce_daily_quality_gate(self, content: str, context_text: str = "") -> str:
        best_text, _, _ = await self.enforce_daily_quality_gate_with_audit(content, context_text=context_text)
        return best_text

    async def _enforce_map_reduce_quality_gate(
        self, title_prefix: str, output_str: str, context_md: str, *, run_id: str | None = None
    ) -> tuple[str, bool, dict[str, Any]]:
        from src.server.services.report_guardrail import enforce_map_reduce_report_gate

        return await enforce_map_reduce_report_gate(
            supabase_client=self.supabase_client, title_prefix=title_prefix, output_str=output_str,
            context_md=context_md, rewrite_fn=self._rewrite_summary_once, run_id=run_id,
        )

    async def _execute_map_reduce_summary(self, days: int, title_prefix: str, prompt_key: str) -> None:
        if title_prefix not in ("Weekly", "Monthly"):
            raise ValueError(f"Unsupported map-reduce report type: {title_prefix!r}")
        logger.info(f"📊 ReportService: Triggering {title_prefix} (Map-Reduce)...")
        try:
            _, _, task_title = self._build_summary_window_and_title(days, title_prefix)
            if (existing_id := self._find_existing_summary_task_id(task_title)) is not None:
                logger.info(f"⏭️ ReportService: Skipping duplicate {title_prefix} summary before generation; existing task {existing_id}")
                return

            from src.agents.workflow.engine_beta_graph import BetaState, beta_graph
            from src.agents.workflow.state import SharedState
            from src.server.services.prompt_service import prompt_service
            from src.server.services.report_enrichment_service import report_enrichment_service
            from src.server.services.token_usage_service import (
                ReceiptUsageTracker,
                TokenUsageService,
                receipt_usage_scope,
            )

            period = title_prefix.lower()
            run_id, tracker = f"report-{period}-{uuid.uuid4().hex[:8]}", ReceiptUsageTracker()

            async def _in_process_usage_reporter(ev: dict[str, Any]) -> None:
                await TokenUsageService.log_usage(
                    request_id=str(ev["request_id"]), model=str(ev["model"]), provider=str(ev.get("provider") or "google"),
                    input_tokens=int(ev["input_tokens"]), output_tokens=int(ev["output_tokens"]),
                    context_type=str(ev["context_type"]), run_id=ev.get("run_id") or run_id,
                )

            with receipt_usage_scope(run_id=run_id, batch_id=None, tracker=tracker):
                context_md = self._inject_steering_focus(
                    await report_enrichment_service.inject_nexus_oracle_insights(await self.gather_report_context(days))
                )
                is_monthly = title_prefix == "Monthly"
                state = BetaState(
                    shared=SharedState(report_period=period, conversation_id=run_id),
                    worker_targets=["sales", "marketing", "system"],  # 合法
                    worker_prompts={
                        "sales": PromptNameEnum.MAP_REDUCE_ALICE_PROMPT,
                        "marketing": PromptNameEnum.MAP_REDUCE_BOB_PROMPT,
                        "system": PromptNameEnum.MAP_REDUCE_MONTHLY_SYSTEM_PROMPT if is_monthly else PromptNameEnum.MAP_REDUCE_SYSTEM_PROMPT,
                    },
                    reducer_prompt_name=PromptNameEnum.MAP_REDUCE_MONTHLY_SUPERVISOR_PROMPT if is_monthly else PromptNameEnum.MAP_REDUCE_SUPERVISOR_PROMPT,
                    report_period=period, run_id=run_id, usage_reporter=_in_process_usage_reporter,
                )
                state.shared.messages = [{"role": "user", "content": prompt_service.get_prompt(prompt_key).replace("{context_md}", context_md)}]

                logger.info(f"📊 ReportService: Executing beta_graph Map-Reduce for {title_prefix} summary...")
                run_result: Any = await beta_graph.run(deps=None, state=state)
                output_str = str(run_result.output if hasattr(run_result, "output") else run_result or "").strip()
                if not output_str or output_str.startswith("Failed to generate summary"):
                    raise RuntimeError(f"{title_prefix} Executive Summary generation failed: {output_str[:240]}")

                for reason in state.shared.usage_unconfirmed_reasons:
                    tracker.mark_unconfirmed(None, reason)
                output_str, auto_complete, quality_audit = await self._enforce_map_reduce_quality_gate(
                    title_prefix, output_str, context_md, run_id=run_id
                )
                task_desc = await report_enrichment_service.attach_podcast_audio(output_str) if auto_complete else output_str

            if len(tracker.records) == 0:
                tracker.mark_unconfirmed(None, "no_report_llm_usage_recorded")
            usage_summary = tracker.summary()
            log_details: SummaryLogDetailsDTO = {
                "type": f"{period.replace(' ', '_')}_executive_summary", "input_tokens": state.shared.input_tokens,
                "output_tokens": state.shared.output_tokens, "model": state.shared.model_used,
                "run_id": run_id, "usage_summary": usage_summary,
            }
            await self._create_summary_task_and_log(
                days=days, title_prefix=title_prefix, task_desc=task_desc, log_details=log_details,
                auto_complete=auto_complete, quality_audit=quality_audit, usage_audit=usage_summary,
            )
        except Exception as e:
            logger.error(f"💥 ReportService: {title_prefix} Executive Summary generation failed: {e}", exc_info=True)
            raise e

    async def generate_weekly_executive_summary(self) -> None:
        await self._execute_map_reduce_summary(7, "Weekly", "WEEKLY_EXECUTIVE_SUMMARY")

    async def generate_monthly_executive_summary(self) -> None:
        await self._execute_map_reduce_summary(30, "Monthly", "MONTHLY_EXECUTIVE_SUMMARY")


report_service = ReportService()
