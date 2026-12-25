import os
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.job_board_service import JobBoardService
from src.server.services.llm.decisions_client import DecisionChoiceResult, DecisionsUnavailableError


@pytest.fixture
def mock_supabase():
    with patch("src.server.services.job_board_service.get_supabase_client") as mock_get_client:
        mock_client = Mock()
        mock_get_client.return_value = mock_client
        yield mock_client


@pytest.fixture(autouse=True)
def setup_agents_md(tmp_path, monkeypatch):
    """
    Mock the Path resolution so that it finds a fake AGENTS.md.
    """
    fake_project_root = tmp_path
    agents_md = fake_project_root / "AGENTS.md"
    agents_md.write_text("Test Core Text", encoding="utf-8")

    original_exists = os.path.exists
    original_open = open

    def mocked_exists(path):
        if "AGENTS.md" in str(path):
            return True
        return original_exists(path)

    def mocked_open(path, *args, **kwargs):
        if "AGENTS.md" in str(path):
            return original_open(str(agents_md), *args, **kwargs)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr("os.path.exists", mocked_exists)
    monkeypatch.setattr("builtins.open", mocked_open)


@pytest.mark.asyncio
async def test_search_jobs_fallback_to_mock():
    """
    Test that search_jobs falls back to mock data when API fails or returns empty,
    and correctly infers needs.
    """
    service = JobBoardService()
    from src.server.services.crawling.clients.job104_client import Job104Crawler
    with patch.object(Job104Crawler, "_fetch_from_104_sync", side_effect=Exception("Network Error")):
        jobs = await service.search_jobs("Data Analyst")

        # In Sync-Thru Real Data Mode, errors return empty list (No mock fallback)
        assert len(jobs) == 0


@pytest.mark.asyncio
async def test_identify_leads_and_save(mock_supabase):
    """
    Test that identify_leads_and_save attempts to insert new leads into Supabase.
    """
    service = JobBoardService()
    jobs = [
        JobData(
            title="Data Scientist",
            company="Test Corp",
            url="http://test/1",
            location="台北市大安區",
            identified_need="Need AI",
        )
    ]

    mock_select_builder = Mock()
    mock_select_builder.in_.return_value.execute.return_value = Mock(data=[])  # No existing lead

    mock_insert_builder = Mock()
    mock_insert_builder.execute.return_value = Mock(data=[{"id": "new-id"}])

    mock_table = Mock()
    mock_supabase.table.return_value = mock_table
    mock_table.select.return_value = mock_select_builder
    mock_table.insert.return_value = mock_insert_builder

    # BOUNDARY MOCKS: Mock LLM response and Embeddings instead of internal logic!
    async def mock_generate_llm_response(prompt_name, **kwargs):
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE Baseline Content"
        elif prompt_name == "ALICE_LEAD_JUDGE":
            return '{"category": "A", "confidence": 0.9, "reason": "Traditional enterprise needing AI"}'
        elif prompt_name == "ALICE_INFER_NEED":
            return "Need AI"
        return ""

    with patch.object(service.evaluator, 'generate_llm_response', side_effect=mock_generate_llm_response), \
         patch('src.server.services.embeddings.embedding_service.create_embedding', return_value=[1.0, 0.0]), \
         patch(
             'src.server.services.llm.decisions_client.decisions_client.classify_choice',
             new=AsyncMock(side_effect=DecisionsUnavailableError("unit test fallback")),
         ):

        # Make the similarity calculation return 1.0 (pass the threshold 0.67)
        with patch.object(service.evaluator, 'cosine_similarity', return_value=1.0):
            count = await service.identify_leads_and_save(jobs)

    assert count == 1
    mock_supabase.table.assert_called_with("leads")
    mock_table.insert.assert_called_once()
    inserted_data = mock_table.insert.call_args[0][0]
    assert inserted_data[0]["company_name"] == "Test Corp"
    assert "[A類" not in inserted_data[0]["identified_need"]
    assert "Decisions API" not in inserted_data[0]["identified_need"]
    assert inserted_data[0]["identified_need"] == "Need AI"


