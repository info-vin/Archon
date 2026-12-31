from __future__ import annotations

import logging
import os

from pydantic_ai import Agent
from pydantic_graph import BaseNode, End, GraphRunContext

from src.server.services.shared_constants import PromptNameEnum, TaskFeatureEnum, WorkflowStatusEnum

from .a2a_handoff import parse_handoff_directive, resolve_direct_handoff
from .state import SharedState
from .supervisor_router import route_supervisor_step
from .utils import (
    _accumulate_usage,
    _build_pruned_history,
    _get_output,
    _run_agent_with_retry,
    propose_code_fix,
    read_code_file,
)

logger = logging.getLogger(__name__)


_SUPERVISOR_NODE_ALIASES: dict[str, str] = {  # 合法
    "bob": "marketbot",
    "MarketBot": "marketbot",
    "DevBot": "devbot",
    "Summary": "summary",
    "Librarian": "librarian",
    "David": "david",
}
_DAILY_SUMMARY_ROLES = frozenset({"marketbot", "devbot", "summary", "librarian", "david", "bob"})  # 合法
_DAILY_HISTORY_ROLES = frozenset({"MarketBot", "DevBot", "Summary", "Bob"})  # 合法


def _resolve_supervisor_model() -> str:
    model_name = os.getenv("SUPERVISOR_AGENT_MODEL")
    if model_name:
        return model_name
    from src.server.config.model_ssot import SYSTEM_MODELS

    return SYSTEM_MODELS.get("SUPERVISOR_MODEL", SYSTEM_MODELS["DEFAULT_PRO"]).replace("models/", "")


def _load_workflow_routing(task_type: str | None) -> tuple[str, dict[str, str]]:
    prompt_key = PromptNameEnum.WORKFLOW_SUPERVISOR_GENERAL
    node_routing = {
        "marketbot": "MarketBotNode",
        "librarian": "LibrarianNode",
        "summary": "SummaryNode",
        "devbot": "DevBotNode",
        "david": "DavidNode",
    }
    try:
        from src.server.repositories.base_repository import BaseRepository
        from src.server.utils import get_supabase_client

        supabase = get_supabase_client()
        repo = BaseRepository(supabase)
        success, res = repo.execute_query(
            supabase.table("archon_workflow_flows").select("*"),
            "Failed to load workflow config",
        )
        if success and res.get("data"):
            target_key = (task_type or "").lower().replace(" ", "").replace("_", "")
            for flow in res["data"]:
                wf_type = str(flow.get("workflow_type", "")).lower().replace(" ", "").replace("_", "")
                if wf_type == target_key:
                    prompt_key = flow.get("supervisor_prompt_name", prompt_key)
                    db_routing = flow.get("node_routing")
                    if isinstance(db_routing, dict):
                        node_routing.update(db_routing)
                    break
    except Exception as e:
        logger.warning(f"Failed to load dynamic workflow config from DB: {e}")
    return prompt_key, node_routing


def _apply_daily_anti_recursion(next_step: str, state: SharedState) -> str | None:
    is_daily = (state.task_type or "").lower().replace(" ", "").replace("_", "") == "dailyexecutivesummary"
    if not is_daily or not state.messages or next_step not in _DAILY_SUMMARY_ROLES:
        return next_step
    last_role = state.messages[-1].get("role")
    if last_role != next_step and last_role not in _DAILY_HISTORY_ROLES:
        return next_step
    logger.warning(
        f"⚠️ [Supervisor] Detected consecutive routing to '{next_step}' in Daily Summary. Auto-advancing workflow..."
    )
    if next_step in ("marketbot", "bob"):
        return "devbot"
    if next_step == "devbot":
        return "summary"
    if next_step == "summary":
        return None
    return next_step


