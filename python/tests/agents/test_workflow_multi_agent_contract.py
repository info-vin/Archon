"""Zero-token contract tests for multi-agent Supervisor vs single-agent MarketBot dispatch."""

import pytest

from src.agents.workflow.state import SharedState
from src.server.services.agents.dispatcher import (
    DefaultLLMStrategy,
    SupervisorStrategy,
    agent_dispatcher,
)
from src.server.services.shared_constants import AgentUUIDs

_WORKER_ROLES = frozenset({"marketbot", "devbot", "librarian", "summary", "david"})


def validate_multi_agent_output(
    expected_task_id: str,
    actual_task_id: str,
    messages: list[dict[str, str]],
) -> None:
    """Validate deterministic DB/API/DOM multi-agent chat contract."""
    if actual_task_id != expected_task_id:
        raise ValueError(f"task_id mismatch: expected={expected_task_id} actual={actual_task_id}")
    if not messages:
        raise ValueError("messages is empty")
    roles = [str(m.get("role", "")).lower() for m in messages if str(m.get("content", "")).strip()]
    if "supervisor" not in roles:
        raise ValueError("missing supervisor message")
    if not any(r in _WORKER_ROLES for r in roles):
        raise ValueError("missing worker message")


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


def test_multi_agent_output_accepts_supervisor_plus_worker() -> None:
    validate_multi_agent_output(
        expected_task_id="task-123",
        actual_task_id="task-123",
        messages=[
            {"role": "supervisor", "content": "Dispatching Q2 funnel analysis to MarketBot."},
            {"role": "marketbot", "content": "Conversion funnel report: 5% -> 12%."},
        ],
    )


@pytest.mark.parametrize(
    ("expected_id", "actual_id", "messages", "expected_err"),
    [
        ("task-1", "task-1", [], "messages is empty"),
        (
            "task-1",
            "task-1",
            [{"role": "marketbot", "content": "Single agent answer without supervisor."}],
            "missing supervisor message",
        ),
        (
            "task-1",
            "task-1",
            [{"role": "supervisor", "content": "Planning only, no worker executed."}],
            "missing worker message",
        ),
        (
            "task-1",
            "task-2",
            [
                {"role": "supervisor", "content": "Dispatching."},
                {"role": "marketbot", "content": "Done."},
            ],
            "task_id mismatch",
        ),
        (
            "task-1",
            "task-1",
            [
                {"role": "supervisor", "content": "   "},
                {"role": "marketbot", "content": "Single agent disguised with blank supervisor."},
            ],
            "missing supervisor message",
        ),
    ],
)
def test_multi_agent_output_rejects_invalid_contracts(
    expected_id: str,
    actual_id: str,
    messages: list[dict[str, str]],
    expected_err: str,
) -> None:
    with pytest.raises(ValueError, match=expected_err):
        validate_multi_agent_output(expected_id, actual_id, messages)