@pytest.mark.asyncio
async def test_identify_leads_skips_existing(mock_supabase):
    """
    Test that duplicates are skipped.
    """
    service = JobBoardService()
    jobs = [JobData(title="Data Scientist", company="Test Corp", url="http://test/1")]

    mock_select_builder = Mock()
    mock_select_builder.in_.return_value.execute.return_value = Mock(data=[{"source_job_url": "http://test/1"}])

    mock_table = Mock()
    mock_supabase.table.return_value = mock_table
    mock_table.select.return_value = mock_select_builder

    count = await service.identify_leads_and_save(jobs)

    assert count == 0
    mock_table.insert.assert_not_called()


@pytest.mark.asyncio
async def test_hybrid_funnel_fast_fail_vector():
    """
    Test Assertion 1: When similarity < 0.67, return None immediately.
    _llm_judge and _infer_need should not be called because LLM is bypassed.
    """
    service = JobBoardService()
    job = JobData(title="Plumber", company="Pipes", url="http://p", description="Fix pipes")

    mock_supabase = Mock()
    mock_supabase.table().select().in_().execute().data = []
    service.supabase = mock_supabase

    async def mock_generate_llm_response(prompt_name, **kwargs):
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE Baseline Content"
        return "FAIL" # Should not be called for others

    with patch.object(service.evaluator, 'generate_llm_response', side_effect=mock_generate_llm_response) as mock_llm, \
         patch('src.server.services.embeddings.embedding_service.create_embedding', return_value=[0.0, 1.0]):

        # Sim = 0.0 < 0.67
        with patch.object(service.evaluator, 'cosine_similarity', return_value=0.0):
            count = await service.identify_leads_and_save([job])

    assert count == 0
    # LLM should only be called for ALICE_HYDE_BASELINE, not for JUDGE or INFER_NEED
    calls = mock_llm.call_args_list
    assert len(calls) == 1
    assert calls[0][1]["prompt_name"] == "ALICE_HYDE_BASELINE"


@pytest.mark.asyncio
async def test_hybrid_funnel_fail_llm_judge():
    """
    Test Assertion 2: When similarity >= 0.67 but LLM Judge is NO, return None.
    """
    service = JobBoardService()
    job = JobData(title="AI Engineer", company="Competitor Corp", url="http://c", description="Build AI")

    mock_supabase = Mock()
    mock_supabase.table().select().in_().execute().data = []
    service.supabase = mock_supabase

    async def mock_generate_llm_response(prompt_name, **kwargs):
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE Baseline Content"
        elif prompt_name == "ALICE_LEAD_JUDGE":
            return '{"category": "C", "confidence": 0.92, "reason": "Competitor AI company"}' # Fail the judge
        return "FAIL"

    with patch.object(service.evaluator, 'generate_llm_response', side_effect=mock_generate_llm_response) as mock_llm, \
         patch('src.server.services.embeddings.embedding_service.create_embedding', return_value=[1.0, 0.0]), \
         patch(
             'src.server.services.llm.decisions_client.decisions_client.classify_choice',
             new=AsyncMock(side_effect=DecisionsUnavailableError("unit test fallback")),
         ):

        # Sim = 1.0 >= 0.67
        with patch.object(service.evaluator, 'cosine_similarity', return_value=1.0):
            count = await service.identify_leads_and_save([job])

    assert count == 0
    # Should be called for BASELINE and JUDGE, but not INFER_NEED
    calls = mock_llm.call_args_list
    assert len(calls) == 2
    prompt_names = [call[1]["prompt_name"] for call in calls]
    assert "ALICE_HYDE_BASELINE" in prompt_names
    assert "ALICE_LEAD_JUDGE" in prompt_names
    assert "ALICE_INFER_NEED" not in prompt_names


@pytest.mark.asyncio
async def test_hybrid_funnel_fail_decisions_api():
    """
    Test Assertion 2b: When Decisions API returns category C directly,
    ALICE_LEAD_JUDGE and ALICE_INFER_NEED are not called.
    """
    service = JobBoardService()
    job = JobData(title="AI Engineer", company="Competitor Corp", url="http://c", description="Build AI")

    mock_supabase = Mock()
    mock_supabase.table().select().in_().execute().data = []
    service.supabase = mock_supabase

    async def mock_generate_llm_response(prompt_name, **kwargs):
        if prompt_name == "ALICE_HYDE_BASELINE":
            return "HyDE Baseline Content"
        return "FAIL"

    decision_c = DecisionChoiceResult(choice="C", confidence=0.92, probabilities={"C": 0.92}, input_tokens=10)
    with patch.object(service.evaluator, 'generate_llm_response', side_effect=mock_generate_llm_response) as mock_llm, \
         patch('src.server.services.embeddings.embedding_service.create_embedding', return_value=[1.0, 0.0]), \
         patch(
             'src.server.services.llm.decisions_client.decisions_client.classify_choice',
             new=AsyncMock(return_value=decision_c),
         ) as mock_decide:

        with patch.object(service.evaluator, 'cosine_similarity', return_value=1.0):
            count = await service.identify_leads_and_save([job])

    assert count == 0
    mock_decide.assert_awaited_once()
    calls = mock_llm.call_args_list
    assert len(calls) == 1
    assert calls[0][1]["prompt_name"] == "ALICE_HYDE_BASELINE"