def _build_supervisor_target(
    next_step: str, node_routing: dict[str, str], state: SharedState
) -> MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]:
    if next_step == "end":
        state.final_result = "Workflow completed successfully."
        return End(state.final_result)
    if next_step == "human":
        state.final_result = "Escalated to human review."
        return End(state.final_result)

    normalized = _SUPERVISOR_NODE_ALIASES.get(next_step, next_step)
    target_node_name = node_routing.get(normalized)
    node_factories: dict[str, type[MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode]] = {
        "MarketBotNode": MarketBotNode,
        "LibrarianNode": LibrarianNode,
        "SummaryNode": SummaryNode,
        "DevBotNode": DevBotNode,
        "DavidNode": DavidNode,
    }
    factory = node_factories.get(target_node_name or "")
    if factory:
        return factory()
    state.final_result = f"Error: Unknown decision {normalized} or unmapped node {target_node_name}"
    return End(state.final_result)


# --- 2. Supervisor Node (The Brain) ---
class SupervisorNode(BaseNode[SharedState, None, str]):
    async def run(
        self, ctx: GraphRunContext[SharedState]
    ) -> MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]:
        ctx.state.step_count += 1
        logger.info(f"🕸️ [Supervisor] Step {ctx.state.step_count}/{ctx.state.max_steps}")

        if ctx.state.step_count > ctx.state.max_steps:
            logger.warning("🚫 [Supervisor] Max recursion reached. Tripping circuit breaker.")
            ctx.state.final_result = "Circuit Breaker Tripped: Needs Human Review"
            return End(ctx.state.final_result)

        from src.server.services.prompt_service import prompt_service

        model_name = _resolve_supervisor_model()
        prompt_key, node_routing = _load_workflow_routing(ctx.state.task_type)

        system_prompt = prompt_service.get_prompt(
            prompt_key, "You are Charlie, the Supervisor. Please answer."
        )

        history_text = _build_pruned_history(ctx.state.messages)
        try:
            decision = await route_supervisor_step(
                ctx_state=ctx.state,
                model_name=model_name,
                system_prompt=system_prompt,
                history_text=history_text,
                node_routing=node_routing,
                agent_cls=Agent,
                run_agent_fn=_run_agent_with_retry,
                get_output_fn=_get_output,
                accumulate_usage_fn=_accumulate_usage,
            )
            logger.info(f"🧠 [Supervisor] Decision: {decision.next_node} (Reason: {decision.reasoning})")

            guarded_step = _apply_daily_anti_recursion(decision.next_node, ctx.state)
            if guarded_step is None:
                ctx.state.final_result = "Workflow completed successfully."
                return End(ctx.state.final_result)
            return _build_supervisor_target(guarded_step, node_routing, ctx.state)

        except Exception as e:
            logger.error(f"Supervisor error: {e}", exc_info=True)
            ctx.state.final_result = f"Supervisor Error: {str(e)}"
            return End(ctx.state.final_result)


# --- 3. Worker Nodes (The Muscle) ---
type WorkerNextNode = SupervisorNode | MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]


def _instantiate_next_node(next_key: str, state: SharedState) -> WorkerNextNode:
    if next_key == "end":
        state.final_result = "Workflow completed successfully."
        state.status = WorkflowStatusEnum.COMPLETED.value
        return End(state.final_result)
    factories: dict[str, type[SupervisorNode | MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode]] = {
        "marketbot": MarketBotNode, "librarian": LibrarianNode, "summary": SummaryNode,
        "devbot": DevBotNode, "david": DavidNode,
    }
    return factories.get(next_key, SupervisorNode)()


