from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from server.services.enrichment_service import EnrichmentService


@pytest.mark.asyncio
async def test_enrich_lead_success():
    """
    Test that enrich_lead fetches real 104 detail payload without fabricating mock emails or funding.
    """
    mock_supabase = MagicMock()
    mock_supabase.table().select().eq().execute.return_value.data = [{
        "id": "lead-123",
        "company_name": "Test Corp",
        "source_job_url": "https://www.104.com.tw/job/8abc123",
        "enrichment_status": None,
    }]

    real_payload = {
        "description": "AI platform lead",
        "location": "台北市松山區 南京東路四段",
        "salary": "月薪80,000~120,000元",
        "contact_name": "謝志彥",
        "company_website": "https://www.104.com.tw/company/test123",
        "appear_date": "2026/11/26",
        "company_employees": "150人",
        "industry": "電腦軟體服務業",
    }

    with (
        patch("server.services.enrichment_service.get_supabase_client", return_value=mock_supabase),
        patch(
            "server.services.crawling.clients.job104_client.Job104Crawler.fetch_job_detail_by_url",
            new_callable=AsyncMock,
            return_value=real_payload,
        ),
    ):
        success = await EnrichmentService.enrich_lead("lead-123")

        assert success is True
        mock_supabase.table().update.assert_called()
        args, _ = mock_supabase.table().update.call_args
        updated = args[0]
        assert updated["enrichment_status"] == "success"
        assert updated["contact_name"] == "謝志彥"
        assert updated["location"] == "台北市松山區 南京東路四段"
        assert updated["salary"] == "月薪80,000~120,000元"
        assert updated["company_website"] == "https://www.104.com.tw/company/test123"
        assert "contact_email" not in updated
        assert "last_enriched_at" in updated
        assert "data_last_verified_at" not in updated
        # Score: 20 (base) + 20 (contact_name) + 15 (source_job_url default) + 10 (website) + 10 (salary) = 75
        assert updated["enrichment_score"] == 75


@pytest.mark.asyncio
async def test_enrich_lead_without_source_url_marks_no_source_data():
    """
    Test that enrich_lead refuses to fabricate data when source_job_url is missing.
    """
    mock_supabase = MagicMock()
    mock_supabase.table().select().eq().execute.return_value.data = [{
        "id": "lead-no-url",
        "company_name": "No URL Corp",
        "source_job_url": None,
        "enrichment_status": None,
    }]

    with patch("server.services.enrichment_service.get_supabase_client", return_value=mock_supabase):
        success = await EnrichmentService.enrich_lead("lead-no-url")

        assert success is False
        args, _ = mock_supabase.table().update.call_args
        assert args[0]["enrichment_status"] == "no_source_data"
        assert "contact_email" not in args[0]


@pytest.mark.asyncio
async def test_prune_stale_leads():
    """
    Test that prune_stale_leads archives old leads using batch update.
    """
    mock_supabase = MagicMock()

    # Mock the update chain and final response
    # In batch mode, we call .update().lt().lt().neq().neq().execute()
    mock_update_chain = mock_supabase.table().update.return_value
    mock_update_chain.lt.return_value = mock_update_chain
    mock_update_chain.neq.return_value = mock_update_chain

    # The final .execute() returns the list of modified records
    mock_update_chain.execute.return_value.data = [
        {"id": "lead-old-1", "status": "archived"},
        {"id": "lead-old-2", "status": "archived"},
    ]

    with patch("server.services.enrichment_service.get_supabase_client", return_value=mock_supabase):
        count = await EnrichmentService.prune_stale_leads()

        # Should return 2 based on the mock data length
        assert count == 2

        # Verify single batch update call instead of individual ones
        mock_supabase.table().update.assert_called_once()

        # Verify parameters of the update
        args, _ = mock_supabase.table().update.call_args
        assert args[0]["status"] == "archived"
        assert args[0]["auto_archived_reason"] == "stale_low_quality"