@pytest.mark.asyncio
async def test_hybrid_funnel_missing_agents_md(monkeypatch):
    """
    Test Fault Tolerance: If AGENTS.md is missing, _get_core_text returns None,
    and the funnel fails fast without crashing.
    """
    from src.server.services.job_board_service import LeadTriageError

    service = JobBoardService()
    job = JobData(
        title="System Admin",
        company="Traditional Corp",
        url="http://t",
        location="台北市大安區",
        description="Need automation",
    )

    # Undo the fixture's patch to simulate missing file
    original_exists = os.path.exists
    def mocked_exists(path):
        if "AGENTS.md" in str(path):
            return False # Force it to fail!
        return original_exists(path)
    monkeypatch.setattr("os.path.exists", mocked_exists)

    mock_supabase = Mock()
    mock_supabase.table().select().in_().execute().data = []
    service.supabase = mock_supabase

    with patch.object(service.evaluator, 'generate_llm_response') as mock_llm, \
         patch('src.server.services.embeddings.embedding_service.create_embedding') as mock_embed, \
         pytest.raises(LeadTriageError, match="HyDE baseline embedding unavailable"):

        await service.identify_leads_and_save([job])

    mock_supabase.table().insert.assert_not_called()
    # Embeddings shouldn't even be called because core_text is missing
    mock_embed.assert_not_called()
    mock_llm.assert_not_called()

@pytest.mark.asyncio
async def test_auto_fetch_pagination_fallback():
    """
    Test that auto_fetch_daily_leads iterates through pages for a keyword if no leads are found,
    but stops paging for that keyword once keyword_new_leads > 0.
    """
    service = JobBoardService()

    # Mock settings
    mock_config = Mock()
    mock_config.crawler_job_keywords = "Python,AI"
    mock_config.crawler_job_limit = 2
    mock_config.crawler_max_pages = 2
    mock_config.crawler_waf_delay_min = 0.0
    mock_config.crawler_waf_delay_max = 0.0

    with patch.object(service, '_get_crawler_config', return_value=mock_config):

        async def mock_search_jobs(keyword, limit, client, page):
            return [JobData(title=f"{keyword} Job P{page}", company="Test", url="http://test", description="")]

        with patch.object(service, 'search_jobs', side_effect=mock_search_jobs) as mock_search:

            async def mock_identify_leads(jobs):
                # Python finds a lead on page 1
                if "Python" in jobs[0].title and "P1" in jobs[0].title:
                    return 1
                # AI finds a lead on page 2
                if "AI" in jobs[0].title and "P2" in jobs[0].title:
                    return 1
                return 0

            with patch.object(service, 'identify_leads_and_save', side_effect=mock_identify_leads):
                service.crawler = Mock()
                service.crawler.create_session.return_value = Mock()

                total = await service.auto_fetch_daily_leads()

                # Should return 2 leads (1 from Python P1, 1 from AI P2)
                assert total == 2

                # search_jobs should have been called 3 times:
                # Python P1 (success -> breaks)
                # AI P1 (fail -> continues)
                # AI P2 (success -> breaks)
                assert mock_search.call_count == 3


