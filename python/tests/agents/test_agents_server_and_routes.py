from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.agents.utils.resilience import get_pydantic_ai_output, run_agent_with_global_resilience


def _build_agents_test_app(fake_rerank: MagicMock) -> FastAPI:
    fake_rerank_mod = SimpleNamespace(reranking_strategy=fake_rerank)
    with patch.dict("sys.modules", {"src.server.services.search.reranking_strategy": fake_rerank_mod}):
        import importlib

        import src.agents.rerank_router as rerank_router_mod
        import src.agents.server as agents_server_mod

        importlib.reload(rerank_router_mod)
        importlib.reload(agents_server_mod)
        return agents_server_mod.app


def test_agents_health_rerank_and_endpoints():
    fake_rerank = MagicMock()
    fake_rerank.is_available.return_value = False
    fake_rerank.rerank_results = AsyncMock(return_value=[{"id": "1", "score": 0.9}])

    app = _build_agents_test_app(fake_rerank)
    fake_agent = MagicMock()
    fake_agent.name = "rag"
    fake_agent.model = "gemini-3.6-flash"
    fake_agent.run = AsyncMock(return_value="answer")

    @asynccontextmanager
    async def _fake_stream(prompt, deps):
        async def _chunks():
            yield "hello "
            yield "world"

        yield SimpleNamespace(stream_text=_chunks, get_data=AsyncMock(return_value="hello world"))

    fake_agent.run_stream = _fake_stream
    app.state.agents = {"rag": fake_agent}

    # TestClient without lifespan so we don't trigger real DB/MCP startup
    client = TestClient(app)

    assert client.get("/").json()["status"] == "healthy"
    assert client.get("/health").json()["service"] == "agents"

    # Rerank unavailable -> success=False
    r1 = client.post("/ml/rerank", json={"query": "q", "results": [{"content": "a"}]})
    assert r1.status_code == 200
    assert r1.json()["success"] is False

    # Rerank available -> success=True
    fake_rerank.is_available.return_value = True
    r2 = client.post("/ml/rerank", json={"query": "q", "results": [{"content": "a"}]})
    assert r2.status_code == 200
    assert r2.json()["success"] is True
    assert r2.json()["results"] == [{"id": "1", "score": 0.9}]

    # Rerank exception -> success=False
    fake_rerank.rerank_results.side_effect = RuntimeError("rerank crash")
    r3 = client.post("/ml/rerank", json={"query": "q", "results": [{"content": "a"}]})
    assert r3.json()["success"] is False

    # List agents
    listed = client.get("/agents/list").json()
    assert listed["total"] == 1
    assert "rag" in listed["agents"]

    # Run unknown agent -> success=False
    bad_run = client.post("/agents/run", json={"agent_type": "unknown", "prompt": "hi"}).json()
    assert bad_run["success"] is False

    # Run valid agent -> success=True
    ok_run = client.post("/agents/run", json={"agent_type": "rag", "prompt": "hi"}).json()
    assert ok_run["success"] is True
    assert ok_run["result"] == "answer"

    # Stream unknown agent -> 400
    assert client.post("/agents/unknown/stream", json={"agent_type": "unknown", "prompt": "hi"}).status_code == 400

    # Stream valid agent -> SSE chunks + complete
    stream_resp = client.post("/agents/rag/stream", json={"agent_type": "rag", "prompt": "hi"})
    assert stream_resp.status_code == 200
    assert "stream_chunk" in stream_resp.text
    assert "stream_complete" in stream_resp.text


def test_get_pydantic_ai_output_variants():
    assert get_pydantic_ai_output(SimpleNamespace(output="out")) == "out"
    assert get_pydantic_ai_output(SimpleNamespace(data="dat")) == "dat"
    assert get_pydantic_ai_output(object()) is None


@pytest.mark.asyncio
async def test_run_agent_with_global_resilience_rotation(monkeypatch):
    monkeypatch.delenv("API_GATEWAY_URL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "primary-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "backup-key")

    fake_agent = MagicMock()
    fake_agent.model = "gemini-3.6-flash"

    async def _run_side_effect(prompt, **kwargs):
        if "model" in kwargs:
            return SimpleNamespace(output="ok-from-backup")
        raise RuntimeError("429 Quota exceeded")

    fake_agent.run = AsyncMock(side_effect=_run_side_effect)

    with (
        patch("asyncio.sleep", AsyncMock()),
        patch("pydantic_ai.models.google.GoogleModel", return_value=MagicMock()),
        patch("pydantic_ai.providers.google.GoogleProvider", return_value=MagicMock()),
    ):
        res = await run_agent_with_global_resilience(fake_agent, "hello")
    assert res.output == "ok-from-backup"

    # Without backup key, 429 raises RuntimeError("API Daily Limit Exceeded...")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    fake_agent.run = AsyncMock(side_effect=RuntimeError("429 RESOURCE_EXHAUSTED"))
    with patch("asyncio.sleep", AsyncMock()), pytest.raises(RuntimeError, match="API Daily Limit Exceeded"):
        await run_agent_with_global_resilience(fake_agent, "hello")