async def _run_generic_worker(
    ctx: GraphRunContext[SharedState],
    role_name: str,
    prompt_key: str,
    default_prompt: str,
    task_instruction: str,
) -> WorkerNextNode:
    logger.info(f"🛠️ [{role_name}] Executing task...")
    model_name = os.getenv("WORKER_AGENT_MODEL")
    if not model_name:
        from src.server.config.model_ssot import SYSTEM_MODELS

        model_name = SYSTEM_MODELS["DEFAULT_TEXT"].replace("models/", "")

    from src.server.services.prompt_service import prompt_service

    system_prompt = prompt_service.get_prompt(prompt_key, default_prompt)
    agent = Agent(model=model_name, system_prompt=system_prompt)
    history_text = _build_pruned_history(ctx.state.messages)

    handoff_target: str | None = None
    handoff_reason: str | None = None
    try:
        res = await _run_agent_with_retry(agent, f"{task_instruction}\n{history_text}", ctx.state, model_name)
        _accumulate_usage(ctx.state, res, model_name, stage=role_name.lower())
        cleaned, handoff_target, handoff_reason = parse_handoff_directive(str(_get_output(res)))
        ctx.state.messages.append({"role": role_name.lower(), "content": cleaned})
    except Exception as e:
        logger.error(f"{role_name} error: {e}")
        ctx.state.messages.append({"role": role_name.lower(), "content": f"Error: {e}"})

    next_key = resolve_direct_handoff(role_name.lower(), handoff_target, handoff_reason, ctx.state)
    return _instantiate_next_node(next_key, ctx.state)


class MarketBotNode(BaseNode[SharedState, None, str]):
    async def run(
        self, ctx: GraphRunContext[SharedState]
    ) -> SupervisorNode | MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]:
        task_type = ctx.state.task_type
        prompt_key = (
            PromptNameEnum.WORKFLOW_STRATEGIST_BOB if task_type == TaskFeatureEnum.MARKETING_DATA_DEEP_DIVE else PromptNameEnum.WORKFLOW_WORKER_MARKETBOT
        )
        is_daily = (task_type or "").lower().replace(" ", "").replace("_", "") == "dailyexecutivesummary"
        task_instruction = (
            "請針對對話歷史中的商業開發線索（含當日新增與待跟進 Qualified 潛客庫存之具體企業名稱與轉型痛點）以及行銷部落格文章管線進行商務分析（注意：Alice 為業務開發、Bob 為內容行銷，請勿顛倒角色，亦勿代替其他成員發言）："
            if is_daily
            else "Based on history, provide the marketing copy."
        )
        return await _run_generic_worker(
            ctx,
            "MarketBot",
            prompt_key,
            "You are a marketing copywriter. Be concise.",
            task_instruction,
        )


class LibrarianNode(BaseNode[SharedState, None, str]):
    async def run(
        self, ctx: GraphRunContext[SharedState]
    ) -> SupervisorNode | MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]:
        logger.info("🛠️ [Librarian] Executing task...")
        model_name = os.getenv("WORKER_AGENT_MODEL")
        if not model_name:
            from src.server.config.model_ssot import SYSTEM_MODELS

            model_name = SYSTEM_MODELS["DEFAULT_TEXT"].replace("models/", "")

        from src.agents.rag_agent import RagAgent, RagDependencies

        # Instantiate RagAgent which already has RAG tools registered
        rag_agent_wrapper = RagAgent(model=model_name)
        # Get the underlying PydanticAI agent to use with our retry helper
        agent = rag_agent_wrapper._agent

        # Setup dependencies for RAG tools
        deps = RagDependencies(match_count=3)

        history_text = _build_pruned_history(ctx.state.messages)

        handoff_target: str | None = None
        handoff_reason: str | None = None
        try:
            # Phase 5.1.4: Hunter Mode - Librarian can now crawl external sites if internal search is insufficient
            instruction = (
                "Extract facts from history by searching available knowledge.\n"
                "If the internal knowledge base does not contain the required information, "
                "or if the user provides a specific URL, use the web_crawl_tool to get the latest data."
            )
            res = await _run_agent_with_retry(agent, f"{instruction}\n{history_text}", ctx.state, model_name, deps=deps)
            _accumulate_usage(ctx.state, res, model_name, stage="librarian")
            cleaned, handoff_target, handoff_reason = parse_handoff_directive(str(_get_output(res)))

            # Phase 5.1.4: Citation Transparency - Pass collected citations to state
            ctx.state.messages.append(
                {"role": "librarian", "content": cleaned, "citations": deps.collected_citations}
            )
        except Exception as e:
            logger.error(f"Librarian error: {e}")
            ctx.state.messages.append({"role": "librarian", "content": f"Error: {e}"})

        next_key = resolve_direct_handoff("librarian", handoff_target, handoff_reason, ctx.state)
        return _instantiate_next_node(next_key, ctx.state)


