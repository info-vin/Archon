"""Zero-token contract tests for multi-agent Supervisor vs single-agent MarketBot dispatch."""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.twin_scout import (  # noqa: E402
    extract_created_task_id,
    extract_latest_agent_output_from_attachments,
    reconcile_multi_agent_chat,
    validate_multi_agent_output,
)

from src.agents.workflow.state import SharedState  # noqa: E402
from src.server.services.agents.dispatcher import (  # noqa: E402
    DefaultLLMStrategy,
    SupervisorStrategy,
    agent_dispatcher,
)
from src.server.services.shared_constants import AgentUUIDs  # noqa: E402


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


def test_extract_created_task_id_requires_create_task_response_envelope() -> None:
    assert extract_created_task_id({"message": "Task created successfully", "task": {"id": "task-uuid-1"}}) == (
        "task-uuid-1"
    )
    for bad in (
        {"id": "flat-id-not-allowed"},
        {"message": "ok", "task": {}},
        {"message": "ok", "task": {"id": "   "}},
        {"message": "ok"},
        [],
    ):
        with pytest.raises(ValueError):
            extract_created_task_id(bad)


def test_extract_latest_agent_output_from_attachments_uses_latest_entry() -> None:
    attachments = [
        {
            "agent_id": "old",
            "timestamp": "2026-12-23T01:00:00Z",
            "output": {"messages": [{"role": "marketbot", "content": "old single"}]},
        },
        {
            "agent_id": "f0f00000-0000-0000-0000-000000000000",
            "timestamp": "2026-12-23T01:01:00Z",
            "output": {
                "messages": [
                    {"role": "supervisor", "content": "Dispatching."},
                    {"role": "marketbot", "content": "Final report."},
                ]
            },
        },
    ]
    latest = extract_latest_agent_output_from_attachments(attachments)
    assert isinstance(latest, dict)
    assert len(latest["messages"]) == 2
    assert latest["messages"][0]["role"] == "supervisor"
    assert extract_latest_agent_output_from_attachments([]) is None
    assert extract_latest_agent_output_from_attachments(None) is None


def test_reconcile_multi_agent_chat_passes_when_db_and_dom_match() -> None:
    db_row = {
        "id": "task-new-1",
        "attachments": [
            {
                "agent_id": "f0f00000-0000-0000-0000-000000000000",
                "output": {
                    "messages": [
                        {"role": "supervisor", "content": "Dispatching to MarketBot."},
                        {"role": "marketbot", "content": "Funnel report ready."},
                    ]
                },
            }
        ],
    }
    dom_messages = [
        {"task_id": "task-new-1", "role": "supervisor", "content": "Dispatching to MarketBot."},
        {"task_id": "task-new-1", "role": "marketbot", "content": "Funnel report ready."},
    ]
    verdict = reconcile_multi_agent_chat("task-new-1", db_row, "task-new-1", dom_messages)
    assert verdict.passed is True
    assert "multi_agent_verified task_id=task-new-1" in verdict.detail


