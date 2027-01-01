"""
Phase 5.1.0: Agent Dispatcher & Strategy Pattern
Resolves the 'God Method' coupling in agent_service.py by encapsulating
different agent execution behaviors into independent strategies.
"""

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from src.server.config.logfire_config import get_logger
from src.server.config.model_ssot import SYSTEM_MODELS
from src.server.services.agent_registry import get_agent_config
from src.server.services.crawling.crawling_service import CrawlingService
from src.server.services.credential_service import credential_service
from src.server.services.llm.base import LLMContextType
from src.server.services.llm.clients import get_llm_client
from src.server.services.projects.task_service import task_service
from src.server.services.shared_constants import AgentUUIDs
from src.server.services.system.rate_limiter import GlobalThrottler
from src.server.utils import get_supabase_client

logger = get_logger(__name__)


class BaseAgentStrategy(ABC):
    @abstractmethod
    async def execute(self, task_id: str, task_data: dict[str, Any], agent_id: str, agent_service: Any) -> None:
        """Executes the specific strategy for the given agent and task."""
        pass


class SupervisorStrategy(BaseAgentStrategy):
    """Routes the task to the isolated archon-agents WorkflowEngine container."""

    async def execute(self, task_id: str, task_data: dict[str, Any], agent_id: str, agent_service: Any) -> None:
        logger.info(f"🌉 Strategy: Routing task '{task_id}' to WorkflowEngine (Supervisor).")
        # Leverage the existing HTTP bridge method in AgentService for now
        await agent_service._run_workflow_engine_task(task_id, task_data, agent_id)


class LibrarianDirectStrategy(BaseAgentStrategy):
    """Bypasses LLM and directly triggers the crawling pipeline if the description is empty."""

    async def execute(self, task_id: str, task_data: dict[str, Any], agent_id: str, agent_service: Any) -> None:
        logger.info(f"[{agent_id}] Strategy: Direct crawler pipeline triggered for empty description")
        try:
            target_id = task_data["crawler_target_id"]
            supabase = get_supabase_client()
            from src.server.repositories.base_repository import BaseRepository
            repo = BaseRepository(supabase)
            success, res = repo.execute_query(
                supabase.table("archon_crawler_targets").select("*").eq("id", target_id),
                "Fetch crawler target"
            )
            if not success or not res.get("data"):
                raise ValueError(f"Crawler target {target_id} not found")
            target = res["data"][0]

            crawler = CrawlingService()
            await crawler.orchestrate_crawl(
                {
                    "url": target["target_url"],
                    "max_depth": target.get("max_depth", 2),
                    "user_role": "system_admin",
                }
            )
            output_msg = f"Direct crawler pipeline started for {target['target_url']}"
            await task_service.update_task(task_id, {"status": "done"})
            await agent_service._award_agent_xp(agent_id, task_data, output_msg)
        except Exception as e:
            logger.error(f"Direct crawl failed: {e}")
            await task_service.update_task(task_id, {"status": "failed"})


