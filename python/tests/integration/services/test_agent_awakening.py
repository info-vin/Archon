from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import src.server.services.agents.dispatcher
from src.server.prompts import MARKETBOT_SYSTEM_PROMPT
from src.server.services.agent_registry import get_agent_config
from src.server.services.agent_service import AgentService
from src.server.services.projects.task_service import task_service as real_task_service
from src.server.services.shared_constants import AgentUUIDs
from src.server.services.stats import stats_service as real_stats_service
from src.server.services.system.telegram_bot_gateway import telegram_bot_gateway as real_telegram_gateway


@pytest.mark.asyncio
class TestAgentAwakening:
    async def test_agent_registry_load(self):
        """Verify Registry loads correct config for known agents."""
        # 1. MarketBot
        market_config = get_agent_config("market-bot")
        assert market_config is not None
        assert market_config["name"] == "Archon MarketBot"
        assert "search_job_market" in market_config["tools"]
        assert market_config["system_prompt"] == MARKETBOT_SYSTEM_PROMPT

        # 2. Librarian
        lib_config = get_agent_config("librarian")
        assert lib_config is not None
        assert lib_config["name"] == "Archon Librarian"
        assert "rag_search_knowledge_base" in lib_config["tools"]

    @patch.object(src.server.services.agents.dispatcher, "get_llm_client")
    @patch.object(src.server.services.agents.dispatcher, "credential_service")
    async def test_marketbot_awakening_loop(self, mock_cred_service, mock_get_client):
        """
        Verify MarketBot wakes up, loads its prompt, and executes a task loop.
        """
        # Physical Alignment: Setup Mock MCP Client with new OpenAI-style tool schema (Phase 4.6.19)
        from agents.mcp_client import MCPToolSchema
        mock_mcp = AsyncMock()
        mock_mcp.list_tools.return_value = [
            MCPToolSchema(
                name="search_job_market",
                description="Search 104",
                inputSchema={}
            ),
            MCPToolSchema(
                name="perform_rag_query",
                description="Search RAG",
                inputSchema={}
            ),
        ]
        service = AgentService(mcp_client=mock_mcp)

        # Mock LLM Client
        mock_client_instance = AsyncMock()
        mock_get_client.return_value.__aenter__.return_value = mock_client_instance

        # Simulate LLM Response
        mock_response = MagicMock()
        mock_response.choices[0].message.content = "Blog Draft Content"
        mock_response.choices[0].message.tool_calls = None
        mock_client_instance.chat.completions.create.return_value = mock_response

        with (
            patch.object(
                real_task_service,
                "get_task",
                new_callable=AsyncMock,
                return_value=(
                    True,
                    {
                        "task": {
                            "id": "task_123",
                            "title": "Write a blog",
                            "description": "About AI",
                            "assignee_id": AgentUUIDs.MARKET_BOT,
                        }
                    },
                ),
            ) as mock_get_task,
            patch.object(
                real_task_service,
                "update_task",
                new_callable=AsyncMock,
                return_value=(True, {}),
            ) as mock_update_task,
            patch.object(
                real_task_service,
                "save_agent_output",
                new_callable=AsyncMock,
                wraps=real_task_service.save_agent_output,
            ) as spy_save_output,
            patch.object(
                real_stats_service,
                "add_agent_action_log",
                new_callable=AsyncMock,
            ) as mock_action_log,
            patch.object(
                real_telegram_gateway,
                "notify_task_completion",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_notify,
        ):
            mock_cred_service.get_credential = AsyncMock(return_value="fake_key")
            # Execute Run (MarketBot) - Phase 5.1.0: Use immediate=True to run synchronously in test
            await service.run_agent_task(task_id="task_123", agent_id=AgentUUIDs.MARKET_BOT, immediate=True)

        # Verify:
        # 1. Task was fetched
        mock_get_task.assert_called_with("task_123")

        # 2. LLM was called with MarketBot's System Prompt
        call_args = mock_client_instance.chat.completions.create.call_args
        assert call_args is not None
        messages = call_args.kwargs["messages"]
        system_msg = messages[0]
        assert system_msg["role"] == "system"
        # Check if system prompt matches registry
        config = get_agent_config("market-bot")
        assert system_msg["content"] == config["system_prompt"]

        # 3. Tools were passed
        tools = call_args.kwargs["tools"]
        assert tools is not None
        # We expected filtered tools for MarketBot
        tool_names = [t["function"]["name"] for t in tools]
        assert "search_job_market" in tool_names
        assert "search_code_examples" not in tool_names  # DevBot tool should NOT be here

        # 4. Real save_agent_output authorization succeeded and persisted output + completion
        spy_save_output.assert_awaited_once_with("task_123", {"content": "Blog Draft Content"}, AgentUUIDs.MARKET_BOT)
        attachment_calls = [
            call.args[1]["attachments"]
            for call in mock_update_task.call_args_list
            if call.args[0] == "task_123" and "attachments" in call.args[1]
        ]
        assert len(attachment_calls) == 1
        assert attachment_calls[0][-1]["agent_id"] == AgentUUIDs.MARKET_BOT
        assert attachment_calls[0][-1]["output"] == {"content": "Blog Draft Content"}
        mock_update_task.assert_any_call("task_123", {"status": "done"})
        mock_action_log.assert_awaited_once()
        mock_notify.assert_awaited_once()