def test_parse_job_detail_payload_extracts_all_verified_fields():
    from src.server.services.crawling.clients.job104_client import (
        extract_job_id_from_url,
        parse_job_detail_payload,
    )

    assert extract_job_id_from_url("https://www.104.com.tw/job/8abc123?jobsource=index_s") == "8abc123"
    assert extract_job_id_from_url("https://example.com/no-job") is None

    raw = {
        "data": {
            "jobDetail": {
                "jobDescription": "負責企業 AI 導入",
                "addressRegion": "台北市松山區",
                "addressDetail": "南京東路四段100號",
                "salary": "月薪80,000~120,000元",
            },
            "contact": {"hrName": "謝志彥"},
            "header": {
                "appearDate": "2026/11/26",
                "custUrl": "https://www.104.com.tw/company/testco",
            },
            "employees": "150人",
            "industry": "電腦軟體服務業",
        }
    }
    parsed = parse_job_detail_payload(raw)
    assert parsed["description"] == "負責企業 AI 導入"
    assert parsed["location"] == "台北市松山區 南京東路四段100號"
    assert parsed["salary"] == "月薪80,000~120,000元"
    assert parsed["contact_name"] == "謝志彥"
    assert parsed["company_website"] is None
    assert parsed["appear_date"] == "2026/11/26"
    assert parsed["company_employees"] == "150人"
    assert parsed["industry"] == "電腦軟體服務業"


def test_classify_dual_track_rules():
    from src.server.services.job_board_service import classify_dual_track

    # Taipei core (non-Neihu) + Category A -> both
    assert classify_dual_track(
        JobData(title="AI 架構師", company="Core Corp", location="台北市松山區", salary="月薪100,000元以上"),
        "A",
    ) == "both"

    # Neihu -> excluded from David, kept for Alice B2B consulting (within Taipei)
    assert classify_dual_track(
        JobData(title="AI 經理", company="Neihu Corp", location="台北市內湖區瑞光路", salary="待遇面議"),
        "A",
    ) == "alice"

    # New Taipei (non-Xizhi) -> eligible for both David and Alice; Xizhi -> excluded from David
    assert classify_dual_track(
        JobData(title="數位轉型顧問", company="Banqiao Mfg", location="新北市板橋區", salary="待遇面議"),
        "A",
    ) == "both"
    assert classify_dual_track(
        JobData(title="AI 應用工程師", company="Xizhi Mfg", location="新北市汐止區", salary="待遇面議"),
        "A",
    ) == "alice"

    # Category C (tech/product firm ineligible for Alice B2B) -> routed to David unless SI/agency
    assert classify_dual_track(
        JobData(title="資深 AI 工程師", company="Tech Product Co", location="新北市新莊區", salary="待遇面議"),
        "C",
        judge_reason="自有產品團隊，不需外部顧問",
    ) == "david"
    assert classify_dual_track(
        JobData(title="AI 工程師", company="SI Outsourcing", location="台北市大安區", salary="待遇面議"),
        "C",
        judge_reason="排除 SI 系統整合商",
    ) == "rejected"

    # Outer county (non-remote) -> rejected for both David and Alice
    assert classify_dual_track(
        JobData(title="數位轉型顧問", company="Taichung Mfg", location="台中市大甲區", salary="待遇面議"),
        "A",
    ) == "rejected"
    assert classify_dual_track(
        JobData(title="AI應用整合專員", company="Changhua Mfg", location="彰化縣線西鄉", salary="待遇面議"),
        "A",
    ) == "rejected"

    # Remote -> eligible for both David and Alice
    assert classify_dual_track(
        JobData(title="Senior AI Engineer (Remote)", company="Remote Co", location="新竹市", salary="待遇面議"),
        "B",
    ) == "both"

    # Hourly / Intern -> rejected for both tracks
    assert classify_dual_track(
        JobData(title="AI 應用工程師", company="Hourly Co", location="台北市大安區", salary="時薪210元"),
        "A",
    ) == "rejected"
    assert classify_dual_track(
        JobData(title="資料分析實習生", company="Intern Co", location="台北市信義區", salary="月薪30,000元"),
        "B",
    ) == "rejected"


def test_classify_dual_track_respects_ssot_config_overrides():
    from src.server.schemas.settings import CrawlerJobConfig
    from src.server.services.job_board_service import classify_dual_track

    custom_cfg = CrawlerJobConfig.model_validate({
        "DAVID_ALLOWED_REGIONS": "新竹市",
        "DAVID_EXCLUDED_REGIONS": "竹北",
    })
    assert classify_dual_track(
        JobData(title="AI 架構師", company="Hsinchu Co", location="新竹市東區", salary="待遇面議"),
        "A",
        config=custom_cfg,
    ) == "david"
    assert classify_dual_track(
        JobData(title="AI 架構師", company="Taipei Co", location="台北市大安區", salary="待遇面議"),
        "A",
        config=custom_cfg,
    ) == "alice"

    alice_override_cfg = CrawlerJobConfig.model_validate({
        "DAVID_ALLOWED_REGIONS": "新竹市",
        "ALICE_ALLOWED_REGIONS": "新竹市",
    })
    assert classify_dual_track(
        JobData(title="AI 架構師", company="Hsinchu Co", location="新竹市東區", salary="待遇面議"),
        "A",
        config=alice_override_cfg,
    ) == "both"
    assert classify_dual_track(
        JobData(title="AI 架構師", company="Taichung Co", location="台中市西屯區", salary="待遇面議"),
        "A",
        config=alice_override_cfg,
    ) == "rejected"


