"""Unit tests for POBot refinement and alert dispatch. Network, DB, and LLM are mocked."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.server.services.projects.tasks.ai_operations import (
    generate_task_from_alert_logic,
    refine_task_description_logic,
)
from tests.fake_query import FakeSupabase, ScriptedQuery


@pytest.fixture
def ai_stack(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    state: dict[str, object] = {
        "keys": {"GEMINI_API_KEY": "test-gemini-key", "GOOGLE_API_KEY": None},
        "api_key": None,
    }
    rag = MagicMock()
    rag.perform_rag_query = AsyncMock(return_value=(True, {"results": [{"content": "x" * 400}, {"content": "y"}]}))
    monkeypatch.setattr("src.server.services.search.rag_service.RAGService", lambda _client: rag)

    async def cred(name: str) -> str | None:
        keys = state["keys"]
        assert isinstance(keys, dict)
        value = keys.get(name)
        return value if isinstance(value, str) else None

    credential_service = MagicMock()
    credential_service.get_credential = cred
    monkeypatch.setattr("src.server.services.credential_service.credential_service", credential_service)

    response = MagicMock()
    response.text = "TITLE: Ship it\nDESCRIPTION: Do the work"
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=response)

    def build_client(api_key: str) -> MagicMock:
        state["api_key"] = api_key
        return client

    monkeypatch.setattr("google.genai.Client", build_client)

    async def wait_for_capacity(tier: str = "lite") -> None:
        state["tier"] = tier

    monkeypatch.setattr(
        "src.server.services.system.rate_limiter.GlobalThrottler.wait_for_capacity",
        wait_for_capacity,
    )

    settings = MagicMock()
    settings.get_all_settings.return_value = {"DEFAULT_LLM_TEMPERATURE": 0.2}
    monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda *_a, **_k: settings)

    prompts = MagicMock()
    prompts.get_prompt.return_value = "system-prompt"
    monkeypatch.setattr("src.server.services.prompt_service.prompt_service", prompts)
    monkeypatch.setattr("src.server.utils.get_supabase_client", lambda: MagicMock())

    logs = MagicMock()
    monkeypatch.setattr("src.server.services.projects.tasks.ai_operations.LogService", lambda _client: logs)

    state.update(rag=rag, client=client, response=response, settings=settings, logs=logs, prompts=prompts)
    return state


def _task_service(responses: dict[str, list[tuple[bool, object]]]) -> MagicMock:
    service = MagicMock()
    service.supabase_client = FakeSupabase()
    service.execute_query = ScriptedQuery(responses)
    service.create_task = AsyncMock(return_value=(True, {"task": {"id": "task-1"}}))
    return service


async def test_refine_uses_rag_context_and_configured_temperature(ai_stack: dict[str, object]) -> None:
    text = await refine_task_description_logic(MagicMock(), "Login", "raw notes")
    assert text == "TITLE: Ship it\nDESCRIPTION: Do the work"
    assert ai_stack["api_key"] == "test-gemini-key"
    client = ai_stack["client"]
    assert isinstance(client, MagicMock)
    config = client.aio.models.generate_content.await_args.kwargs["config"]
    assert config.temperature == 0.2
    assert ai_stack["tier"] == "pro"
    rag = ai_stack["rag"]
    assert isinstance(rag, MagicMock)
    rag.perform_rag_query.assert_awaited()


async def test_refine_falls_back_to_google_key_and_default_temperature(ai_stack: dict[str, object]) -> None:
    keys = ai_stack["keys"]
    assert isinstance(keys, dict)
    keys["GEMINI_API_KEY"] = None
    keys["GOOGLE_API_KEY"] = "test-google-key"
    rag = ai_stack["rag"]
    assert isinstance(rag, MagicMock)
    rag.perform_rag_query.return_value = (False, {})
    settings = ai_stack["settings"]
    assert isinstance(settings, MagicMock)
    settings.get_all_settings.side_effect = RuntimeError("settings down")

    text = await refine_task_description_logic(MagicMock(), "Login", "raw")
    assert text.startswith("TITLE:")
    assert ai_stack["api_key"] == "test-google-key"
    client = ai_stack["client"]
    assert isinstance(client, MagicMock)
    config = client.aio.models.generate_content.await_args.kwargs["config"]
    assert config.temperature == 0.7


async def test_refine_continues_when_rag_has_no_results_key(ai_stack: dict[str, object]) -> None:
    rag = ai_stack["rag"]
    assert isinstance(rag, MagicMock)
    rag.perform_rag_query.return_value = (True, {"other": []})
    text = await refine_task_description_logic(MagicMock(), "T", "D")
    assert "TITLE:" in text


async def test_refine_raises_when_the_model_returns_empty_text(ai_stack: dict[str, object]) -> None:
    response = ai_stack["response"]
    assert isinstance(response, MagicMock)
    response.text = ""
    with pytest.raises(RuntimeError, match="POBot Refinement Unavailable"):
        await refine_task_description_logic(MagicMock(), "T", "D")


async def test_refine_logs_and_raises_when_no_key_is_configured(ai_stack: dict[str, object]) -> None:
    keys = ai_stack["keys"]
    assert isinstance(keys, dict)
    keys["GEMINI_API_KEY"] = None
    keys["GOOGLE_API_KEY"] = None
    with pytest.raises(RuntimeError, match="POBot Refinement Unavailable"):
        await refine_task_description_logic(MagicMock(), "T", "D")
    logs = ai_stack["logs"]
    assert isinstance(logs, MagicMock)
    logs.create_log_entry.assert_called_once()


async def test_refine_still_raises_when_alert_logging_fails(ai_stack: dict[str, object]) -> None:
    keys = ai_stack["keys"]
    assert isinstance(keys, dict)
    keys["GEMINI_API_KEY"] = None
    logs = ai_stack["logs"]
    assert isinstance(logs, MagicMock)
    logs.create_log_entry.side_effect = RuntimeError("log sink down")
    with pytest.raises(RuntimeError, match="POBot Refinement Unavailable"):
        await refine_task_description_logic(MagicMock(), "T", "D")


def _alert_routes(details: dict[str, object] | None = None) -> dict[str, list[tuple[bool, object]]]:
    payload = details if details is not None else {"company": "Acme", "type": "ops"}
    return {
        "archon_logs": [
            (True, {"data": [{"id": "alert-1", "message": "Disk full", "details": payload}]}),
            (True, {"data": [{"id": "alert-1"}]}),
        ],
        "archon_projects": [(True, {"data": [{"id": "proj-field"}]})],
    }


async def test_dispatch_parses_title_and_marks_the_log_dispatched(ai_stack: dict[str, object]) -> None:
    service = _task_service(_alert_routes())
    ok, result = await generate_task_from_alert_logic(service, "alert-1", assignee_id="agent-1")
    assert ok is True
    assert result["task"]["id"] == "task-1"
    service.create_task.assert_awaited()
    title = service.create_task.await_args.kwargs["title"]
    description = service.create_task.await_args.kwargs["description"]
    assert title == "Ship it"
    assert description == "Do the work"
    assert service.execute_query.calls[-1].table_name == "archon_logs"
    update = next(payload for op, payload in service.execute_query.calls[-1].ops if op == "update")
    assert isinstance(update, dict)
    assert update["details"]["status"] == "dispatched"


async def test_dispatch_keeps_default_title_when_the_model_omits_description(ai_stack: dict[str, object]) -> None:
    response = ai_stack["response"]
    assert isinstance(response, MagicMock)
    response.text = "TITLE: only"
    service = _task_service(_alert_routes())
    ok, _result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is True
    assert service.create_task.await_args.kwargs["title"] == "only"
    assert service.create_task.await_args.kwargs["description"] == "TITLE: only"


async def test_dispatch_uses_ethics_event_and_resolves_it(ai_stack: dict[str, object]) -> None:
    service = _task_service(
        {
            "archon_logs": [(True, {"data": []})],
            "archon_ethics_events": [
                (
                    True,
                    {
                        "data": [
                            {
                                "event_type": "pii",
                                "description": "leak",
                                "raw_input": "secret-looking-text",
                            }
                        ]
                    },
                ),
                (True, {"data": []}),
            ],
            "archon_projects": [(True, {"data": [{"id": "proj-field"}]})],
        }
    )
    ok, _result = await generate_task_from_alert_logic(service, "eth-1")
    assert ok is True
    assert service.execute_query.calls[-1].table_name == "archon_ethics_events"
    client = ai_stack["client"]
    assert isinstance(client, MagicMock)
    assert "Ethics Violation" in client.aio.models.generate_content.await_args.kwargs["contents"]


async def test_dispatch_returns_not_found_when_neither_table_has_the_alert(ai_stack: dict[str, object]) -> None:
    service = _task_service(
        {
            "archon_logs": [(False, {"data": []})],
            "archon_ethics_events": [(True, {"data": []})],
        }
    )
    ok, result = await generate_task_from_alert_logic(service, "missing")
    assert ok is False
    assert "missing" in result["error"]


async def test_dispatch_includes_lead_visits_and_blog_context(ai_stack: dict[str, object]) -> None:
    lead_service = _task_service(
        _alert_routes({"lead_id": "lead-1", "company": "Acme", "type": "sales"})
        | {
            "leads": [
                (
                    True,
                    {"data": [{"company_name": "Acme Co", "identified_need": "RAG"}]},
                )
            ],
            "visit_logs": [(True, {"data": [{"summary": "Met the buyer"}]})],
        }
    )
    ok, _result = await generate_task_from_alert_logic(lead_service, "alert-1")
    assert ok is True
    client = ai_stack["client"]
    assert isinstance(client, MagicMock)
    prompt = client.aio.models.generate_content.await_args.kwargs["contents"]
    assert "Acme Co" in prompt
    assert "Met the buyer" in prompt

    post_service = _task_service(
        _alert_routes({"post_id": "post-1", "company": "Acme", "type": "content"})
        | {
            "blog_posts": [(True, {"data": [{"title": "Draft", "status": "draft"}]})],
        }
    )
    ok, _result = await generate_task_from_alert_logic(post_service, "alert-2")
    assert ok is True
    assert "Draft" in client.aio.models.generate_content.await_args.kwargs["contents"]


async def test_dispatch_skips_empty_lead_and_post_rows(ai_stack: dict[str, object]) -> None:
    service = _task_service(
        _alert_routes({"lead_id": "lead-1", "post_id": "post-1"})
        | {
            "leads": [(True, {"data": []})],
        }
    )
    ok, _result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is True
    assert service.create_task.await_args.kwargs["title"] == "Ship it"


async def test_dispatch_falls_back_when_rag_settings_fail_then_uses_any_project(ai_stack: dict[str, object]) -> None:
    settings = ai_stack["settings"]
    assert isinstance(settings, MagicMock)
    settings.get_all_settings.side_effect = [RuntimeError("rag config"), {"DEFAULT_LLM_TEMPERATURE": 0.4}]
    routes = _alert_routes()
    routes["archon_projects"] = [
        (True, {"data": []}),
        (True, {"data": [{"id": "proj-any"}]}),
    ]
    service = _task_service(routes)
    ok, _result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is True
    assert service.create_task.await_args.kwargs["project_id"] == "proj-any"
    rag = ai_stack["rag"]
    assert isinstance(rag, MagicMock)
    assert rag.perform_rag_query.await_args.kwargs["match_count"] == 2


async def test_dispatch_returns_an_error_when_no_project_exists(ai_stack: dict[str, object]) -> None:
    routes = _alert_routes()
    routes["archon_projects"] = [(True, {"data": []}), (False, {"data": []})]
    service = _task_service(routes)
    ok, result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is False
    assert "No project" in result["error"]


async def test_dispatch_returns_false_without_a_key_or_when_the_model_is_empty(ai_stack: dict[str, object]) -> None:
    keys = ai_stack["keys"]
    assert isinstance(keys, dict)
    keys["GEMINI_API_KEY"] = None
    keys["GOOGLE_API_KEY"] = None
    service = _task_service(_alert_routes())
    ok, result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is False
    assert "API Key" in result["error"]

    keys["GEMINI_API_KEY"] = "test-gemini-key"
    response = ai_stack["response"]
    assert isinstance(response, MagicMock)
    response.text = None
    service = _task_service(_alert_routes())
    ok, result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is False
    assert "empty" in result["error"]


async def test_dispatch_returns_the_create_task_failure(ai_stack: dict[str, object]) -> None:
    service = _task_service(_alert_routes())
    service.create_task.return_value = (False, {"error": "insert rejected"})
    ok, result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is False
    assert result["error"] == "insert rejected"


async def test_dispatch_returns_false_when_rag_raises(ai_stack: dict[str, object]) -> None:
    rag = ai_stack["rag"]
    assert isinstance(rag, MagicMock)
    rag.perform_rag_query.side_effect = RuntimeError("rag down")
    service = _task_service(_alert_routes())
    ok, result = await generate_task_from_alert_logic(service, "alert-1")
    assert ok is False
    assert "rag down" in result["error"]
