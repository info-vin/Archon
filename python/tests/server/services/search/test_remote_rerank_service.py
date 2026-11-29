"""Remote rerank calls the agents service through a mocked HTTPX transport."""

import httpx
import pytest
import respx

from src.server.services.search.remote_rerank_service import execute_remote_rerank


class _Fallback:
    def __init__(self) -> None:
        self.calls = 0

    async def rerank_results(self, query: str, results: list[dict], top_k: int, content_key: str) -> list[dict]:
        self.calls += 1
        assert query == "archon"
        assert content_key == "content"
        return results[:1]


async def test_remote_rerank_returns_the_agent_payload() -> None:
    with respx.mock:
        respx.post("http://agents.test/ml/rerank").mock(
            return_value=httpx.Response(200, json={"success": True, "results": [{"id": "a"}]})
        )
        ranked = await execute_remote_rerank(
            "http://agents.test", "archon", [{"id": "a"}, {"id": "b"}], "content", 1
        )
    assert ranked == [{"id": "a"}]


async def test_remote_rerank_falls_back_when_the_agent_declines() -> None:
    fallback = _Fallback()
    with respx.mock:
        respx.post("http://agents.test/ml/rerank").mock(
            return_value=httpx.Response(200, json={"success": False})
        )
        ranked = await execute_remote_rerank(
            "http://agents.test", "archon", [{"id": "a"}, {"id": "b"}], "content", 2, fallback
        )
    assert ranked == [{"id": "a"}]
    assert fallback.calls == 1

    with respx.mock:
        respx.post("http://agents.test/ml/rerank").mock(return_value=httpx.Response(503, json={"success": False}))
        ranked = await execute_remote_rerank(
            "http://agents.test", "archon", [{"id": "a"}, {"id": "b"}, {"id": "c"}], "content", 2, fallback
        )
    assert ranked == [{"id": "a"}]


async def test_remote_rerank_uses_fallback_or_a_slice_when_the_connection_fails() -> None:
    fallback = _Fallback()
    with respx.mock:
        respx.post("http://agents.test/ml/rerank").mock(side_effect=httpx.ConnectError("offline"))
        ranked = await execute_remote_rerank(
            "http://agents.test", "archon", [{"id": "a"}, {"id": "b"}], "content", 2, fallback
        )
    assert ranked == [{"id": "a"}]

    with respx.mock:
        respx.post("http://agents.test/ml/rerank").mock(side_effect=httpx.ConnectError("offline"))
        ranked = await execute_remote_rerank(
            "http://agents.test", "archon", [{"id": "a"}, {"id": "b"}, {"id": "c"}], "content", 2
        )
    assert ranked == [{"id": "a"}, {"id": "b"}]


@pytest.mark.asyncio
async def test_remote_rerank_slices_when_success_payload_omits_results() -> None:
    with respx.mock:
        respx.post("http://agents.test/ml/rerank").mock(return_value=httpx.Response(200, json={"success": True}))
        ranked = await execute_remote_rerank("http://agents.test", "archon", [{"id": "a"}], "content", 1)
    assert ranked == []
