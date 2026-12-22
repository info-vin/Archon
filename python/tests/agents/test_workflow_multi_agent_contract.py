"""Zero-token contract tests for multi-agent Supervisor vs single-agent MarketBot dispatch."""

from src.agents.workflow.state import SharedState
from src.server.services.agents.dispatcher import (
    DefaultLLMStrategy,
    SupervisorStrategy,
    agent_dispatcher,
)
from src.server.services.shared_constants import AgentUUIDs


def test_supervisor_routes_to_supervisor_strategy() -> None:
    strategy = agent_dispatcher.get_strategy(
        AgentUUIDs.SUPERVISOR,
        {"title": "Marketing Data Deep Dive", "description": "Analyze funnel conversion."},
    )
    assert isinstance(strategy, SupervisorStrategy)


def test_marketbot_general_task_routes_to_single_agent_strategy() -> None:
    strategy = agent_dispatcher.get_strategy(
        AgentUUIDs.MARKET_BOT,
        {"title": "Marketing Data Deep Dive", "description": "Analyze funnel conversion."},
    )
    assert isinstance(strategy, DefaultLLMStrategy)
    assert not isinstance(strategy, SupervisorStrategy)


def test_workflow_state_has_bounded_max_steps() -> None:
    state = SharedState()
    assert state.max_steps == 10