class DefaultLLMStrategy(BaseAgentStrategy):
    """The traditional single-turn LLM execution via Google GenAI."""

    async def execute(self, task_id: str, task_data: dict[str, Any], agent_id: str, agent_service: Any) -> None:
        config = get_agent_config(agent_id)
        if not config:
            logger.error(f"Agent '{agent_id}' not found.")
            await task_service.update_task(task_id, {"status": "failed"})
            return

        task_desc = task_data.get("description", "No description provided.")
        messages = [
            {"role": "system", "content": config["system_prompt"]},
            {"role": "user", "content": f"Task: {task_data['title']}\n\nDetails: {task_desc}"},
        ]

        # Physical Synchronization: Fetch dynamic tools from MCP (Phase 4.6.19)
        all_mcp_tools = []
        if agent_service.mcp_client:
            all_mcp_tools = await agent_service.mcp_client.list_tools()
            logger.info(f"Dynamic Tool Discovery: Synced {len(all_mcp_tools)} tools from MCP.")

        agent_tools_list: list[str] = list(config.get("tools") or [])
        agent_tools = []
        for t in all_mcp_tools:
            if hasattr(t, "name") and t.name in agent_tools_list:
                tool_dict = t.model_dump(by_alias=True)
                agent_tools.append({
                    "type": "function",
                    "function": {
                        "name": tool_dict["name"],
                        "description": tool_dict.get("description", ""),
                        "parameters": tool_dict.get("inputSchema", {})
                    }
                })

        tools_param = agent_tools if agent_tools else None

        try:
            admin_api_key = await credential_service.get_credential(
                "GEMINI_API_KEY"
            ) or await credential_service.get_credential("GOOGLE_API_KEY")

            tier = config.get("model_tier", "lite")
            model_key = "DEFAULT_PRO" if tier == "pro" else "DEFAULT_TEXT"
            active_model = SYSTEM_MODELS[model_key]

            await GlobalThrottler.wait_for_capacity(tier=tier)

            async with get_llm_client(api_key=admin_api_key, context_type=LLMContextType.AGENT_DISPATCH) as client:
                logger.info(
                    f"Generating content using SDK for model {active_model} with {len(agent_tools_list)} tools."
                )

                response = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=active_model, messages=messages, tools=tools_param
                    ),
                    timeout=300
                )
                res_msg = response.choices[0].message
                max_tool_iterations = 3
                iteration = 0
                executed_tool_summaries: list[str] = []

                while (
                    getattr(res_msg, "tool_calls", None)
                    and agent_service.mcp_client
                    and iteration < max_tool_iterations
                ):
                    iteration += 1
                    messages.append(res_msg)
                    tool_results = await agent_service.tool_executor.handle_tool_calls(
                        res_msg.tool_calls, agent_id=agent_id
                    )
                    for tr in tool_results:
                        if isinstance(tr, dict) and tr.get("content"):
                            executed_tool_summaries.append(str(tr["content"])[:500])
                    messages.extend(tool_results)
                    next_tools = tools_param if iteration < max_tool_iterations else None
                    final_response = await asyncio.wait_for(
                        client.chat.completions.create(
                            model=active_model, messages=messages, tools=next_tools
                        ),
                        timeout=300
                    )
                    res_msg = final_response.choices[0].message

                final_output = res_msg.content
                if not final_output and executed_tool_summaries:
                    synthesis_messages = [
                        *messages,
                        {
                            "role": "user",
                            "content": "請根據上述工具執行結果，提供完整、結構化的繁體中文總結報告（不可留空）。",
                        },
                    ]
                    synth_response = await asyncio.wait_for(
                        client.chat.completions.create(
                            model=active_model, messages=synthesis_messages
                        ),
                        timeout=300,
                    )
                    final_output = synth_response.choices[0].message.content

                if not final_output:
                    if executed_tool_summaries:
                        final_output = "工具執行完成，結果摘要：\n" + "\n".join(executed_tool_summaries)
                    else:
                        final_output = f"已完成任務：{task_data.get('title', task_id)}"

                # Save output first, then mark done & award XP only if persistence succeeds
                save_payload = {"content": final_output}
                save_ok, save_res = await task_service.save_agent_output(task_id, save_payload, agent_id)
                if not save_ok:
                    err_detail = save_res.get("error", "Unknown error") if isinstance(save_res, dict) else save_res
                    raise _DispatcherPersistError(f"Failed to save agent output for task {task_id}: {err_detail}")

                upd_ok, upd_res = await task_service.update_task(task_id, {"status": "done"})
                if not upd_ok:
                    err_detail = upd_res.get("error", "Unknown error") if isinstance(upd_res, dict) else upd_res
                    raise _DispatcherPersistError(f"Failed to update DefaultLLMStrategy task {task_id}: {err_detail}")

                await agent_service._award_agent_xp(agent_id, task_data, final_output)

                from src.server.services.system.telegram_bot_gateway import telegram_bot_gateway

                await telegram_bot_gateway.notify_task_completion(
                    task_id=task_id, task_title=str(task_data.get("title", "")), content=str(final_output), success=True
                )

        except _DispatcherPersistError:
            raise
        except Exception as e:
            logger.error(f"Error executing DefaultLLMStrategy: {e}", exc_info=True)
            await task_service.update_task(task_id, {"status": "failed"})



