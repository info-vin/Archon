"""Focused guards for G9: stats_api error semantics and HealthService query consolidation."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from src.server.api_routes import stats_api
from src.server.services.health_service import HealthService


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_payload",
    [
        {"status": "unknown", "rag": {}, "errors_24h": 0, "active_agents": [], "cost_24h": 0.0, "timestamp": ""},
        {"status": "error", "error": "db timeout", "rag": {}, "errors_24h": 0, "active_agents": [], "cost_24h": 0.0, "timestamp": ""},
        {"status": "healthy", "error": "partial failure", "rag": {}, "errors_24h": 0, "active_agents": [], "cost_24h": 0.0, "timestamp": ""},
    ],
)
async def test_get_system_overview_rejects_error_and_unknown_status_with_503(bad_payload: dict) -> None:
    with patch.object(stats_api.stats_service, "get_system_health_overview", AsyncMock(return_value=bad_payload)):
        with pytest.raises(HTTPException) as exc_info:
            await stats_api.get_system_overview()
        assert exc_info.value.status_code == 503


@pytest.mark.asyncio
async def test_get_system_overview_raises_503_on_exception() -> None:
    with patch.object(
        stats_api.stats_service,
        "get_system_health_overview",
        AsyncMock(side_effect=RuntimeError("boom")),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await stats_api.get_system_overview()
        assert exc_info.value.status_code == 503
        assert "boom" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_check_rag_integrity_uses_two_queries_without_redundant_probes() -> None:
    svc = HealthService(supabase_client=MagicMock())
    svc.execute_query_async = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            (True, {"count": 2, "data": [{"source_id": "s1"}, {"source_id": "s2"}]}),
            (True, {"count": 2, "data": [{"source_id": "s1"}, {"source_id": "s2"}]}),
        ]
    )
    res = await svc.check_rag_integrity()
    assert svc.execute_query_async.await_count == 2
    assert res["status"] == "healthy"
    assert res["score"] == 100.0
    assert res["details"]["db_connected"] is True
    assert res["details"]["search_active"] is True
    assert res["details"]["indexed_sources"] == 2