def test_build_linkedin_xray_url():
    from src.server.services.marketing.sales_pitch import build_linkedin_xray_url

    url = build_linkedin_xray_url("巨曜科技")
    assert url.startswith("https://www.google.com/search?q=")
    assert "tw.linkedin.com" in url
    assert "%E5%B7%A8%E6%9B%9C%E7%A7%91%E6%8A%80" in url


def test_crawler_config_fallback_and_log_archon():
    mock_sb = MagicMock()
    with patch("src.server.services.job_board_service.get_supabase_client", return_value=mock_sb):
        svc = JobBoardService()

    with patch("src.server.services.settings_service.SettingsService", side_effect=RuntimeError("db down")):
        cfg = svc._get_crawler_config()
        assert cfg.crawler_job_limit > 0

    svc.execute_query = MagicMock(side_effect=RuntimeError("insert fail"))
    # Must swallow logging error without crashing
    svc._log_archon("job_board_service", "ALERT", "msg")
    svc.execute_query.assert_called_once()


@pytest.mark.asyncio
async def test_search_jobs_sets_keyword_and_auto_fetch_handles_waf_block():
    from src.server.services.crawling.clients.job104_client import CrawlerBlockedException

    mock_sb = MagicMock()
    with patch("src.server.services.job_board_service.get_supabase_client", return_value=mock_sb):
        svc = JobBoardService()

    job = JobData(title="AI Eng", company="TestCo")
    svc.crawler.search_jobs = AsyncMock(return_value=[job])
    res = await svc.search_jobs("AI", limit=3, page=2)
    assert res[0].keyword == "AI"

    mock_session = MagicMock()
    svc.crawler.create_session = MagicMock(return_value=mock_session)
    svc._get_crawler_config = MagicMock(
        return_value=MagicMock(
            crawler_job_keywords="AI, Python",
            crawler_job_limit=5,
            crawler_max_pages=2,
            crawler_waf_delay_min=0,
            crawler_waf_delay_max=0,
        )
    )
    svc._log_archon = MagicMock()
    svc.search_jobs = AsyncMock(side_effect=CrawlerBlockedException("WAF 403"))

    with patch("src.server.services.job_board_service.asyncio.sleep", AsyncMock()):
        total = await svc.auto_fetch_daily_leads()

    assert total == 0
    svc._log_archon.assert_called_once()
    assert svc._log_archon.call_args.kwargs["level"] == "ALERT"
    # Stops on first keyword once WAF blocked
    assert svc.search_jobs.await_count == 1
    mock_session.close.assert_called_once()


@pytest.mark.asyncio
async def test_job104_crawler_skips_existing_urls_before_detail_sleep():
    """Verify existing URLs are filtered before sleeping and fetching job detail payloads."""
    from src.server.services.crawling.clients.job104_client import Job104Crawler

    existing_job = JobData(title="Old Python", company="OldCo", url="https://www.104.com.tw/job/old1", real_id="old1")
    new_job = JobData(title="New AI", company="NewCo", url="https://www.104.com.tw/job/new1", real_id="new1")

    crawler = Job104Crawler(skip_urls_fn=lambda urls: {"https://www.104.com.tw/job/old1"} if "https://www.104.com.tw/job/old1" in urls else set())
    crawler._fetch_from_104_sync = MagicMock(return_value=[existing_job, new_job])
    crawler._fetch_job_detail_payload_sync = MagicMock(return_value={"description": "RAG pipeline"})

    mock_session = MagicMock()
    mock_session.get.return_value = MagicMock(status_code=200)

    with patch("time.sleep") as mock_sleep:
        results = await crawler.search_jobs("AI", limit=5, client=mock_session, page=1)

    assert len(results) == 1
    assert results[0].url == "https://www.104.com.tw/job/new1"
    # Only the 1 new job reaches detail fetch, so i == 0 does not trigger inter-job sleep
    mock_sleep.assert_not_called()
    mock_session.get.assert_not_called()
    crawler._fetch_job_detail_payload_sync.assert_called_once_with(
        mock_session, "new1", "https://www.104.com.tw/job/new1", raise_on_block=True
    )