@pytest.mark.parametrize(
    ("expected_id", "db_row", "dom_task_id", "dom_messages", "expected_snippet"),
    [
        ("task-new-1", None, "task-new-1", [], "multi_agent_db_missing"),
        (
            "task-new-1",
            {
                "id": "task-new-1",
                "attachments": [
                    {"output": {"messages": [{"role": "marketbot", "content": "No supervisor."}]}}
                ],
            },
            "task-new-1",
            [{"task_id": "task-new-1", "role": "marketbot", "content": "No supervisor."}],
            "multi_agent_db_invalid: missing supervisor message",
        ),
        (
            "task-new-1",
            {
                "id": "task-new-1",
                "agent_output": {
                    "messages": [
                        {"role": "supervisor", "content": "Wrong column ignored."},
                        {"role": "marketbot", "content": "Wrong column ignored."},
                    ]
                },
            },
            "task-new-1",
            [
                {"task_id": "task-new-1", "role": "supervisor", "content": "Wrong column ignored."},
                {"task_id": "task-new-1", "role": "marketbot", "content": "Wrong column ignored."},
            ],
            "multi_agent_db_invalid: messages is empty",
        ),
        (
            "task-new-1",
            {
                "id": "task-new-1",
                "attachments": [
                    {
                        "output": {
                            "messages": [
                                {"role": "supervisor", "content": "Dispatching."},
                                {"role": "marketbot", "content": "Report."},
                            ]
                        }
                    }
                ],
            },
            "task-old-9",
            [
                {"task_id": "task-old-9", "role": "supervisor", "content": "Old task bubble."},
                {"task_id": "task-old-9", "role": "marketbot", "content": "Old report."},
            ],
            "multi_agent_dom_invalid: task_id mismatch",
        ),
        (
            "task-new-1",
            {
                "id": "task-new-1",
                "attachments": [
                    {
                        "output": {
                            "messages": [
                                {"role": "supervisor", "content": "Dispatching."},
                                {"role": "marketbot", "content": "Report."},
                            ]
                        }
                    }
                ],
            },
            "task-new-1",
            [
                {"task_id": "task-new-1", "role": "supervisor", "content": "Dispatching."},
                {"task_id": "", "role": "marketbot", "content": "Missing bubble task ID."},
            ],
            "multi_agent_dom_missing_bubble_task_id",
        ),
        (
            "task-new-1",
            {
                "id": "task-new-1",
                "attachments": [
                    {
                        "output": {
                            "messages": [
                                {"role": "supervisor", "content": "Dispatching."},
                                {"role": "marketbot", "content": "Report."},
                            ]
                        }
                    }
                ],
            },
            "task-new-1",
            [
                {"task_id": "task-new-1", "role": "supervisor", "content": "Dispatching."},
                {"task_id": "task-old-9", "role": "marketbot", "content": "Foreign bubble."},
            ],
            "multi_agent_dom_foreign_bubble",
        ),
        (
            "task-new-1",
            {
                "id": "task-new-1",
                "attachments": [
                    {
                        "output": {
                            "messages": [
                                {"role": "supervisor", "content": "Dispatching."},
                                {"role": "marketbot", "content": "Report."},
                                {"role": "devbot", "content": "Metrics."},
                            ]
                        }
                    }
                ],
            },
            "task-new-1",
            [
                {"task_id": "task-new-1", "role": "supervisor", "content": "Dispatching."},
                {"task_id": "task-new-1", "role": "marketbot", "content": "Report."},
            ],
            "multi_agent_role_mismatch",
        ),
        (
            "task-new-1",
            {
                "id": "task-new-1",
                "attachments": [
                    {
                        "output": {
                            "messages": [
                                {"role": "supervisor", "content": "Dispatching."},
                                {"role": "marketbot", "content": "Report."},
                            ]
                        }
                    }
                ],
            },
            "task-new-1",
            [
                {"task_id": "task-new-1", "role": "supervisor", "content": "   "},
                {"task_id": "task-new-1", "role": "marketbot", "content": "Report."},
            ],
            "multi_agent_dom_invalid: missing supervisor message",
        ),
    ],
)
def test_reconcile_multi_agent_chat_rejects_invalid_cases(
    expected_id: str,
    db_row: dict[str, object] | None,
    dom_task_id: str,
    dom_messages: list[dict[str, object]],
    expected_snippet: str,
) -> None:
    verdict = reconcile_multi_agent_chat(expected_id, db_row, dom_task_id, dom_messages)
    assert verdict.passed is False
    assert expected_snippet in verdict.detail


@pytest.mark.asyncio
async def test_assignable_agents_enforces_archon_role_agents_without_leaking_supervisor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.server.services.agent_service import AgentService

    class _FakeRepo:
        def __init__(self, _supabase: object) -> None:
            pass

        def execute_query(self, _q: object, _ctx: str) -> tuple[bool, dict[str, object]]:
            return True, {
                "data": [
                    {"agent_key": "market-bot"},
                    {"agent_key": "librarian"},
                    {"agent_key": "dev-bot"},
                ]
            }

    class _FakeQuery:
        def select(self, *_a: object, **_kw: object) -> "_FakeQuery":
            return self

        def eq(self, *_a: object, **_kw: object) -> "_FakeQuery":
            return self

    class _FakeSupabase:
        def table(self, _name: str) -> _FakeQuery:
            return _FakeQuery()

    monkeypatch.setattr("src.server.utils.get_supabase_client", lambda: _FakeSupabase())
    monkeypatch.setattr("src.server.repositories.base_repository.BaseRepository", _FakeRepo)

    agents = await AgentService().get_assignable_agents(user_role="system_admin")
    ids = {str(a["id"]) for a in agents}
    assert AgentUUIDs.SUPERVISOR not in ids


# --- G9: Three false-positive cases that baseline 40788bd1 wrongly accepted ---


