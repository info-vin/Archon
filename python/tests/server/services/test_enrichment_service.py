from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.enrichment_service import EnrichmentService


@pytest.mark.asyncio
async def test_enrich_lead_uses_real_104_payload_without_fake_data() -> None:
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
        patch("src.server.services.enrichment_service.get_supabase_client", return_value=mock_supabase),
        patch(
            "src.server.services.crawling.clients.job104_client.Job104Crawler.fetch_job_detail_by_url",
            new_callable=AsyncMock,
            return_value=real_payload,
        ),
    ):
        success = await EnrichmentService.enrich_lead("lead-123")

    assert success is True
    updated = mock_supabase.table().update.call_args[0][0]
    assert updated["enrichment_status"] == "success"
    assert updated["contact_name"] == "謝志彥"
    assert updated["location"] == "台北市松山區 南京東路四段"
    assert updated["salary"] == "月薪80,000~120,000元"
    assert updated["company_website"] == "https://www.104.com.tw/company/test123"
    assert updated["company_employees"] == "150人"
    assert updated["industry"] == "電腦軟體服務業"
    assert updated["appear_date"] == "2026/11/26"
    assert "contact_email" not in updated
    assert "last_enriched_at" in updated
    assert "data_last_verified_at" not in updated
    # Score: 20 (base) + 20 (contact_name) + 15 (source_job_url default) + 10 (website) + 10 (salary) = 75
    assert updated["enrichment_score"] == 75


@pytest.mark.asyncio
async def test_enrich_lead_without_source_url_marks_no_source_data() -> None:
    mock_supabase = MagicMock()
    mock_supabase.table().select().eq().execute.return_value.data = [{
        "id": "lead-no-url",
        "company_name": "No URL Corp",
        "source_job_url": None,
        "enrichment_status": None,
    }]

    with patch("src.server.services.enrichment_service.get_supabase_client", return_value=mock_supabase):
        success = await EnrichmentService.enrich_lead("lead-no-url")

    assert success is False
    updated = mock_supabase.table().update.call_args[0][0]
    assert updated["enrichment_status"] == "no_source_data"
    assert "contact_email" not in updated