class _DispatcherPersistError(RuntimeError):
    """Raised when task_service.update_task fails inside a strategy; must not report success or award XP."""


class DailyMarketReportStrategy(BaseAgentStrategy):
    """Phase 5.1.5: Executes the Daily Market Intelligence blog drafting pipeline."""

    async def execute(self, task_id: str, task_data: dict[str, Any], agent_id: str, agent_service: Any) -> None:
        logger.info(f"[{agent_id}] Strategy: Daily Market Report pipeline triggered for task {task_id}")
        try:
            from src.server.services.client_manager import get_supabase_client
            from src.server.services.marketing.blog_daily_outcomes import resolve_blog_strategy_outcome
            from src.server.services.marketing.content_handler import ContentHandler

            handler = ContentHandler(get_supabase_client())
            output_msg = await handler.blog_generator.draft_daily_market_report_physical(task_id, task_data)
            outcome_info = resolve_blog_strategy_outcome(
                output_msg,
                getattr(handler.blog_generator, "last_run_result", None),
                getattr(handler.blog_generator, "last_skip_reasons", None),
            )

            from src.server.services.projects.task_service import task_service
            update_fields: dict[str, Any] = {
                "status": outcome_info["task_status"],
                "metadata": outcome_info["metadata_patch"],
            }

            upd_ok, upd_res = await task_service.update_task(task_id, update_fields)
            if not upd_ok:
                err_detail = upd_res.get("error", "Unknown error") if isinstance(upd_res, dict) else upd_res
                logger.error("DailyMarketReportStrategy: Failed to update task %s (%s); skipping XP.", task_id, err_detail)
                raise _DispatcherPersistError(f"Failed to persist DailyMarketReportStrategy task {task_id}: {err_detail}")

            save_ok, save_res = await task_service.save_agent_output(task_id, outcome_info["output_payload"], agent_id)
            if not save_ok:
                err_detail = save_res.get("error", "Unknown error") if isinstance(save_res, dict) else save_res
                logger.error("DailyMarketReportStrategy: Failed to save agent output for task %s (%s); skipping XP.", task_id, err_detail)
                raise _DispatcherPersistError(f"Failed to save DailyMarketReportStrategy output for task {task_id}: {err_detail}")
            if not outcome_info["award_xp"]:
                return
            await agent_service._award_agent_xp(agent_id, task_data, output_msg)

        except _DispatcherPersistError:
            raise
        except Exception as e:
            logger.error(f"Error executing DailyMarketReportStrategy: {e}", exc_info=True)
            from src.server.services.projects.task_service import task_service
            await task_service.update_task(task_id, {"status": "failed"})


