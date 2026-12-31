import logging
import uuid
from typing import Any

from pydantic_graph import Graph

from src.agents.checkpoint_manager import AgentCheckpointManager, CheckpointDTO
from src.server.services.shared_constants import WorkflowStatusEnum

from .nodes import DavidNode, DevBotNode, LibrarianNode, MarketBotNode, SummaryNode, SupervisorNode
from .state import SharedState
from .utils import _get_output

logger = logging.getLogger(__name__)

# --- 4. The Graph Orchestrator ---
workflow_graph = Graph(nodes=[SupervisorNode, MarketBotNode, LibrarianNode, SummaryNode, DevBotNode, DavidNode])

_START_NODE_MAP: dict[str, type[Any]] = {
    "supervisor": SupervisorNode,
    "marketbot": MarketBotNode,
    "librarian": LibrarianNode,
    "summary": SummaryNode,
    "devbot": DevBotNode,
    "david": DavidNode,
}


class WorkflowEngine:
    """Wrapper to run the graph, manage state, and persist/resume checkpoints."""

    async def _persist_checkpoint(
        self,
        checkpoint_mgr: AgentCheckpointManager | None,
        state: SharedState,
        agent_role: str,
        status: str,
    ) -> str | None:
        if checkpoint_mgr is None or not state.conversation_id:
            return None
        try:
            dto = CheckpointDTO(
                conversation_id=state.conversation_id,
                step_index=state.step_count,
                agent_role=agent_role,
                status=status,
                state_snapshot=state.model_dump(),
            )
            return await checkpoint_mgr.save_checkpoint(dto)
        except Exception as e:
            logger.warning(f"⚠️ Failed to persist workflow checkpoint ({state.conversation_id}): {e}")
            return None

    async def run_workflow(
        self,
        initial_prompt: str,
        task_type: str = "General",
        conversation_id: str | None = None,
        start_agent: str = "supervisor",
        checkpoint_mgr: AgentCheckpointManager | None = None,
        usage_reporter: Any = None,
    ) -> dict[str, Any]:
        conv_id = conversation_id or str(uuid.uuid4())
        state = SharedState(
            messages=[{"role": "user", "content": initial_prompt}],
            task_type=task_type,
            conversation_id=conv_id,
        )
        return await self._execute_graph(
            state, start_agent=start_agent, checkpoint_mgr=checkpoint_mgr, usage_reporter=usage_reporter
        )

    async def resume_from_checkpoint(
        self,
        conversation_id: str,
        checkpoint_mgr: AgentCheckpointManager | None = None,
    ) -> dict[str, Any]:
        """Restores SharedState from the latest Supabase checkpoint and resumes execution."""
        mgr = checkpoint_mgr or AgentCheckpointManager()
        dto = await mgr.load_latest_checkpoint(conversation_id)
        if not dto:
            return {
                "success": False,
                "error": f"No checkpoint found for conversation {conversation_id}",
                "step_count": 0,
                "messages": [],
                "conversation_id": conversation_id,
            }

        state = SharedState.model_validate(dto.state_snapshot)
        state.conversation_id = conversation_id
        state.status = WorkflowStatusEnum.RUNNING.value
        return await self._execute_graph(state, start_agent=dto.agent_role, checkpoint_mgr=mgr)

    async def _execute_graph(
        self,
        state: SharedState,
        start_agent: str = "supervisor",
        checkpoint_mgr: AgentCheckpointManager | None = None,
        usage_reporter: Any = None,
    ) -> dict[str, Any]:
        start_cls = _START_NODE_MAP.get(start_agent.lower().strip(), SupervisorNode)
        try:
            run_result = await workflow_graph.run(start_cls(), state=state)
            final_state = run_result.state

            # Per-call telemetry flush (never re-logs cumulative totals or already-logged Decisions API calls)
            try:
                if final_state.usage_events:
                    import asyncio

                    from .utils import _mark_unconfirmed, flush_usage_events

                    async def log_telemetry() -> None:
                        await flush_usage_events(final_state, reporter=usage_reporter)
                        logger.info("📊 Per-call token usage flushed via telemetry")

                    try:
                        await asyncio.wait_for(log_telemetry(), timeout=2.0)
                    except TimeoutError:
                        _mark_unconfirmed(final_state, "usage_flush_timeout")
                        logger.warning("⚠️ Telemetry logging timed out (2.0s limit).")
                    except Exception as tele_err:
                        _mark_unconfirmed(final_state, f"usage_flush_error:{type(tele_err).__name__}")
                        logger.warning(f"⚠️ Telemetry logging failed: {tele_err}")
                    if any(not ev.get("reported") for ev in final_state.usage_events):
                        _mark_unconfirmed(final_state, "usage_events_unreported")
            except Exception as e:
                from .utils import _mark_unconfirmed

                _mark_unconfirmed(final_state, f"usage_flush_error:{type(e).__name__}")
                logger.warning(f"⚠️ Failed to initiate background token logging: {e}")

            final_res_str = ""
            if final_state.final_result and "Workflow completed successfully" in final_state.final_result:
                # Extract the last message from a worker as the result
                for msg in reversed(final_state.messages):
                    if msg.get("role") in ["marketbot", "librarian", "summary", "devbot", "david"]:
                        final_res_str = msg.get("content", "")
                        break

            if not final_res_str:
                final_res_str = str(final_state.final_result or _get_output(run_result))

            is_success = (
                "Supervisor Error:" not in final_res_str
                and "Circuit Breaker Tripped:" not in final_res_str
                and not final_res_str.startswith("Error:")
            )
            error_msg = None
            if not is_success:
                error_msg = final_res_str

            final_state.status = (
                WorkflowStatusEnum.COMPLETED.value if is_success else WorkflowStatusEnum.FAILED.value
            )
            last_role = (
                str(final_state.messages[-1].get("role", "supervisor")) if final_state.messages else "supervisor"
            )
            await self._persist_checkpoint(checkpoint_mgr, final_state, last_role, final_state.status)

            reported_events = [ev for ev in final_state.usage_events if ev.get("reported")]
            remote_costs = [
                float(ev["cost_usd"])
                for ev in reported_events
                if isinstance(ev.get("cost_usd"), (int, float)) and not isinstance(ev.get("cost_usd"), bool)
            ]
            reported_cost_usd = (
                round(sum(remote_costs), 6)
                if reported_events
                and len(remote_costs) == len(reported_events)
                and not final_state.usage_unconfirmed_reasons
                else None
            )
            return {
                "success": is_success,
                "final_result": final_res_str if is_success else None,
                "error": error_msg,
                "step_count": final_state.step_count,
                "messages": final_state.messages,
                "conversation_id": final_state.conversation_id,
                "handoff_history": final_state.handoff_history,
                "usage_unconfirmed_reasons": list(final_state.usage_unconfirmed_reasons),
                "usage_events_count": len(final_state.usage_events),
                "reported_usage_events": len(reported_events),
                "reported_cost_usd": reported_cost_usd,
            }
        except Exception as e:
            logger.error(f"Workflow execution failed: {e}")
            state.status = WorkflowStatusEnum.FAILED.value
            await self._persist_checkpoint(checkpoint_mgr, state, start_agent, WorkflowStatusEnum.FAILED.value)
            return {
                "success": False,
                "error": str(e),
                "step_count": state.step_count,
                "messages": state.messages,
                "conversation_id": state.conversation_id,
                "handoff_history": state.handoff_history,
            }
