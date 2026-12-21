from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.enrichment_service import (
    EnrichmentService,
    normalize_website_candidate,
    verify_contact_fields_against_page,
)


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
    assert updated["enrichment_status"] == "completed"
    assert updated["contact_name"] == "謝志彥"
    assert updated["location"] == "台北市松山區 南京東路四段"
    assert updated["salary"] == "月薪80,000~120,000元"
    # Job-board profile URLs must never be stored as official company website
    assert updated["company_website"] is None
    assert updated["company_employees"] == "150人"
    assert updated["industry"] == "電腦軟體服務業"
    assert updated["appear_date"] == "2026/11/26"
    assert "contact_email" not in updated
    assert "last_enriched_at" in updated
    assert "data_last_verified_at" not in updated
    # Existing enrichment_score must not be overwritten with constant-75 completeness formula (AUC=0.500)
    assert "enrichment_score" not in updated


@pytest.mark.asyncio
async def test_enrich_lead_skips_when_already_completed() -> None:
    mock_supabase = MagicMock()
    mock_supabase.table().select().eq().execute.return_value.data = [{
        "id": "lead-done",
        "company_name": "Done Corp",
        "enrichment_status": "completed",
        "industry": "電腦軟體服務業",
        "company_website": "https://www.relay.com.tw/",
    }]

    with (
        patch("src.server.services.enrichment_service.get_supabase_client", return_value=mock_supabase),
        patch(
            "src.server.services.crawling.clients.job104_client.Job104Crawler.fetch_job_detail_by_url",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        assert await EnrichmentService.enrich_lead("lead-done") is True
        mock_fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_enrich_lead_runs_when_completed_but_missing_website_or_industry() -> None:
    mock_supabase = MagicMock()
    mock_supabase.table().select().eq().execute.return_value.data = [{
        "id": "lead-incomplete",
        "company_name": "Incomplete Corp",
        "source_job_url": "https://www.104.com.tw/job/98it7",
        "enrichment_status": "completed",
        "industry": None,
        "company_website": None,
    }]

    with (
        patch("src.server.services.enrichment_service.get_supabase_client", return_value=mock_supabase),
        patch(
            "src.server.services.crawling.clients.job104_client.Job104Crawler.fetch_job_detail_by_url",
            new_callable=AsyncMock,
            return_value={"industry": "半導體製造業", "company_website": "https://www.relay.com.tw/"},
        ) as mock_fetch,
    ):
        assert await EnrichmentService.enrich_lead("lead-incomplete") is True
        mock_fetch.assert_awaited_once()
        updated = mock_supabase.table().update.call_args[0][0]
        assert updated["industry"] == "半導體製造業"
        assert updated["company_website"] == "https://www.relay.com.tw/"


def test_normalize_website_and_verify_contact_against_page() -> None:
    assert normalize_website_candidate("www.revlis.com.tw") == "https://www.revlis.com.tw"
    assert normalize_website_candidate("https://www.relay.com.tw/") == "https://www.relay.com.tw/"
    assert normalize_website_candidate("") is None

    # Double hit (e.g. Toward / relay.com.tw)
    phone, email = verify_contact_fields_against_page(
        "聯絡我們 TEL: (02) 8227-6000 Email: support@toward.com",
        "02-8227-6000",
        "support@toward.com",
    )
    assert phone == "02-8227-6000"
    assert email == "support@toward.com"

    # Phone hit only, unverified email stays None (e.g. sbc-biotech.com homepage)
    phone2, email2 = verify_contact_fields_against_page(
        "服務專線 02-2657-7773",
        "02-2657-7773",
        "denmarking@sbc-biotech.com",
    )
    assert phone2 == "02-2657-7773"
    assert email2 is None


@pytest.mark.asyncio
async def test_verify_and_enrich_contact_fail_closed_and_verified_write() -> None:
    mock_sb = MagicMock()
    mock_sb.table().select().eq().limit().execute.return_value.data = [{
        "id": "lead-v1",
        "company_name": "拓緯股份有限公司",
        "location": "新北市中和區",
        "company_website": "https://www.104.com.tw/company/alzlm2o",
        "contact_phone": None,
        "contact_email": None,
    }]

    mock_http_ok = MagicMock(status_code=200, text="TEL: 02-8227-6000 Email: support@toward.com")
    mock_http_ok.url = "https://www.relay.com.tw/"
    mock_client_ok = MagicMock()
    mock_client_ok.get = AsyncMock(return_value=mock_http_ok)
    mock_cm_ok = AsyncMock()
    mock_cm_ok.__aenter__.return_value = mock_client_ok
    mock_cm_ok.__aexit__.return_value = False

    with (
        patch("src.server.services.settings_service.SettingsService.get_all_settings", return_value={}),
        patch(
            "src.server.services.marketing.sales_pitch.resolve_official_website",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "src.server.services.enrichment_service.lookup_contact_via_grounding",
            new_callable=AsyncMock,
            return_value=("https://www.relay.com.tw/", "02-8227-6000", "support@toward.com"),
        ),
        patch("src.server.services.contact_verifier.httpx.AsyncClient", return_value=mock_cm_ok),
    ):
        res = await EnrichmentService.verify_and_enrich_contact("lead-v1", supabase_client=mock_sb)

    assert res == {
        "company_website": "https://www.relay.com.tw/",
        "contact_phone": "02-8227-6000",
        "contact_email": "support@toward.com",
    }
    mock_sb.table().update.assert_called_with(res)

    # Redirect to job board must NOT write company_website
    mock_sb.table().update.reset_mock()
    mock_http_redir = MagicMock(status_code=200, text="104 page")
    mock_http_redir.url = "https://www.104.com.tw/company/fake"
    mock_client_ok.get = AsyncMock(return_value=mock_http_redir)
    with (
        patch("src.server.services.settings_service.SettingsService.get_all_settings", return_value={}),
        patch(
            "src.server.services.marketing.sales_pitch.resolve_official_website",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "src.server.services.enrichment_service.lookup_contact_via_grounding",
            new_callable=AsyncMock,
            return_value=("https://www.example.com/", "02-1234-5678", "hi@example.com"),
        ),
        patch("src.server.services.contact_verifier.httpx.AsyncClient", return_value=mock_cm_ok),
    ):
        res_bad = await EnrichmentService.verify_and_enrich_contact("lead-v1", supabase_client=mock_sb)

    assert res_bad == {"company_website": None, "contact_phone": None, "contact_email": None}
    mock_sb.table().update.assert_not_called()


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