class DraftFromLeadsStrategy(BaseAgentStrategy):
    """Phase 5.1.1: Executes the blog drafting pipeline from lead parameters."""

    async def execute(self, task_id: str, task_data: dict[str, Any], agent_id: str, agent_service: Any) -> None:
        logger.info(f"[{agent_id}] Strategy: Blog drafting pipeline triggered for task {task_id}")
        try:
            # 1. Extract lead_ids from metadata or description
            lead_ids = task_data.get("metadata", {}).get("lead_ids", [])
            if not lead_ids:
                # Fallback to description parsing if metadata column not present
                desc = task_data.get("description", "")
                if "[PARAM:LEAD_IDS:" in desc:
                    params = desc.split("[PARAM:LEAD_IDS:")[1].split("]")[0]
                    lead_ids = params.split(",")

            if not lead_ids:
                raise ValueError("No lead_ids found in task parameters.")

            # 2. Call the physical handler
            from src.server.services.marketing.blog_daily_outcomes import resolve_blog_strategy_outcome
            from src.server.services.marketing.content_handler import ContentHandler

            handler = ContentHandler(get_supabase_client())
            output_msg = await handler.draft_from_leads_physical(task_id, lead_ids)
            outcome_info = resolve_blog_strategy_outcome(
                output_msg,
                getattr(handler.blog_generator, "last_run_result", None),
                getattr(handler.blog_generator, "last_skip_reasons", None),
            )
            update_fields: dict[str, Any] = {
                "status": outcome_info["task_status"],
                "metadata": outcome_info["metadata_patch"],
            }

            # 3. Update task & save output details
            upd_ok, upd_res = await task_service.update_task(task_id, update_fields)
            if not upd_ok:
                err_detail = upd_res.get("error", "Unknown error") if isinstance(upd_res, dict) else upd_res
                logger.error("DraftFromLeadsStrategy: Failed to update task %s (%s); skipping XP.", task_id, err_detail)
                raise _DispatcherPersistError(f"Failed to persist DraftFromLeadsStrategy task {task_id}: {err_detail}")
            save_ok, save_res = await task_service.save_agent_output(task_id, outcome_info["output_payload"], agent_id)
            if not save_ok:
                err_detail = save_res.get("error", "Unknown error") if isinstance(save_res, dict) else save_res
                logger.error("DraftFromLeadsStrategy: Failed to save agent output for task %s (%s); skipping XP.", task_id, err_detail)
                raise _DispatcherPersistError(f"Failed to save DraftFromLeadsStrategy output for task {task_id}: {err_detail}")
            if not outcome_info["award_xp"]:
                return
            await agent_service._award_agent_xp(agent_id, task_data, output_msg)

        except _DispatcherPersistError:
            raise
        except Exception as e:
            logger.error(f"DraftFromLeadsStrategy failed: {e}")
            await task_service.update_task(task_id, {"status": "failed"})


class AgentDispatcher:
    """Routes tasks to the appropriate strategy based on agent_id and task_data."""

    def __init__(self) -> None:
        self._strategies: list[tuple[Any, BaseAgentStrategy]] = []
        self._default_strategy = DefaultLLMStrategy()

        # Register strategies (Condition function, Strategy instance)
        self.register_strategy(lambda a_id, t_data: a_id == AgentUUIDs.SUPERVISOR, SupervisorStrategy())

        self.register_strategy(
            lambda a_id, t_data: (
                a_id == AgentUUIDs.MARKET_BOT
                and (
                    "Daily Market Intelligence" in t_data.get("title", "")
                    or "Market Intelligence" in t_data.get("title", "")
                    or t_data.get("feature") == "content_marketing"
                )
            ),
            DailyMarketReportStrategy(),
        )
        self.register_strategy(
            lambda a_id, t_data: (
                a_id == AgentUUIDs.LIBRARIAN
                and t_data.get("crawler_target_id")
                and not t_data.get("description", "").strip()
            ),
            LibrarianDirectStrategy(),
        )
        self.register_strategy(
            lambda a_id, t_data: (
                a_id == AgentUUIDs.LIBRARIAN
                and t_data.get("crawler_target_id")
                and t_data.get("description", "").strip().lower() in ["periodic sync", "knowledge sync"]
            ),
            LibrarianDirectStrategy(),
        )
        self.register_strategy(
            lambda a_id, t_data: (
                a_id == AgentUUIDs.MARKET_BOT
                and (t_data.get("feature") == "blog_drafting" or "AI Draft from Leads" in t_data.get("title", ""))
            ),
            DraftFromLeadsStrategy(),
        )

    def register_strategy(self, condition_func: Callable[..., bool], strategy: BaseAgentStrategy) -> None:
        self._strategies.append((condition_func, strategy))

    def get_strategy(self, agent_id: str, task_data: dict[str, Any]) -> BaseAgentStrategy:
        from src.server.services.scheduler.utils import normalize_agent_identity

        canonical_id, _ = normalize_agent_identity(agent_id)
        for condition_func, strategy in self._strategies:
            if condition_func(canonical_id, task_data) or condition_func(agent_id, task_data):
                return strategy
        return self._default_strategy


agent_dispatcher = AgentDispatcher()
