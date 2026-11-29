"""Unit tests for marketing stats, trends, seeding, and combined sources."""

import os
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.server.services.marketing.analytics_handler import AnalyticsHandler
from tests.fake_query import FakeSupabase, ScriptedQuery


def _handler(responses: dict[str, list[tuple[bool, object]]]) -> AnalyticsHandler:
    handler = AnalyticsHandler(FakeSupabase())
    handler.execute_query = ScriptedQuery(responses)  # type: ignore[method-assign]
    return handler


async def test_marketing_stats_and_trends_cover_success_and_failure() -> None:
    handler = _handler(
        {
            "leads": [
                (True, {"count": 4}),
                (True, {"count": 1}),
            ],
            "blog_posts": [(True, {"count": 2})],
        }
    )
    stats = await handler.get_marketing_stats()
    assert stats["total_leads"] == 4
    assert stats["total_blog_posts"] == 2
    assert stats["conversion_rate"] == 25.0
    assert stats["active_campaigns"] == 2

    empty = _handler(
        {
            "leads": [(True, {}), (True, {})],
            "blog_posts": [(True, {})],
        }
    )
    stats = await empty.get_marketing_stats()
    assert stats["conversion_rate"] == 0

    broken = _handler({})
    broken.execute_query = MagicMock(side_effect=RuntimeError("stats down"))  # type: ignore[method-assign]
    assert "error" in await broken.get_marketing_stats()

    trends = _handler(
        {
            "marketing_trends": [
                (True, {"data": [{"data": [{"keyword": "rag"}]}]}),
                (True, {"data": [{"data": {"nodes": 1}}]}),
            ]
        }
    )
    payload = await trends.get_marketing_trends()
    assert payload["keyword_growth"] == [{"keyword": "rag"}]
    assert payload["sankey_flow"] == {"nodes": 1}

    quiet = _handler({"marketing_trends": [(False, {}), (True, {"data": []})]})
    payload = await quiet.get_marketing_trends()
    assert payload == {"keyword_growth": [], "sankey_flow": {}}

    quiet.execute_query = MagicMock(side_effect=RuntimeError("trends down"))  # type: ignore[method-assign]
    assert await quiet.get_marketing_trends() == {"keyword_growth": [], "sankey_flow": {}}


async def test_run_sentinel_triggers_the_scheduler(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = AsyncMock()
    scheduler = MagicMock()
    scheduler.run_business_sentinel = sentinel
    monkeypatch.setattr("src.server.services.scheduler_service.scheduler_service", scheduler)
    handler = _handler({})
    result = await handler.run_sentinel()
    assert result["status"] == "triggered"
    sentinel.assert_awaited()


async def test_seed_knowledge_indexes_text_files_and_reports_gaps(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    resource = tmp_path / "resource"
    resource.mkdir()
    (resource / "guide.md").write_text("# Guide", encoding="utf-8")
    (resource / "empty.txt").write_text("  \n", encoding="utf-8")
    (resource / "bad.md").write_text("boom", encoding="utf-8")
    (resource / "picture.png").write_bytes(b"png")
    (resource / ".hidden.md").write_text("skip", encoding="utf-8")

    real_exists = os.path.exists
    real_walk = os.walk
    primary = "/app/frontend_public/aus/156_resource"
    secondary = "../enduser-ui-fe/public/aus/156_resource"

    def exists(path: str) -> bool:
        if path == primary:
            return True
        if path == secondary:
            return False
        return real_exists(path)

    def walk(path: str, *args: object, **kwargs: object):
        if path == primary:
            yield str(resource), [], ["guide.md", "empty.txt", "bad.md", "picture.png", ".hidden.md", "DS_Store"]
            return
        yield from real_walk(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "exists", exists)
    monkeypatch.setattr(os, "walk", walk)
    archive = AsyncMock(side_effect=[None, RuntimeError("index down")])
    librarian = MagicMock()
    librarian.archive_file = archive
    monkeypatch.setattr("src.server.services.marketing.analytics_handler.LibrarianService", lambda: librarian)

    handler = _handler({})
    result = await handler.seed_knowledge()
    assert result["status"] == "completed"
    assert result["total_files"] == 3
    assert result["indexed_count"] == 1
    assert result["errors"][0].startswith("bad.md")

    def missing(path: str) -> bool:
        if path in (primary, secondary):
            return False
        return real_exists(path)

    monkeypatch.setattr(os.path, "exists", missing)
    missing_result = await handler.seed_knowledge()
    assert "not found" in missing_result["error"]

    def secondary_only(path: str) -> bool:
        if path == primary:
            return False
        if path == secondary:
            return True
        return real_exists(path)

    def walk_raises(path: str, *args: object, **kwargs: object):
        if path == secondary:
            raise RuntimeError("walk down")
        yield from real_walk(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "exists", secondary_only)
    monkeypatch.setattr(os, "walk", walk_raises)
    failed = await handler.seed_knowledge()
    assert "Seeding failed" in failed["error"]


async def test_combined_sources_sorts_leads_tasks_and_blogs() -> None:
    handler = _handler(
        {
            "leads": [
                (
                    True,
                    {
                        "data": [
                            {
                                "id": "lead-1",
                                "company_name": "Acme",
                                "enrichment_score": 80,
                                "identified_need": "n" * 120,
                                "created_at": "2026-11-01T00:00:00Z",
                            }
                        ]
                    },
                )
            ],
            "archon_tasks": [
                (
                    True,
                    {
                        "data": [
                            {
                                "id": "task-1",
                                "title": "Follow up",
                                "description": "d" * 120,
                                "created_at": "2026-11-03T00:00:00Z",
                            }
                        ]
                    },
                )
            ],
            "blog_posts": [
                (
                    False,
                    {"data": []},
                )
            ],
        }
    )
    sources = await handler.get_combined_sources("user-1")
    assert [item["type"] for item in sources] == ["task", "lead"]
    assert len(sources[1]["summary"]) == 100

    blogs = _handler(
        {
            "leads": [(False, {})],
            "archon_tasks": [(True, {"data": []})],
            "blog_posts": [
                (
                    True,
                    {
                        "data": [
                            {
                                "id": "blog-1",
                                "title": "Draft",
                                "ai_score": 70,
                                "excerpt": "excerpt",
                                "created_at": "2026-11-02T00:00:00Z",
                                "status": "draft",
                            }
                        ]
                    },
                )
            ],
        }
    )
    sources = await blogs.get_combined_sources("user-1")
    assert sources[0]["type"] == "blog"
    assert sources[0]["status"] == "draft"
