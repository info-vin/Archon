from src.server.services.stats import StatsService


def test_calculate_ai_score_grounded_logic():
    stats = StatsService()

    # 1. Test basic quality (Word count based)
    assert stats.calculate_ai_score("Very short content") == 50  # < 50 words penalty

    long_content = "Word " * 201  # 200+ words to pass all length checks
    assert stats.calculate_ai_score(long_content) == 100

    # 2. Test Technical Metadata (Phase 4.6.15 Physical indicators)
    meta_fail = {"returncode": 1, "lint_passed": False}
    # Length passes (100) - technical penalty (40 + 15) = 45
    score_fail = stats.calculate_ai_score("Word " * 201, meta_fail)
    assert score_fail == 45

    meta_pass = {"returncode": 0, "lint_passed": True}
    score_pass = stats.calculate_ai_score("Word " * 201, meta_pass)
    assert score_pass == 100

    # 3. Test required terms
    meta_terms = {"required_terms": ["Archon"]}
    # Length passes (100) - Missing keyword (10) = 90
    assert stats.calculate_ai_score("Word " * 201, meta_terms) == 90
    # Length passes (100) + Keyword (0 penalty) = 100
    assert stats.calculate_ai_score("Word " * 201 + " Archon", meta_terms) == 100

    # 4. Test Safety
    assert stats.calculate_ai_score("This contains CONFIDENTIAL information." + " Word" * 200) == 50


def test_parse_iso_datetime_and_duration():
    from src.server.services.stats._helpers import calc_duration_hours, parse_iso_datetime

    dt = parse_iso_datetime("2026-11-29T00:00:00Z")
    assert dt is not None and dt.year == 2026
    assert parse_iso_datetime("not-a-date") is None
    assert parse_iso_datetime(None) is None
    assert calc_duration_hours("2026-11-29T00:00:00Z", "2026-11-29T02:30:00Z") == 2.5


async def test_stats_domains_contracts_with_mocked_queries():
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock, MagicMock

    now_iso = datetime.now(UTC).isoformat()
    stats = StatsService(supabase_client=MagicMock())

    # 1. Knowledge ROI
    stats.knowledge_metrics.execute_query_async = AsyncMock(
        side_effect=[
            (True, {"data": [{"source_id": "s1", "source_url": "https://a.test", "created_at": now_iso}]}),
            (True, {"data": [{"source_id": "s1", "created_at": now_iso}]}),
        ]
    )
    roi = await stats.get_knowledge_roi()
    assert roi["overall_conversion"] == 100.0
    assert "trend" in roi

    # 2. Marketing Intelligence
    stats.marketing_metrics.execute_query_async = AsyncMock(
        return_value=(
            True,
            {
                "data": [
                    {
                        "status": "converted",
                        "job_title": "Senior AI Engineer",
                        "created_at": "2026-11-28T00:00:00Z",
                        "updated_at": "2026-11-28T03:00:00Z",
                    }
                ]
            },
        )
    )
    intel = await stats.get_marketing_intelligence()
    assert intel["total_leads"] == 1
    assert intel["funnel"]["converted"] == 1
    assert intel["distribution"]["AI/ML"] == 1
    assert intel["metrics"]["avg_conversion_hours"] == 3.0

    # 3. Collab Synergy
    stats.performance.execute_query_async = AsyncMock(
        side_effect=[
            (True, {"data": [{"id": "u1", "name": "Alice", "email": "alice@archon.com"}]}),
            (True, {"data": []}),
            (True, {"data": [{"author_name": "bob", "lead_id": "l1", "created_at": now_iso, "status": "published"}]}),
            (True, {"data": []}),
        ]
    )
    synergy = await stats.get_collab_synergy()
    assert synergy["snapshot"]["total_7d"] == 2
    assert synergy["snapshot"]["hot_bridge"] != "None"

    # 4. Agent XP Stats (xp_logs, cost_logs, profile overrides, archon_agents)
    stats.performance.execute_query_async = AsyncMock(
        side_effect=[
            (True, {"data": [{"details": {"agent_name": "Archon MarketBot", "xp_change": 10}}]}),
            (True, {"data": []}),
            (True, {"data": []}),
            (True, {"data": [{"id": "a11ce000-0000-0000-0000-000000000000", "agent_key": "market-bot", "name": "Archon MarketBot"}]}),
        ]
    )
    xp_stats = await stats.get_agent_xp_stats()
    assert len(xp_stats) > 0
    assert any(item["name"] == "Archon MarketBot" and item["total_xp"] == 10 for item in xp_stats)
