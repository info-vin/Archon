"""
Report Service (Phase 5.9.5: L2 Code Governance Refactoring)
Handles business data context gathering, Map-Reduce workflows, and periodic summaries.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict, cast
from zoneinfo import ZoneInfo

from supabase import Client

from src.server.config.logfire_config import get_logger
from src.server.repositories.base_repository import BaseRepository
from src.server.services.report_context import (
    LeadRecordDTO,
    fetch_leads_context,
    fetch_logs_context,
    fetch_tasks_context,
    fetch_token_context,
    format_lead_line,
)
from src.server.services.shared_constants import AgentUUIDs, PromptNameEnum

logger = get_logger(__name__)
CST = ZoneInfo("Asia/Taipei")


class SummaryLogDetailsDTO(TypedDict):
    type: str
    status: NotRequired[str | None]
    input_tokens: NotRequired[int | None]
    output_tokens: NotRequired[int | None]
    model: NotRequired[str | None]


class ReportService(BaseRepository):
    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client)

    def _format_lead_line(self, lead: LeadRecordDTO) -> str:
        return format_lead_line(lead)

    def _get_leads_context(self, cutoff_date: str) -> str:
        return fetch_leads_context(self, cutoff_date)

    def _get_token_context(self, cutoff_date: str) -> str:
        return fetch_token_context(self, cutoff_date)

    def _get_logs_context(self, cutoff_date: str) -> str:
        return fetch_logs_context(self, cutoff_date)

    def _get_tasks_context(self, cutoff_date: str) -> str:
        return fetch_tasks_context(self, cutoff_date)

    async def gather_report_context(self, days: int) -> str:
        """Gathers database metrics and events from the last N days to ground periodic summaries."""
        logger.info(f"📊 Gathering report context for the past {days} day(s)...")
        try:
            now = datetime.now(UTC)
            cutoff_date = (now - timedelta(days=days)).isoformat()

            leads_summary = self._get_leads_context(cutoff_date)
            token_summary = self._get_token_context(cutoff_date)
            logs_summary = self._get_logs_context(cutoff_date)
            tasks_summary = self._get_tasks_context(cutoff_date)

            from src.server.services.prompt_service import prompt_service

            prompt_template = prompt_service.get_prompt("REPORT_CONTEXT_PROMPT")
            return prompt_template.format(
                end_date_str=now.strftime('%Y-%m-%d'), start_date_str=(now - timedelta(days=days)).strftime('%Y-%m-%d'),
                days=days, leads_summary=leads_summary, token_summary=token_summary,
                logs_summary=logs_summary, tasks_summary=tasks_summary,
            )
        except Exception as e:
            logger.error(f"Failed to gather report context: {e}", exc_info=True)
            from src.server.services.prompt_service import prompt_service
            return prompt_service.get_prompt("REPORT_CONTEXT_FALLBACK")

    async def _create_summary_task_and_log(
        self, days: int, title_prefix: str, task_desc: str,
        log_details: SummaryLogDetailsDTO | dict[str, Any],
        auto_complete: bool = False, dispatch_agent: bool = False, feature: str | None = None,
        quality_audit: dict[str, Any] | None = None,
    ) -> None:
        import asyncio

        from src.server.services.projects.task_service import task_service
        from src.server.services.scheduler.utils import get_default_project_id

        p_id = get_default_project_id(self.supabase_client, "Failed to get projects")
        if not p_id:
            logger.warning(f"ReportService: No projects found to attach {title_prefix} summary task.")
            return
        assignee_id = AgentUUIDs.SUPERVISOR
        end_date = datetime.now(CST)
        start_date = end_date - timedelta(days=days)
        task_title = f"[{title_prefix}] Executive Summary ({start_date.strftime('%Y-%m-%d')} ~ {end_date.strftime('%Y-%m-%d')})"
        dedup_ok, dedup_res = self.execute_query(
            self.supabase_client.table("archon_tasks")  # 合法
            .select("id, status")
            .eq("title", task_title)
            .neq("status", "failed")
            .limit(1),
            "Check existing summary task",
            require_data=False,
        )
        existing_tasks = dedup_res.get("data") if dedup_ok and isinstance(dedup_res, dict) else None
        if isinstance(existing_tasks, list) and existing_tasks:
            logger.info(
                f"⏭️ ReportService: Skipping duplicate {title_prefix} summary; existing task {existing_tasks[0].get('id')}"
            )
            return

        success, tr = await task_service.create_task(
            project_id=p_id, title=task_title, description=task_desc, assignee_id=assignee_id, feature=feature
        )
        if success:
            task_id = tr["task"]["id"]
            update_payload: dict[str, Any] = {}
            if quality_audit is not None:
                update_payload["metadata"] = {
                    "quality_audit": quality_audit,
                    "held_for_review": not bool(quality_audit.get("passed", True)),
                }
            if auto_complete:
                update_payload["status"] = "done"
            elif quality_audit is not None and not quality_audit.get("passed", True):
                update_payload["status"] = "review"
            if update_payload:
                await asyncio.sleep(0)
                await task_service.update_task(task_id, update_payload)
            logger.info(f"✅ ReportService: Created {title_prefix} Executive Summary task {task_id}.")
            details_out = dict(cast(dict[str, Any], log_details))
            if quality_audit is not None:
                details_out["quality_audit"] = quality_audit
            insert_query = self.supabase_client.table("archon_logs").insert( # 合法
                {
                    "source": "report-service", "level": "INFO",
                    "message": f"{title_prefix} Executive Summary processed. Task: {task_id}",
                    "details": details_out,
                }
            )
            self.execute_query(insert_query, "Failed to record summary log")
            if not dispatch_agent and (quality_audit is None or quality_audit.get("passed", True)):
                await self.send_summary_telegram(
                    title_prefix=title_prefix, content=task_desc, task_id=task_id, start_date=start_date, end_date=end_date
                )
        else:
            error_msg = f"ReportService: Failed to create {title_prefix} summary task."
            logger.error(f"❌ {error_msg} Task service returned success=False.")
            raise Exception(error_msg)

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
        telegram_msg = (
            f"<b>{header}</b>\n{date_str}{body_html}\n\n"
            f'👉 完整數據與儀表板請至 Admin UI 查看：<a href="{dashboard_url}">點擊前往</a>'
        )
        is_sent = await telegram_service.send_message(
            telegram_msg, parse_mode="HTML", record_delivery=title_prefix.startswith("Daily")
        )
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
                if raw_focus and isinstance(raw_focus, str) and raw_focus.strip():
                    steering_focus = raw_focus.strip()
                else:
                    steering_focus = SchedulerConfig.model_validate(all_settings).management_steering_focus
        except Exception as conf_err:
            logger.warning(f"ReportService: Failed to parse SchedulerConfig for steering focus: {conf_err}")

        if steering_focus and steering_focus.strip():
            context_md += f"\n\n### 🎯 管理者戰略關注焦點 (Management Steering Focus)\n{steering_focus.strip()}\n"
        return context_md

    async def generate_daily_executive_summary(self) -> None:
        """Triggers Star-topology Group Chat for Daily Executive Summary."""
        logger.info("📊 ReportService: Triggering Daily Executive Summary (Group Chat)...")
        try:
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
        self, *, sys_prompt_key: str, context_text: str, draft: str, min_score: int, score: int, reasons: list[str], label: str
    ) -> str | None:
        """Perform a single targeted Gemini rewrite when a summary misses its quality gate."""
        try:
            from google import genai
            from google.genai import types

            from src.server.config.model_ssot import SYSTEM_MODELS
            from src.server.services.llm.gemini_client import generate_content_with_fallback
            from src.server.services.prompt_service import prompt_service

            sys_p = prompt_service.get_prompt(sys_prompt_key)
            rewrite_prompt = (
                f"原始數據上下文：\n{context_text}\n\n初稿報告：\n{draft}\n\n"
                f"[品質門禁退回（目前 {score}/{min_score} 分）— 請一次改寫補齊以下缺口，嚴禁出現「未追蹤」]：\n"
                + "; ".join(reasons)
            )
            rw_resp = await generate_content_with_fallback(
                model=SYSTEM_MODELS["DEFAULT_TEXT"],
                contents=rewrite_prompt,
                config=types.GenerateContentConfig(system_instruction=sys_p),
                client_cls=genai.Client,
                context_label=label,
            )
            return rw_resp.text.strip() if rw_resp.text else None
        except Exception as rw_err:
            logger.warning(f"ReportService: Quality rewrite ({label}) failed: {rw_err}")
            return None

    async def run_two_layer_report_gate(
        self,
        *,
        content: str,
        context_text: str,
        l1_score_fn: Any,
        min_score: int,
        max_rewrite_attempts: int,
        sys_prompt_key: str,
        label: str,
        enable_fact_judge: bool = True,
    ) -> tuple[str, bool, dict[str, Any]]:
        """Delegate 4-stage Format->Fact->Repair+KeepBetter->Audit gate to report_guardrail."""
        from src.server.core.health import get_build_sha
        from src.server.services.report_guardrail import run_two_layer_report_gate as _run_gate

        return await _run_gate(
            content=content,
            context_text=context_text,
            l1_score_fn=l1_score_fn,
            rewrite_fn=lambda draft, score, reasons: self._rewrite_summary_once(
                sys_prompt_key=sys_prompt_key,
                context_text=context_text,
                draft=draft,
                min_score=min_score,
                score=score,
                reasons=reasons,
                label=label,
            ),
            min_score=min_score,
            max_rewrite_attempts=max_rewrite_attempts,
            label=label,
            enable_fact_judge=enable_fact_judge,
            git_sha=get_build_sha(),
        )

    async def enforce_daily_quality_gate_with_audit(
        self, content: str, context_text: str = ""
    ) -> tuple[str, bool, dict[str, Any]]:
        """Score Daily Executive Summary (>= 85) with L1+L2 gate and return audit payload."""
        from src.server.schemas.wbr_settings import DailyReportConfig
        from src.server.services.guardrail_service import GuardrailService
        from src.server.services.settings_service import load_settings_model

        cfg = load_settings_model(DailyReportConfig, self.supabase_client)
        return await self.run_two_layer_report_gate(
            content=content,
            context_text=context_text,
            l1_score_fn=lambda txt: GuardrailService.score_daily_report(txt, context_text=context_text, config=cfg),
            min_score=cfg.daily_min_send_score,
            max_rewrite_attempts=cfg.daily_max_rewrite_attempts,
            sys_prompt_key=PromptNameEnum.WORKFLOW_SUPERVISOR_DAILY.value,
            label="ReportService.daily_quality_rewrite",
        )

    async def enforce_daily_quality_gate(self, content: str, context_text: str = "") -> str:
        """Score Daily Executive Summary (>= 85) and trigger 1 targeted rewrite if below threshold."""
        best_text, _, _ = await self.enforce_daily_quality_gate_with_audit(content, context_text=context_text)
        return best_text

    async def _enforce_map_reduce_quality_gate(
        self, title_prefix: str, output_str: str, context_md: str
    ) -> tuple[str, bool, dict[str, Any] | None]:
        """Enforce >= 95 two-layer quality gate for Weekly WBR and Monthly MBR summaries."""
        if "Top Cost Drivers:" not in context_md or title_prefix not in ("Weekly", "Monthly"):
            return output_str, True, None

        from src.server.schemas.wbr_settings import MonthlyReportConfig, WBRBenchmarkConfig
        from src.server.services.guardrail_service import GuardrailService
        from src.server.services.settings_service import load_settings_model

        if title_prefix == "Weekly":
            w_cfg = load_settings_model(WBRBenchmarkConfig, self.supabase_client)
            min_score, max_rw = w_cfg.wbr_min_send_score, w_cfg.wbr_max_rewrite_attempts
            score_fn = lambda txt: GuardrailService.score_wbr_report(txt, context_text=context_md, config=w_cfg)  # noqa: E731
        else:
            m_cfg = load_settings_model(MonthlyReportConfig, self.supabase_client)
            min_score, max_rw = m_cfg.monthly_min_send_score, m_cfg.monthly_max_rewrite_attempts
            score_fn = lambda txt: GuardrailService.score_monthly_report(txt, context_text=context_md, config=m_cfg)  # noqa: E731

        return await self.run_two_layer_report_gate(
            content=output_str,
            context_text=context_md,
            l1_score_fn=score_fn,
            min_score=min_score,
            max_rewrite_attempts=max_rw,
            sys_prompt_key=PromptNameEnum.MAP_REDUCE_SUPERVISOR_PROMPT.value,
            label=f"ReportService.{title_prefix.lower()}_quality_rewrite",
        )

    async def _execute_map_reduce_summary(self, days: int, title_prefix: str, prompt_key: str) -> None:
        logger.info(f"📊 ReportService: Triggering {title_prefix} (Map-Reduce)...")
        try:
            from src.agents.workflow.engine_beta_graph import BetaState, beta_graph
            from src.agents.workflow.state import SharedState
            from src.server.services.prompt_service import prompt_service
            from src.server.services.report_enrichment_service import report_enrichment_service

            context_md = self._inject_steering_focus(await report_enrichment_service.inject_nexus_oracle_insights(await self.gather_report_context(days)))

            state = BetaState(shared=SharedState())
            state.worker_targets = ["sales", "marketing", "system"] # 合法
            state.worker_prompts = {
                "sales": PromptNameEnum.MAP_REDUCE_ALICE_PROMPT,
                "marketing": PromptNameEnum.MAP_REDUCE_BOB_PROMPT,
                "system": PromptNameEnum.MAP_REDUCE_SYSTEM_PROMPT,
            }
            state.reducer_prompt_name = PromptNameEnum.MAP_REDUCE_SUPERVISOR_PROMPT
            state.shared.messages = [{"role": "user", "content": prompt_service.get_prompt(prompt_key).replace("{context_md}", context_md)}]

            logger.info(f"📊 ReportService: Executing beta_graph Map-Reduce for {title_prefix} summary...")
            run_result: Any = await beta_graph.run(deps=None, state=state)
            output = run_result.output if hasattr(run_result, "output") else run_result
            output_str = str(output or "").strip()
            if not output_str or output_str.startswith("Failed to generate summary"):
                raise RuntimeError(f"{title_prefix} Executive Summary generation failed: {output_str[:240]}")

            output_str, auto_complete, quality_audit = await self._enforce_map_reduce_quality_gate(
                title_prefix, output_str, context_md
            )
            task_desc = await report_enrichment_service.attach_podcast_audio(output_str)

            log_type = f"{title_prefix.lower().replace(' ', '_')}_executive_summary"
            log_details: SummaryLogDetailsDTO = {
                "type": log_type, "input_tokens": state.shared.input_tokens,
                "output_tokens": state.shared.output_tokens, "model": state.shared.model_used,
            }
            await self._create_summary_task_and_log(
                days=days, title_prefix=title_prefix, task_desc=task_desc, log_details=log_details,
                auto_complete=auto_complete, quality_audit=quality_audit,
            )
        except Exception as e:
            logger.error(f"💥 ReportService: {title_prefix} Executive Summary generation failed: {e}", exc_info=True)
            raise e

    async def generate_weekly_executive_summary(self) -> None:
        await self._execute_map_reduce_summary(7, "Weekly", "WEEKLY_EXECUTIVE_SUMMARY")

    async def generate_monthly_executive_summary(self) -> None:
        await self._execute_map_reduce_summary(30, "Monthly", "MONTHLY_EXECUTIVE_SUMMARY")


report_service = ReportService()
