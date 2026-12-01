from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.marketing_service import MarketingService


class TestMarketingServiceDelegation:
    @pytest.mark.asyncio
    async def test_lead_handler_and_search_jobs_delegation(self) -> None:
        sb = MagicMock()
        svc = MarketingService(supabase_client=sb)

        fake_job = JobData(title="AI Eng", company="Acme")
        jb_inst = MagicMock()
        jb_inst.search_jobs = AsyncMock(return_value=[fake_job])
        jb_inst.identify_leads_and_save = AsyncMock(return_value=1)

        with patch("src.server.services.job_board_service.JobBoardService", return_value=jb_inst):
            jobs = await svc.search_jobs("AI", limit=5, page=1)
        assert jobs == [fake_job]

        lh_inst = MagicMock()
        lh_inst.list_leads = AsyncMock(return_value=[{"id": "l1"}])
        lh_inst.create_lead = AsyncMock(return_value=(True, {"id": "l1"}))
        lh_inst.update_lead = AsyncMock(return_value=(True, {"id": "l1"}))
        lh_inst.promote_to_vendor = AsyncMock(return_value=(True, {"id": "v1"}))
        lh_inst.reset_leads = AsyncMock(return_value=True)
        lh_inst.calculate_lead_score = AsyncMock(return_value=85)

        with patch("src.server.services.marketing.lead_handler.LeadHandler", return_value=lh_inst):
            assert await svc.list_leads("u1", "admin") == [{"id": "l1"}]
            assert await svc.create_lead({"company_name": "A"}, "u1") == (True, {"id": "l1"})
            assert await svc.update_lead("l1", {"status": "qualified"}) == (True, {"id": "l1"})
            assert await svc.promote_to_vendor("l1", "V", None, None, "u1") == (True, {"id": "v1"})
            assert await svc.reset_leads() is True
            assert await svc._calculate_lead_score("AI Architect") == 85

    @pytest.mark.asyncio
    async def test_content_analytics_and_manager_alerts_delegation(self) -> None:
        sb = MagicMock()
        svc = MarketingService(supabase_client=sb)

        ch_inst = MagicMock()
        ch_inst.generate_pitch = AsyncMock(return_value={"pitch": "hi"})
        ch_inst.generate_visual_asset = AsyncMock(return_value={"url": "x"})
        ch_inst.draft_blog = AsyncMock(return_value=(True, {"id": "b1"}))
        ch_inst.draft_from_leads = AsyncMock(return_value=(True, {"id": "b2"}))
        ch_inst.submit_blog = AsyncMock(return_value=(True, {"id": "b1"}))
        ch_inst.process_approval = AsyncMock(return_value=True)
        ch_inst.generate_reject_suggestion = AsyncMock(return_value={"suggestion": "fix"})
        ch_inst.get_pending_approvals = AsyncMock(return_value={"items": []})
        ch_inst.get_content_context = AsyncMock(return_value={"ctx": "ok"})
        ch_inst.calculate_ai_score = MagicMock(return_value=90)

        with patch("src.server.services.marketing.content_handler.ContentHandler", return_value=ch_inst):
            assert await svc.generate_pitch("Acme", "AI") == {"pitch": "hi"}
            assert await svc.generate_visual_asset("neon") == {"url": "x"}
            assert await svc.draft_blog("AI", None, None) == (True, {"id": "b1"})
            assert await svc.draft_from_leads(["l1"]) == (True, {"id": "b2"})
            assert await svc.submit_blog("b1") == (True, {"id": "b1"})
            assert await svc.process_approval("blog", "b1", "approve", None) is True
            assert await svc.generate_reject_suggestion("blog", "b1") == {"suggestion": "fix"}
            assert await svc.get_pending_approvals() == {"items": []}
            assert await svc.get_content_context("s1", "blog") == {"ctx": "ok"}
            assert svc._calculate_ai_score("hello") == 90

        ah_inst = MagicMock()
        ah_inst.get_marketing_stats = AsyncMock(return_value={"leads": 1})
        ah_inst.get_marketing_trends = AsyncMock(return_value={"trends": []})
        ah_inst.get_combined_sources = AsyncMock(return_value=[{"id": "s1"}])
        ah_inst.run_sentinel = AsyncMock(return_value={"alerts": 0})
        ah_inst.seed_knowledge = AsyncMock(return_value={"seeded": 2})

        with patch("src.server.services.marketing.analytics_handler.AnalyticsHandler", return_value=ah_inst):
            assert await svc.get_marketing_stats() == {"leads": 1}
            assert await svc.get_marketing_trends() == {"trends": []}
            assert await svc.get_combined_sources("u1") == [{"id": "s1"}]
            assert await svc.run_sentinel() == {"alerts": 0}
            assert await svc.seed_knowledge() == {"seeded": 2}

        svc.execute_query = MagicMock(return_value=(True, {"data": [{"id": "a1"}]}))  # type: ignore[method-assign]
        assert await svc.get_manager_alerts(limit=10) == [{"id": "a1"}]
        svc.execute_query = MagicMock(return_value=(False, {}))  # type: ignore[method-assign]
        assert await svc.get_manager_alerts(limit=10) == []