def test_job104_crawler_passes_area_codes_param():
    """Verify 104 search API receives configured SSOT area codes."""
    from src.server.services.crawling.clients.job104_client import Job104Crawler

    crawler = Job104Crawler(area_codes="6001001000,6001002000")
    mock_client = MagicMock()
    mock_client.get.return_value = MagicMock(
        status_code=200,
        headers={"content-type": "application/json"},
        json=lambda: {"data": []},
    )
    crawler._fetch_from_104_sync(mock_client, "AI", limit=5, page=1)
    passed_params = mock_client.get.call_args.kwargs["params"]
    assert passed_params["area"] == "6001001000,6001002000"


@pytest.mark.asyncio
async def test_pre_llm_hard_filter_blocks_intern_hourly_and_out_of_region_before_llm():
    """Intern, hourly, and pure out-of-region non-remote jobs must be rejected BEFORE calling LLM judge."""
    from src.server.schemas.settings import CrawlerJobConfig

    service = JobBoardService()
    jobs = [
        JobData(title="AI 實習生", company="Acme", url="https://www.104.com.tw/job/i1", location="台北市信義區", description="AI"),
        JobData(title="AI 助理", company="Acme2", url="https://www.104.com.tw/job/h1", location="台北市大安區", salary="時薪 200元", description="AI"),
        JobData(title="AI 工程師", company="TaichungCo", url="https://www.104.com.tw/job/t1", location="台中市西屯區", description="AI"),
    ]
    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.in_.return_value.execute.return_value.data = []
    mock_sb.table.return_value.insert.return_value.execute.return_value.data = []
    service.supabase = mock_sb
    service.supabase_client = mock_sb

    with (
        patch.object(service, "_fetch_existing_urls", return_value=set()),
        patch.object(service, "_get_crawler_config", return_value=CrawlerJobConfig()),
        patch.object(service.evaluator, "get_hyde_baseline_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch.object(service.evaluator, "cosine_similarity", return_value=0.95),
        patch.object(service.evaluator, "evaluate_lead_structured", AsyncMock()) as mock_judge,
    ):
        count = await service.identify_leads_and_save(jobs)

    assert count == 0
    mock_judge.assert_not_awaited()
    inserted_batches = [c.args[0] for c in mock_sb.table.return_value.insert.call_args_list if isinstance(c.args[0], list)]
    reasons = {row["details"]["reason"] for batch in inserted_batches for row in batch if row.get("details", {}).get("stage") == "layer1_5_hard_filter"}
    assert reasons == {"excluded_title", "excluded_salary", "out_of_region"}


def test_pre_llm_hard_filter_preserves_neihu_xizhi_and_remote_for_llm():
    """Neihu/Xizhi (eligible for Alice) and remote jobs must still pass pre-LLM hard filters."""
    from src.server.schemas.settings import CrawlerJobConfig
    from src.server.services.crawling.lead_evaluator import check_pre_llm_hard_filters

    cfg = CrawlerJobConfig()
    neihu_job = JobData(title="AI 工程師", company="NeihuCo", url="https://www.104.com.tw/job/n1", location="台北市內湖區", description="AI")
    remote_job = JobData(title="AI 工程師 (遠端)", company="RemoteCo", url="https://www.104.com.tw/job/r1", location="台中市", description="全遠端 WFH")
    assert check_pre_llm_hard_filters(neihu_job, config=cfg) == (True, "")
    assert check_pre_llm_hard_filters(remote_job, config=cfg) == (True, "")

    edu_job = JobData(title="AI 課程開發工程師", company="TestEd", url="https://www.104.com.tw/job/e1", location="台北市信義區", industry="教育服務業", description="AI")
    dispatch_job = JobData(title="駐點 AI 派遣工程師", company="AgencyCo", url="https://www.104.com.tw/job/d1", location="台北市信義區", description="AI")
    assert check_pre_llm_hard_filters(edu_job, config=cfg) == (False, "excluded_industry")
    assert check_pre_llm_hard_filters(dispatch_job, config=cfg) == (False, "excluded_industry")

    nangang_cfg = CrawlerJobConfig(ALICE_EXCLUDED_REGIONS="南港")
    excluded_co_job = JobData(title="AI 工程師", company="BadNangangCo", url="https://www.104.com.tw/job/b1", location="台北市南港區", description="AI")
    assert check_pre_llm_hard_filters(excluded_co_job, config=nangang_cfg, excluded_companies={"badnangangco"}) == (False, "excluded_company")
    assert check_pre_llm_hard_filters(neihu_job, config=cfg, excluded_companies={"neihuco"}) == (True, "")


@pytest.mark.asyncio
async def test_identify_leads_and_save_defers_infer_need_to_qualified_only():
    """Archived leads (below threshold or demoted by A:B quota) must not invoke infer_need LLM."""
    from src.server.schemas.settings import CrawlerJobConfig
    from src.server.services.crawling.lead_evaluator import LeadJudgeResult

    service = JobBoardService()
    mock_sb = MagicMock()

    def _insert_side_effect(rows: list[dict[str, Any]]) -> MagicMock:
        chain = MagicMock()
        chain.execute.return_value = MagicMock(data=[dict(row) for row in rows])
        return chain

    mock_sb.table.return_value.insert.side_effect = _insert_side_effect
    service.supabase = mock_sb
    service.supabase_client = mock_sb

    jobs = [
        JobData(title="AI Lead", company="QualCo", url="https://www.104.com.tw/job/q1", location="台北市信義區", description="AI"),
        JobData(title="Python Dev", company="ArchCo", url="https://www.104.com.tw/job/a1", location="台北市信義區", description="Python"),
    ]

    async def _fake_judge(job):
        if job.company == "QualCo":
            return LeadJudgeResult(category="A", confidence=0.85, reason="Strong AI B2B fit")
        return LeadJudgeResult(category="B", confidence=0.30, reason="Low score B fit")

    with (
        patch.object(service, "_fetch_existing_urls", return_value=set()),
        patch.object(service, "_fetch_excluded_companies", return_value=set()),
        patch.object(service, "_get_crawler_config", return_value=CrawlerJobConfig()),
        patch.object(service.evaluator, "get_hyde_baseline_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch.object(service.evaluator, "cosine_similarity", return_value=0.90),
        patch.object(service.evaluator, "evaluate_lead_structured", side_effect=_fake_judge),
        patch.object(service.evaluator, "infer_need", AsyncMock(return_value="Need custom RAG")) as mock_infer,
    ):
        await service.identify_leads_and_save(jobs)

    assert mock_infer.await_count == 1
    assert mock_infer.await_args.args[0].company == "QualCo"

    # Single infer_need failure must not abort batch persistence
    with (
        patch.object(service, "_fetch_existing_urls", return_value=set()),
        patch.object(service, "_fetch_excluded_companies", return_value=set()),
        patch.object(service, "_get_crawler_config", return_value=CrawlerJobConfig()),
        patch.object(service.evaluator, "get_hyde_baseline_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch.object(service.evaluator, "cosine_similarity", return_value=0.90),
        patch.object(service.evaluator, "evaluate_lead_structured", side_effect=_fake_judge),
        patch.object(service.evaluator, "infer_need", AsyncMock(side_effect=RuntimeError("LLM 503"))),
    ):
        await service.identify_leads_and_save(jobs[:1])
    inserted = mock_sb.table.return_value.insert.call_args.args[0]
    assert inserted[0]["identified_need"] == "Strong AI B2B fit"


@pytest.mark.asyncio
async def test_layer15_filters_freelance_and_piece_rate_jobs() -> None:
    """Phase 5.44: Layer 1.5 excludes 接案/外包/外部合作 titles and 論件計酬 salaries via CrawlerJobConfig."""
    from src.server.schemas.settings import CrawlerJobConfig
    from src.server.services.crawling.helpers.lead_triage import check_pre_llm_hard_filters

    cfg = CrawlerJobConfig()
    bad_jobs = [
        JobData(title="外部合作-AI工程師", company="聲活數位", url="http://test/1", location="台北市信義區", salary="論件計酬"),
        JobData(title="接案開發顧問", company="接案公司", url="http://test/2", location="台北市大安區", salary="面議"),
        JobData(title="外包系統維運", company="外包公司", url="http://test/3", location="新北市板橋區", salary="月薪 50000"),
        JobData(title="資料分析師", company="論件公司", url="http://test/4", location="台北市中山區", salary="論件計酬 3000"),
    ]
    for job in bad_jobs:
        ok, reason = check_pre_llm_hard_filters(job, cfg)
        assert ok is False
        assert reason != ""

    good_job = JobData(title="流程自動化工程師", company="正職企業", url="http://test/5", location="台北市內湖區", salary="月薪 70,000元以上")
    ok, reason = check_pre_llm_hard_filters(good_job, cfg)
    assert ok is True
    assert reason == ""


def test_commute_mathematical_model_ssot():
    """Verify continuous hinged-logistic commute model, empirical calibration, and track sensitivity."""
    from src.server.schemas.settings import CrawlerJobConfig
    from src.server.services.crawling.helpers.lead_triage import (
        build_lead_dto,
        calibrate_commute_max_penalty,
        compute_commute_adjusted_score,
    )

    cfg = CrawlerJobConfig()
    # 1. Comfort zone (d_i <= d_0) incurs zero penalty
    assert compute_commute_adjusted_score(raw_score=75, location="台北市松山區", track="both", config=cfg) == 75
    # 2. Remote incurs zero penalty
    assert compute_commute_adjusted_score(raw_score=75, location="遠端工作", track="both", config=cfg) == 75
    # 3. Missing location incurs alpha * W_max = 0.4 * 25 = 10
    assert compute_commute_adjusted_score(raw_score=85, location=None, track="both", config=cfg) == 75
    # 4. Far region (台中, 120 min) decays smoothly toward W_max, even with Taipei-like street names
    far_score = compute_commute_adjusted_score(raw_score=70, location="台中市西屯區中山路100號", track="both", config=cfg)
    assert far_score < 50
    # 5. Alice B2B track respects COMMUTE_ALICE_BETA=0 (no commute penalty)
    assert compute_commute_adjusted_score(raw_score=70, location="台中市西屯區", track="alice", config=cfg) == 70
    # 6. Empirical calibration W_max >= 0
    assert calibrate_commute_max_penalty(mu_core=60.78, sigma_core=10.0, mu_far=68.42, q_min=50.0) > 20.0

    # 7. build_lead_dto applies model before qualification threshold
    far_job = JobData(title="AI工程師", company="台中廠", url="http://test/far", location="台中市西屯區")
    dto = build_lead_dto(job=far_job, identified_need="ERP", confidence=0.70, similarity=0.8, track="both", config=cfg)
    assert dto["enrichment_score"] == far_score
    assert dto["status"] == "archived"


@pytest.mark.asyncio
@pytest.mark.parametrize("returned_rows", [[], [{"company": "QualCo"}]])
async def test_identify_leads_and_save_raises_lead_persist_error_on_empty_or_partial_insert(
    returned_rows: list[dict[str, Any]],
) -> None:
    from src.server.schemas.settings import CrawlerJobConfig
    from src.server.services.crawling.lead_evaluator import LeadJudgeResult
    from src.server.services.job_board_service import LeadPersistError

    service = JobBoardService()
    mock_sb = MagicMock()
    insert_chain = MagicMock()
    insert_chain.execute.return_value = MagicMock(data=returned_rows)
    mock_sb.table.return_value.insert.return_value = insert_chain
    service.supabase = mock_sb
    service.supabase_client = mock_sb

    jobs = [
        JobData(title="AI Lead", company="QualCo", url="https://www.104.com.tw/job/q1", location="台北市信義區", description="AI"),
        JobData(title="Python Dev", company="ArchCo", url="https://www.104.com.tw/job/a1", location="台北市信義區", description="Python"),
    ]

    with (
        patch.object(service, "_fetch_existing_urls", return_value=set()),
        patch.object(service, "_fetch_excluded_companies", return_value=set()),
        patch.object(service, "_get_crawler_config", return_value=CrawlerJobConfig()),
        patch.object(service.evaluator, "get_hyde_baseline_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch.object(service.evaluator, "cosine_similarity", return_value=0.90),
        patch.object(
            service.evaluator,
            "evaluate_lead_structured",
            AsyncMock(return_value=LeadJudgeResult(category="A", confidence=0.85, reason="Strong AI B2B fit")),
        ),
        patch.object(service.evaluator, "infer_need", AsyncMock(return_value="Need custom RAG")),
    ):
        with pytest.raises(LeadPersistError):
            await service.identify_leads_and_save(jobs)







