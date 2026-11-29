import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.agents import mcp_client as mcp_client_mod
from src.agents.mcp_client import MCPClient, get_mcp_client
from src.agents.rag.tools import (
    add_search_context_prompt,
    list_available_sources_tool,
    refine_search_query_tool,
    search_code_examples_tool,
    search_documents_tool,
)
from src.agents.rag_agent import RagDependencies


@pytest.mark.asyncio
async def test_rag_tools_all_paths():
    deps = RagDependencies(source_filter="src-1", match_count=3, project_id="proj-1", collected_citations=[])
    ctx = SimpleNamespace(deps=deps)

    fake_client = MagicMock()
    fake_client.rag_search_knowledge_base = AsyncMock(
        return_value=json.dumps({
            "success": True,
            "results": [
                {
                    "similarity_score": 0.91,
                    "metadata": {"source": "docs", "url": "https://docs.archon.ai"},
                    "content": "A" * 600,
                }
            ],
        })
    )
    fake_client.get_available_sources = AsyncMock(
        return_value=json.dumps({
            "success": True,
            "sources": [
                {
                    "source_id": "src-1",
                    "title": "Archon Docs",
                    "description": "Main docs",
                    "created_at": "2026-11-29T00:00:00Z",
                }
            ],
        })
    )
    fake_client.call_tool = AsyncMock(
        return_value=json.dumps({
            "success": True,
            "results": [
                {
                    "similarity": 0.85,
                    "summary": "FastAPI route",
                    "code": "```python\nprint('hi')\n```",
                    "url": "https://docs.archon.ai/api",
                }
            ],
        })
    )

    with patch("src.agents.rag.tools.get_mcp_client", AsyncMock(return_value=fake_client)):
        doc_res = await search_documents_tool(ctx, "how to setup")  # type: ignore[arg-type]
        assert "Found 1 relevant results" in doc_res
        assert len(deps.collected_citations) == 1

        src_res = await list_available_sources_tool(ctx)  # type: ignore[arg-type]
        assert "Available sources (1 total)" in src_res

        code_res = await search_code_examples_tool(ctx, "fastapi")  # type: ignore[arg-type]
        assert "Found 1 code examples" in code_res
        assert "```python" in code_res

    # Error / empty paths
    fake_client.rag_search_knowledge_base = AsyncMock(return_value=json.dumps({"success": False, "error": "bad"}))
    with patch("src.agents.rag.tools.get_mcp_client", AsyncMock(return_value=fake_client)):
        assert "Search failed: bad" in await search_documents_tool(ctx, "q")  # type: ignore[arg-type]

    fake_client.get_available_sources = AsyncMock(return_value=json.dumps({"success": True, "sources": []}))
    with patch("src.agents.rag.tools.get_mcp_client", AsyncMock(return_value=fake_client)):
        assert "No sources are currently available" in await list_available_sources_tool(ctx)  # type: ignore[arg-type]

    # Query refinement & context prompt
    assert "tutorial guide example" in await refine_search_query_tool(ctx, "how to deploy", "")  # type: ignore[arg-type]
    assert "definition explanation overview" in await refine_search_query_tool(ctx, "what is rag", "")  # type: ignore[arg-type]
    assert "troubleshooting solution fix" in await refine_search_query_tool(ctx, "error 500", "")  # type: ignore[arg-type]
    assert "endpoint method parameters response" in await refine_search_query_tool(ctx, "api spec", "")  # type: ignore[arg-type]
    prompt_ctx = await add_search_context_prompt(ctx)  # type: ignore[arg-type]
    assert "proj-1" in prompt_ctx


@pytest.mark.asyncio
async def test_mcp_client_call_tool_list_tools_and_helpers():
    client = MCPClient(mcp_url="http://localhost:8051", agent_type="rag")
    try:
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {
            "jsonrpc": "2.0",
            "result": [
                {
                    "type": "function",
                    "function": {"name": "search", "description": "desc", "parameters": {"type": "object"}},
                },
                {"name": "ping", "description": "pong"},
            ],
        }
        client.client.post = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]

        tools = await client.list_tools()
        assert [t.name for t in tools] == ["search", "ping"]

        # Convenience wrappers
        mock_resp.json.return_value = {"jsonrpc": "2.0", "result": {"ok": True}}
        assert json.loads(await client.perform_rag_query("q")) == {"ok": True}
        assert json.loads(await client.get_available_sources()) == {"ok": True}
        assert json.loads(await client.search_code_examples("q")) == {"ok": True}
        assert json.loads(await client.manage_project("list")) == {"ok": True}
        assert json.loads(await client.manage_document("list", "p1")) == {"ok": True}
        assert json.loads(await client.manage_task("list", "p1")) == {"ok": True}

        # JSON-RPC error payload
        mock_resp.json.return_value = {"error": {"message": "Forbidden"}}
        with pytest.raises(Exception, match="MCP tool error: Forbidden"):
            await client.call_tool("secret")

        # HTTP error handling
        client.client.post = AsyncMock(side_effect=httpx.ConnectError("refused"))  # type: ignore[method-assign]
        with pytest.raises(Exception, match="Failed to call MCP tool"):
            await client.call_tool("ping")
    finally:
        await client.close()

    # get_mcp_client singleton cache
    mcp_client_mod._mcp_clients.clear()
    c1 = await get_mcp_client("rag")
    c2 = await get_mcp_client("rag")
    assert c1 is c2
    await c1.close()
    mcp_client_mod._mcp_clients.clear()
