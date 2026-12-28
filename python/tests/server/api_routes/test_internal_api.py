from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from src.server.main import app

client = TestClient(app)


def test_log_token_usage_success():
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.insert.return_value.execute.return_value = MagicMock(
        data=[{"request_id": "persisted"}]
    )
    mock_config = SimpleNamespace(token_pricing={"gpt-4o": {"input": 2.50, "output": 10.00}})

    with (
        patch("src.server.services.token_usage_service.get_config", return_value=mock_config),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=mock_supabase),
    ):
        response = client.post(
            "/internal/stats/token-usage",
            json={
                "model": "gpt-4o",
                "provider": "openai",
                "input_tokens": 100,
                "output_tokens": 50,
                "context_type": "test",
            },
            headers={"X-Internal-Key": "test_key"},
        )

    assert response.status_code == 200
    body = response.json()
    inserted_payload = mock_supabase.table.return_value.insert.call_args.args[0]
    assert isinstance(body["request_id"], str) and body["request_id"]
    assert body == {
        "success": True,
        "request_id": inserted_payload["request_id"],
        "usage_confirmed": True,
        "cost_status": "confirmed",
        "cost_usd": 0.00075,
        "unconfirmed_reasons": [],
    }
    mock_supabase.table.assert_called_with("token_usage")
    mock_supabase.table.return_value.insert.return_value.execute.assert_called_once()

def test_get_agent_credentials_forbidden():
    with patch("src.server.api_routes.internal_api.is_internal_request", return_value=False):
        response = client.get("/internal/credentials/agents")
        assert response.status_code == 403

def test_get_agent_credentials_success():
    with patch("src.server.api_routes.internal_api.is_internal_request", return_value=True), \
         patch("src.server.services.credential_service.credential_service.get_credential", new_callable=AsyncMock) as mock_cred:
        mock_cred.return_value = "mock_val"
        response = client.get("/internal/credentials/agents", headers={"X-Internal-Key": "test_key"})
        assert response.status_code == 200
        data = response.json()
        assert "SUPERVISOR_AGENT_MODEL" in data
        assert "OPENAI_API_KEY" in data

def test_get_mcp_credentials_success():
    with patch("src.server.api_routes.internal_api.is_internal_request", return_value=True), \
         patch("src.server.services.credential_service.credential_service.get_credential", new_callable=AsyncMock) as mock_cred:
        mock_cred.return_value = "INFO"
        response = client.get("/internal/credentials/mcp", headers={"X-Internal-Key": "test_key"})
        assert response.status_code == 200
        assert response.json() == {"LOG_LEVEL": "INFO"}