class SummaryNode(BaseNode[SharedState, None, str]):
    async def run(
        self, ctx: GraphRunContext[SharedState]
    ) -> SupervisorNode | MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]:
        task_type = ctx.state.task_type
        is_daily = (task_type or "").lower().replace(" ", "").replace("_", "") == "dailyexecutivesummary"
        task_instruction = (
            "請將團隊討論與指標數據，彙整為具備 Markdown 表格與比率公式定義的專業每日執行摘要："
            if is_daily
            else "Summarize the conversation and metrics into the requested structured report format:"
        )
        return await _run_generic_worker(
            ctx,
            "Summary",
            PromptNameEnum.WORKFLOW_WORKER_SUMMARY,
            "You summarize the team discussion into a professional Executive Summary with structured Markdown tables and metric definitions.",
            task_instruction,
        )


class DevBotNode(BaseNode[SharedState, None, str]):
    async def run(
        self, ctx: GraphRunContext[SharedState]
    ) -> SupervisorNode | MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]:
        task_type = ctx.state.task_type
        is_daily = (task_type or "").lower().replace(" ", "").replace("_", "") == "dailyexecutivesummary"
        task_instruction = (
            "請針對對話歷史中昨日的系統健康狀態、API 警告、token 消耗及估計成本進行技術分析（請直接輸出 Markdown 表格與分析結論，禁止輸出 Python 程式碼區塊）："
            if is_daily
            else "Task from Supervisor:"
        )
        return await _run_generic_worker(
            ctx, "DevBot", PromptNameEnum.WORKFLOW_SCIENTIST_DEVBOT, "You are DevBot, a data scientist.", task_instruction
        )


class DavidNode(BaseNode[SharedState, None, str]):
    async def run(
        self, ctx: GraphRunContext[SharedState]
    ) -> SupervisorNode | MarketBotNode | LibrarianNode | SummaryNode | DevBotNode | DavidNode | End[str]:
        logger.info("🛠️ [David] Thinking about code changes...")
        model_name = os.getenv("WORKER_AGENT_MODEL")
        if not model_name:
            from src.server.config.model_ssot import SYSTEM_MODELS

            model_name = SYSTEM_MODELS["DEFAULT_TEXT"].replace("models/", "")

        from src.server.services.prompt_service import prompt_service

        system_prompt = prompt_service.get_prompt(
            PromptNameEnum.WORKFLOW_DATA_DAVID,
            "You are David, the Senior Developer.",
        )

        agent = Agent(model=model_name, system_prompt=system_prompt, tools=[propose_code_fix, read_code_file])

        history_text = _build_pruned_history(ctx.state.messages)

        handoff_target: str | None = None
        handoff_reason: str | None = None
        try:
            res = await _run_agent_with_retry(
                agent,
                f"Review the history and use tools if needed to fix code or extract data.\n{history_text}",
                ctx.state,
                model_name,
            )
            _accumulate_usage(ctx.state, res, model_name, stage="david")
            cleaned, handoff_target, handoff_reason = parse_handoff_directive(str(_get_output(res)))
            ctx.state.messages.append({"role": "david", "content": cleaned})
        except Exception as e:
            logger.error(f"David error: {e}")
            ctx.state.messages.append({"role": "david", "content": f"Error: {e}"})

        next_key = resolve_direct_handoff("david", handoff_target, handoff_reason, ctx.state)
        return _instantiate_next_node(next_key, ctx.state)
