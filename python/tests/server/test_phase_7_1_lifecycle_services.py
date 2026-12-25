"""Phase 7.1 Wave 1 tests: BlogLifecycleService & LeadLifecycleService single state machines."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.server.schemas.blog_quality_settings import BlogQualityConfig
from src.server.schemas.scheduler_settings import SchedulerConfig
from src.server.services.marketing.blog_lifecycle_service import BlogLifecycleService
from src.server.services.marketing.lead_lifecycle_service import LeadLifecycleService
from src.server.services.shared_constants import BlogStatusEnum, LeadStatusEnum


def _make_fake_supabase(return_rows: list[dict] | None = None) -> tuple[MagicMock, list[dict]]:
    captured: list[dict] = []
    sb = MagicMock()

    def _table(name: str) -> MagicMock:
        tbl = MagicMock()

        def _update(payload: dict) -> MagicMock:
            captured.append({"table": name, "payload": payload})
            upd = MagicMock()
            upd.eq.return_value = upd
            upd.execute.return_value = SimpleNamespace(data=return_rows or [{"id": "row-1", **payload}])
            return upd

        tbl.update.side_effect = _update
        sel = MagicMock()
        sel.lt.return_value = sel
        sel.not_ = sel
        sel.in_.return_value = sel
        sel.order.return_value = sel
        sel.limit.return_value = sel
        sel.execute.return_value = SimpleNamespace(data=return_rows or [])
        tbl.select.return_value = sel
        return tbl

    sb.table.side_effect = _table
    return sb, captured


def test_blog_lifecycle_rejects_invalid_status_and_publish_at() -> None:
    sb, _ = _make_fake_supabase()
    svc = BlogLifecycleService(sb)

    with pytest.raises(ValueError, match="Invalid blog_posts status"):
        svc.update_post_fields("post-1", {"status": "bogus_status"})

    with pytest.raises(ValueError, match="publish_at"):
        svc.update_post_fields("post-1", {"status": BlogStatusEnum.PUBLISHED.value, "publish_at": "2026-12-18T00:00:00Z"})


def test_blog_lifecycle_approve_sets_publish_date_and_ssot_status() -> None:
    sb, captured = _make_fake_supabase()
    svc = BlogLifecycleService(sb)

    ok, _ = svc.approve_and_publish("post-1", notes="LGTM", score=92)
    assert ok is True
    assert len(captured) == 1
    payload = captured[0]["payload"]
    assert payload["status"] == BlogStatusEnum.PUBLISHED.value
    assert payload["publish_date"]
    assert payload["review_notes"] == "LGTM"
    assert payload["ai_score"] == 92


def test_blog_lifecycle_submit_for_review_uses_live_ssot_threshold() -> None:
    sb, captured = _make_fake_supabase()
    svc = BlogLifecycleService(sb)

    with patch("src.server.services.marketing.blog_lifecycle_service.load_settings_model", return_value=BlogQualityConfig(BLOG_MIN_SEND_SCORE=88)):
        ok_low, status_low, _ = svc.submit_for_review("post-low", score=86)
        ok_high, status_high, _ = svc.submit_for_review("post-high", score=90)

    assert ok_low is True and status_low == BlogStatusEnum.CHANGES_REQUESTED.value
    assert ok_high is True and status_high == BlogStatusEnum.REVIEW.value
    assert captured[0]["payload"]["status"] == BlogStatusEnum.CHANGES_REQUESTED.value
    assert captured[1]["payload"]["status"] == BlogStatusEnum.REVIEW.value


def test_blog_lifecycle_evaluate_publish_gate_blocks_missing_cover() -> None:
    sb, _ = _make_fake_supabase()
    svc = BlogLifecycleService(sb)

    with (
        patch("src.server.services.marketing.blog_lifecycle_service.load_settings_model", return_value=BlogQualityConfig(BLOG_MIN_SEND_SCORE=85)),
        patch("src.server.services.marketing.blog_lifecycle_service.GuardrailService.score_b2b_article", return_value=(92, [])),
    ):
        passed_no_cover, score, reasons, min_score = svc.evaluate_publish_gate(
            title="Test", content="Valid B2B content", image_url=""
        )
        passed_with_cover, _, _, _ = svc.evaluate_publish_gate(
            title="Test", content="Valid B2B content", image_url="https://example.com/cover.png"
        )

    assert score == 92 and min_score == 85
    assert passed_no_cover is False
    assert any("image_url" in r for r in reasons)
    assert passed_with_cover is True


def test_lead_lifecycle_normalizes_legacy_aliases_and_rejects_unknown() -> None:
    sb, captured = _make_fake_supabase()
    svc = LeadLifecycleService(sb)

    svc.update_lead_fields("lead-1", {"status": "LOST"})
    svc.update_lead_fields("lead-2", {"status": "won"})
    assert captured[0]["payload"]["status"] == LeadStatusEnum.ARCHIVED.value
    assert captured[1]["payload"]["status"] == LeadStatusEnum.CONVERTED.value

    with pytest.raises(ValueError, match="Invalid leads status"):
        svc.update_lead_fields("lead-3", {"status": "totally_invalid"})


def test_lead_lifecycle_contacted_dormant_and_stale_query() -> None:
    sb, captured = _make_fake_supabase(return_rows=[{"id": "lead-9", "company_name": "Acme", "enrichment_score": 88}])
    svc = LeadLifecycleService(sb)

    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    ok_c, _, next_dt = svc.mark_contacted("lead-9", followup_days=5, now=now)
    ok_d, _ = svc.mark_dormant("lead-9", reason="stale_7d_auto_dormant")

    assert ok_c is True
    assert next_dt.strftime("%Y-%m-%d") == "2026-12-23"
    assert captured[0]["payload"]["status"] == LeadStatusEnum.CONTACTED.value
    assert ok_d is True
    assert captured[1]["payload"]["status"] == LeadStatusEnum.DORMANT.value
    assert captured[1]["payload"]["auto_archived_reason"] == "stale_7d_auto_dormant"

    with patch("src.server.services.marketing.lead_lifecycle_service.load_settings_model", return_value=SchedulerConfig(STALE_LEAD_THRESHOLD_DAYS=10)):
        days, stale = svc.fetch_stale_leads(limit=3)
    assert days == 10
    assert len(stale) == 1

    # Verify plain update_lead_fields({"status": "contacted"}) auto-populates last_contacted_at & next_followup_date
    svc.update_lead_fields("lead-web", {"status": LeadStatusEnum.CONTACTED.value})
    web_payload = captured[-1]["payload"]
    assert web_payload["status"] == LeadStatusEnum.CONTACTED.value
    assert web_payload["last_contacted_at"]
    assert web_payload["next_followup_date"]


def test_schedule_verified_case_archive_respects_human_approved_override() -> None:
    from unittest.mock import AsyncMock

    from src.server.schemas.settings import RagConfig
    from src.server.services.marketing.blog_lifecycle_service import schedule_verified_case_archive

    sb, _ = _make_fake_supabase()
    mock_lib = MagicMock()
    mock_lib.archive_verified_case_study = AsyncMock(return_value="case-post-1")
    post_data = {"title": "Editorial Post", "content": "Body", "excerpt": "Summary", "ai_score": 65}

    with (
        patch("src.server.services.settings_service.load_settings_model", return_value=RagConfig(KNOWLEDGE_AUTO_ARCHIVE_MIN_SCORE=85)),
        patch("src.server.services.librarian_service.LibrarianService", return_value=mock_lib),
        patch("asyncio.create_task", side_effect=lambda coro: coro.close()) as mock_task,
    ):
        assert schedule_verified_case_archive(sb, "post-1", post_data, score=65, human_approved=False) is False
        mock_task.assert_not_called()
        assert schedule_verified_case_archive(sb, "post-1", post_data, score=65, human_approved=True) is True
        mock_task.assert_called_once()