def test_g9_latest_plain_text_attachment_must_not_fallback_to_old_chat() -> None:
    db_row = {
        "id": "task-g9-1",
        "attachments": [
            {
                "agent_id": "f0f00000-0000-0000-0000-000000000000",
                "output": {
                    "messages": [
                        {"role": "supervisor", "content": "Old dispatch."},
                        {"role": "marketbot", "content": "Old report."},
                    ]
                },
            },
            {
                "agent_id": "f0f00000-0000-0000-0000-000000000000",
                "output": "Plain text final output.",
            },
        ],
    }
    dom_messages = [
        {"task_id": "task-g9-1", "role": "supervisor", "content": "Old dispatch."},
        {"task_id": "task-g9-1", "role": "marketbot", "content": "Old report."},
    ]
    verdict = reconcile_multi_agent_chat("task-g9-1", db_row, "task-g9-1", dom_messages)
    assert verdict.passed is False
    assert "multi_agent_db_invalid" in verdict.detail


def test_g9_rejects_null_non_string_and_non_dict_message_entries() -> None:
    db_row = {
        "id": "task-g9-2",
        "attachments": [
            {
                "output": {
                    "messages": [
                        {"role": "supervisor", "content": None},
                        {"role": "marketbot", "content": "Report."},
                    ]
                }
            }
        ],
    }
    dom_messages = [
        {"task_id": "task-g9-2", "role": "supervisor", "content": "DOM has text"},
        {"task_id": "task-g9-2", "role": "marketbot", "content": "Report."},
    ]
    verdict = reconcile_multi_agent_chat("task-g9-2", db_row, "task-g9-2", dom_messages)
    assert verdict.passed is False
    assert "multi_agent_db_invalid" in verdict.detail


def test_g9_rejects_stale_dom_content_with_same_task_and_roles() -> None:
    db_row = {
        "id": "task-g9-3",
        "attachments": [
            {
                "output": {
                    "messages": [
                        {"role": "supervisor", "content": "New dispatch: target 13%."},
                        {"role": "marketbot", "content": "New funnel: 5% -> 13%."},
                    ]
                }
            }
        ],
    }
    dom_messages = [
        {"task_id": "task-g9-3", "role": "supervisor", "content": "Old dispatch: target 3%."},
        {"task_id": "task-g9-3", "role": "marketbot", "content": "Old funnel: 5% -> 3%."},
    ]
    verdict = reconcile_multi_agent_chat("task-g9-3", db_row, "task-g9-3", dom_messages)
    assert verdict.passed is False
    assert "content_mismatch" in verdict.detail


def test_g9_accepts_markdown_newlines_and_duplicate_roles_when_content_matches() -> None:
    db_row = {
        "id": "task-g9-ok",
        "attachments": [
            {
                "output": {
                    "messages": [
                        {"role": "supervisor", "content": "**Step 1:**\nDispatch to MarketBot."},
                        {"role": "marketbot", "content": "- Rate: `5%`\n- Target: **12%**"},
                        {"role": "supervisor", "content": "Approved 12%."},
                    ]
                }
            }
        ],
    }
    dom_messages = [
        {"task_id": "task-g9-ok", "role": "supervisor", "content": "Step 1: Dispatch to MarketBot."},
        {"task_id": "task-g9-ok", "role": "marketbot", "content": "Rate: 5% Target: 12%"},
        {"task_id": "task-g9-ok", "role": "supervisor", "content": "Approved 12%."},
    ]
    verdict = reconcile_multi_agent_chat("task-g9-ok", db_row, "task-g9-ok", dom_messages)
    assert verdict.passed is True


@pytest.mark.parametrize(
    ("db_text", "dom_text", "expect_pass"),
    [
        ("2*3", "23", False),
        ("#123", "123", False),
        ("*重要*", "重要", True),
        ("_重要_", "重要", True),
        ("1. 第一項", "第一項", True),
        ("2*3*4", "234", True),
        ("50%", "**50%**", False),
        ("A <b>B</b>", "A <b>B</b>", True),
        ("A <b>B</b>", "A B", False),
        ("## 標題", "標題", True),
        ("[報表](https://example.org)", "報表", True),
        ("**50%**", "50%", True),
        ("50%", "51%", False),
    ],
)
def test_g9_markdown_normalization_preserves_math_and_links(
    db_text: str, dom_text: str, expect_pass: bool
) -> None:
    db_row = {
        "id": "task-g9-md",
        "attachments": [
            {
                "output": {
                    "messages": [
                        {"role": "supervisor", "content": db_text},
                        {"role": "marketbot", "content": "Done."},
                    ]
                }
            }
        ],
    }
    dom_messages = [
        {"task_id": "task-g9-md", "role": "supervisor", "content": dom_text},
        {"task_id": "task-g9-md", "role": "marketbot", "content": "Done."},
    ]
    verdict = reconcile_multi_agent_chat("task-g9-md", db_row, "task-g9-md", dom_messages)
    assert verdict.passed is expect_pass, verdict.detail
    if not expect_pass:
        assert db_text not in verdict.detail
        assert dom_text not in verdict.detail
