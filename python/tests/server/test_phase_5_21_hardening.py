"""Regression tests for Phase 5.21 DoD: auth gates, pages_api mount, Poisson Gate, RagService SSOT, and WorkflowEngine resume."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src.server.auth.dependencies import get_current_user
from src.server.main import app
from src.server.models.auth_models import UserProfileDTO
from src.server.services.agent_tool_executor import AgentToolExecutor
from src.server.services.rag_service import RagService

client = TestClient(app)


def test_agents_hitl_endpoints_require_auth() -> None:
    app.dependency_overrides.clear()
    assert client.get("/api/agents/approvals/pending").status_code == 401
    assert client.post("/api/agents/tasks/conv-1/resume").status_code == 401
    assert client.get("/api/agents/checkpoints/conv-1").status_code == 401


def test_pages_router_is_mounted_on_app() -> None:
    route_paths = {getattr(route, "path", "") for route in app.routes}
    assert "/api/pages" in route_paths
    assert "/api/pages/{page_id}" in route_paths
    assert "/api/pages/by-url" in route_paths


@pytest.mark.asyncio
async def test_poisson_gate_matches_ai_prefixed_agent_id() -> None:
    executor = AgentToolExecutor()
    mock_rankings = [
        {"name": "DevBot", "agent_id": "ai-dev-bot", "level": "Level 3 (Senior)"},
    ]
    with patch("src.server.services.stats.stats_service.get_agent_xp_stats", new_callable=AsyncMock) as mock_xp:
        mock_xp.return_value = mock_rankings
        is_trusted, level_desc = await executor.check_poisson_gate("dev-bot", required_level=2)
    assert is_trusted is True
    assert "Level 3" in level_desc


@pytest.mark.asyncio
async def test_rag_service_delegates_embedding_to_ssot() -> None:
    expected = [0.25] * 768
    with patch("src.server.services.rag_service.create_embedding", new_callable=AsyncMock) as mock_embed:
        mock_embed.return_value = expected
        vec = await RagService.get_hf_embedding("hello world")
    assert vec == expected
    mock_embed.assert_awaited_once_with("hello world")


def test_agents_resume_uses_workflow_engine() -> None:
    app.dependency_overrides[get_current_user] = lambda: UserProfileDTO(
        id="user-1", role="admin", email="admin@archon.com", name="Admin", permissions=[]
    )
    try:
        mock_engine = MagicMock()
        mock_engine.resume_from_checkpoint = AsyncMock(
            return_value={"success": True, "step_count": 3, "messages": [{"role": "assistant", "content": "ok"}]}
        )
        with patch("src.agents.workflow.engine.WorkflowEngine", return_value=mock_engine):
            resp = client.post("/api/agents/tasks/conv-123/resume")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "COMPLETED"
        assert body["conversation_id"] == "conv-123"
        assert body["step_index"] == 3
        mock_engine.resume_from_checkpoint.assert_awaited_once_with(conversation_id="conv-123")
    finally:
        app.dependency_overrides.clear()
