"""Unit tests for lead CRUD and scoring. Supabase and the librarian are mocked."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.server.services.marketing.lead_handler import LeadHandler
from tests.fake_query import FakeSupabase, QueryChain, ScriptedQuery


def _handler(responses: dict[str, list[tuple[bool, object]]]) -> tuple[LeadHandler, ScriptedQuery]:
    script = ScriptedQuery(responses)
    handler = LeadHandler(FakeSupabase())
    handler.execute_query = script  # type: ignore[method-assign]
    return handler, script


async def test_list_leads_filters_sales_and_rejects_bad_payloads() -> None:
    handler, script = _handler({"leads": [(True, {"data": [{"id": "lead-1"}]})]})
    rows = await handler.list_leads(user_id="sales-1", role="sales")
    assert len(rows) == 1
    assert rows[0]["id"] == "lead-1"
    assert rows[0]["is_stalled"] is False
    assert isinstance(rows[0]["stalled_threshold_days"], int)
    query = script.calls[0]
    assert isinstance(query, QueryChain)
    assert any(op == "or" for op, _payload in query.ops)

    handler, script = _handler({"leads": [(True, {"data": [{"id": "lead-2"}]})]})
    await handler.list_leads(role="admin")
    assert all(op != "or" for op, _payload in script.calls[0].ops)

    handler, _script = _handler({"leads": [(False, {"data": [{"id": "x"}]})]})
    assert await handler.list_leads() == []
    handler, _script = _handler({"leads": [(True, ["not-a-dict"])]})
    assert await handler.list_leads() == []


async def test_create_lead_scores_inserts_and_refreshes_an_existing_pitch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = MagicMock()
    settings.get_all_settings.return_value = {}
    monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda *_a, **_k: settings)

    handler, script = _handler({"leads": [(True, {"data": [{"id": "new-1"}]})]})
    ok, result = await handler.create_lead(
        {"job_title": "Director of AI", "created_from_user_id": "user-1", "enrichment_score": 0}
    )
    assert ok is True
    assert result["lead"]["id"] == "new-1"
    inserted = script.calls[0].ops[0][1]
    assert "created_from_user_id" not in inserted
    assert inserted["enrichment_score"] == 95

    existing, script = _handler(
        {
            "leads": [
                (True, {"data": [{"id": "old-1"}]}),
                (True, {"data": [{"id": "old-1"}]}),
            ]
        }
    )
    ok, result = await existing.create_lead(
        {"job_title": "Intern", "enrichment_score": 10, "source_job_url": "https://example.test/job", "pitch_content": "hello"}
    )
    assert ok is True
    assert result["lead"]["id"] == "old-1"
    assert script.calls[1].ops[0][0] == "update"

    untouched, script = _handler({"leads": [(True, {"data": [{"id": "old-2"}]})]})
    ok, result = await untouched.create_lead(
        {"enrichment_score": 10, "source_job_url": "https://example.test/other"}
    )
    assert result["lead"]["id"] == "old-2"
    assert len(script.calls) == 1

    failed, _script = _handler({"leads": [(False, {"error": "duplicate"})]})
    ok, result = await failed.create_lead({"enrichment_score": 8, "job_title": "Engineer"})
    assert ok is False
    assert result["error"] == "duplicate"

    weird, _script = _handler({"leads": [(True, ["nope"])]})
    ok, result = await weird.create_lead({"enrichment_score": 8, "job_title": "Engineer"})
    assert ok is False


async def test_update_lead_archives_lost_deals_in_the_background(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = AsyncMock()
    librarian = MagicMock()
    librarian.archive_failure_case = archive
    monkeypatch.setattr("src.server.services.librarian_service.LibrarianService", lambda: librarian)

    handler, _script = _handler(
        {"leads": [(True, {"data": [{"id": "lead-1", "status": "LOST", "company_name": "Acme", "job_title": "PM", "identified_need": "RAG"}]})]}
    )
    ok, result = await handler.update_lead("lead-1", {"status": "LOST", "lost_reason": "budget"})
    assert ok is True
    assert result["lead"]["company_name"] == "Acme"
    await asyncio.sleep(0)
    archive.assert_awaited()

    quiet, _script = _handler({"leads": [(True, {"data": [{"id": "lead-2", "status": "NEW"}]})]})
    ok, result = await quiet.update_lead("lead-2", {"status": "NEW"})
    assert ok is True
    assert result["lead"]["status"] == "NEW"

    failed, _script = _handler({"leads": [(False, {"error": "missing"})]})
    ok, result = await failed.update_lead("lead-3", {"status": "LOST"})
    assert ok is False

    empty, _script = _handler({"leads": [(True, {"data": []})]})
    ok, _result = await empty.update_lead("lead-4", {"status": "LOST"})
    assert ok is False


async def test_update_lead_logs_when_archiving_cannot_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.server.services.librarian_service.LibrarianService",
        MagicMock(side_effect=RuntimeError("librarian down")),
    )
    handler, _script = _handler({"leads": [(True, {"data": [{"status": "LOST"}]})]})
    ok, result = await handler.update_lead("lead-1", {})
    assert ok is True
    assert result["lead"]["status"] == "LOST"


async def test_promote_reset_and_score_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    handler, script = _handler(
        {
            "vendors": [(True, {"data": [{"id": "vendor-1", "name": "Acme"}]})],
            "leads": [(True, {"data": []})],
            "visit_logs": [(True, {"data": []})],
        }
    )
    ok, result = await handler.promote_to_vendor("lead-1", "Acme", "ada@example.test", None, "owner-1")
    assert ok is True
    assert result["vendor"]["id"] == "vendor-1"
    assert [call.table_name for call in script.calls] == ["vendors", "leads", "visit_logs"]

    failed, _script = _handler({"vendors": [(False, {})]})
    ok, result = await failed.promote_to_vendor("lead-1", "Acme", None, "notes", "owner-1")
    assert ok is False
    assert result["error"] == "Failed to create vendor"

    exploding, _script = _handler({})
    exploding.execute_query = MagicMock(side_effect=RuntimeError("insert down"))  # type: ignore[method-assign]
    ok, result = await exploding.promote_to_vendor("lead-1", "Acme", None, None, "owner-1")
    assert "insert down" in result["error"]

    reset, _script = _handler({"leads": [(True, {"data": []})]})
    assert await reset.reset_leads() is True
    reset.execute_query = MagicMock(side_effect=RuntimeError("delete down"))  # type: ignore[method-assign]
    assert await reset.reset_leads() is False

    settings = MagicMock()
    settings.get_all_settings.return_value = {}
    monkeypatch.setattr("src.server.services.settings_service.SettingsService", lambda *_a, **_k: settings)
    scorer, _script = _handler({})
    assert await scorer.calculate_lead_score("VP Engineering") == 95
    assert await scorer.calculate_lead_score("Machine Learning Engineer") == 85
    assert await scorer.calculate_lead_score("Senior Manager") == 70
    assert await scorer.calculate_lead_score(None) == 40

    settings.get_all_settings.return_value = {"SCORE_STRATEGIC": "not-int"}
    assert await scorer.calculate_lead_score("Founder") == 95

    monkeypatch.setattr(
        "src.server.services.settings_service.SettingsService",
        MagicMock(side_effect=RuntimeError("settings down")),
    )
    assert await scorer.calculate_lead_score("Founder") == 40


async def test_list_leads_allows_loop_progress_during_query(monkeypatch: pytest.MonkeyPatch) -> None:
    from threading import Event

    loop = asyncio.get_running_loop()
    progressed = Event()
    handler = LeadHandler(FakeSupabase())

    def delayed_query(*args, **kwargs):
        loop.call_soon_threadsafe(progressed.set)
        assert progressed.wait(timeout=1), "event loop blocked by synchronous lead query"
        return True, {"data": []}

    monkeypatch.setattr(handler, "execute_query", delayed_query)
    assert await handler.list_leads(user_id="sales-1", role="sales") == []


async def test_pipeline_projection_preserves_sales_filter_and_full_query():
    handler, script = _handler({"leads": [(True, {"data": []}), (True, {"data": []})]})
    await handler.list_leads("sales-1", "sales", pipeline=True)
    await handler.list_leads("sales-1", "sales")
    slim, full = script.calls
    assert slim.ops[1:] == full.ops[1:]
    assert any(op == "or" and "sales-1" in str(args) for op, args in slim.ops)
    assert full.ops[0] == ("select", (("*",), {}))
    assert slim.ops[0] == ("select", (("id,company_name,job_title,status,created_at",), {}))
