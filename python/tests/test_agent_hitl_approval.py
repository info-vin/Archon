"""
Unit tests for Phase 5.9.13 Agent Human-in-the-Loop (HITL) tool approval workflow.
"""

from unittest.mock import MagicMock

import pytest

from src.agents.approval_manager import AgentApprovalManager


@pytest.fixture
def mock_supabase():
    mock = MagicMock()
    table_mock = MagicMock()
    mock.table.return_value = table_mock
    return mock, table_mock


@pytest.mark.asyncio
async def test_approval_manager_review_approved(mock_supabase):
    supabase, table_mock = mock_supabase
    table_mock.update.return_value.eq.return_value.execute.return_value.data = [
        {
            "approval_id": "app-777",
            "conversation_id": "conv-sensitive-01",
            "checkpoint_id": "chk-999",
            "tool_name": "execute_shell_command",
            "tool_args": {"cmd": "ls"},
            "status": "APPROVED",
            "reviewer_id": "admin_user",
            "review_reason": "Approved",
        }
    ]

    app_mgr = AgentApprovalManager(supabase_client=supabase)
    res = await app_mgr.review_approval("app-777", approved=True, reviewer_id="admin_user")

    assert res.status == "APPROVED"
    assert res.reviewer_id == "admin_user"
