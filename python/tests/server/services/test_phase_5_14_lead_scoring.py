from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.crawling.lead_evaluator import LeadJudgeResult, parse_judge_response
from src.server.services.job_board_service import JobBoardService
from src.server.services.scheduler.jobs import leads_patrol


class TestStructuredJudgeParsing:
    def test_parses_valid_json_and_fenced_json(self):
        res = parse_judge_response('{"category": "A", "confidence": 0.87, "reason": "製造業導入自動化"}')
        assert res.category == "A"
        assert res.confidence == 0.87
        assert res.is_qualified is True

        fenced = parse_judge_response('```json\n{"category": "C", "confidence": 0.95, "reason": "SI 同業"}\n```')
        assert fenced.category == "C"
        assert fenced.is_qualified is False
        assert "SI" in fenced.reason

    def test_fails_safe_to_x_on_invalid_output(self):
        bad = parse_judge_response("YES definitely a lead")
        assert bad.category == "X"
        assert bad.confidence == 0.0
        assert bad.is_qualified is False
        assert "Unparseable" in bad.reason


class TestPhase514QuotaAndG1G3G4:
    @pytest.mark.asyncio
    async def test_g1_bulk_logs_rejected_leads_and_applies_ab_60_40_quota(self):
        mock_supabase = MagicMock()
        mock_supabase.table.return_value.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[])
        def _insert_side_effect(rows):
            chain = MagicMock()
            chain.execute.return_value = MagicMock(data=[dict(row) for row in rows])
            return chain

        mock_supabase.table.return_value.insert.side_effect = _insert_side_effect

        service = JobBoardService(supabase_client=mock_supabase)
        service.evaluator.get_hyde_baseline_embedding = AsyncMock(return_value=[1.0, 0.0])
        service.evaluator.cosine_similarity = MagicMock(return_value=0.85)
        service.evaluator.infer_need = AsyncMock(return_value="自動化需求")

        # 3 A leads + 4 B leads + 1 C rejected lead
        jobs = [
            JobData(title=f"A Job {i}", company=f"A Corp {i}", location="台北市信義區", url=f"https://104/a{i}") for i in range(3)
        ] + [
            JobData(title=f"B Job {i}", company=f"B Corp {i}", location="新北市板橋區", url=f"https://104/b{i}") for i in range(4)
        ] + [
            JobData(title="SI Eng", company="SI Competitor", location="台北市大安區", url="https://104/c1")
        ]

        async def _fake_judge(job: JobData) -> LeadJudgeResult:
            if job.company.startswith("A Corp"):
                return LeadJudgeResult(category="A", confidence=0.90, reason="A 類製造業")
            if job.company.startswith("B Corp"):
                idx = int(job.company.split()[-1])
                return LeadJudgeResult(category="B", confidence=0.80 + idx * 0.02, reason="B 類小型潛客")
            return LeadJudgeResult(category="C", confidence=0.95, reason="排除 SI 系統整合商")

        service.evaluator.evaluate_lead_structured = AsyncMock(side_effect=_fake_judge)

        with patch("src.server.services.embeddings.embedding_service.create_embedding", new_callable=AsyncMock, return_value=[1.0, 0.0]):
            saved_count = await service.identify_leads_and_save(jobs)

        # Inspect table calls: should have archon_logs bulk insert (G1) and leads insert (quota applied)
        table_calls = [c.args[0] for c in mock_supabase.table.call_args_list]
        assert "archon_logs" in table_calls
        assert "leads" in table_calls

        insert_payloads = [c.args[0] for c in mock_supabase.table.return_value.insert.call_args_list]
        # G1 log payload
        g1_payload = next(p for p in insert_payloads if isinstance(p, list) and p and p[0].get("source") == "job_board_service_triage")
        assert len(g1_payload) == 1
        assert g1_payload[0]["details"]["category"] == "C"
        assert "SI" in g1_payload[0]["details"]["reason"]

        # Leads payload: 3 A qualified + floor(3 * 40 / 60) = 2 B qualified; remaining 2 B demoted to archived
        leads_payload = next(p for p in insert_payloads if isinstance(p, list) and p and "company_name" in p[0])
        assert all(row["status"] in ("qualified", "archived") for row in leads_payload)  # Never 'discarded'
        assert all("[A類" not in row["identified_need"] and "[B類" not in row["identified_need"] for row in leads_payload)
        qual_a = [r for r in leads_payload if r["status"] == "qualified" and r["company_name"].startswith("A Corp")]
        qual_b = [r for r in leads_payload if r["status"] == "qualified" and r["company_name"].startswith("B Corp")]
        arch_b = [r for r in leads_payload if r["status"] == "archived" and r["company_name"].startswith("B Corp")]
        assert len(qual_a) == 3
        assert len(qual_b) == 2
        assert len(arch_b) == 2
        assert saved_count == len(leads_payload)

    @pytest.mark.asyncio
    async def test_g3_leads_patrol_logs_start_and_error(self):
        logged_events: list[tuple[str, str, str]] = []

        def _capture(job_name: str, phase: str, message: str, details=None, level: str = "INFO") -> None:
            logged_events.append((job_name, phase, level))

        with (
            patch.object(leads_patrol, "log_patrol_event", side_effect=_capture),
            patch("src.server.services.job_board_service.JobBoardService", side_effect=RuntimeError("104 WAF down")),
        ):
            await leads_patrol.run_auto_fetch_leads()

        assert ("alice_auto_fetch", "start", "INFO") in logged_events
        assert ("alice_auto_fetch", "error", "ERROR") in logged_events

    @pytest.mark.parametrize("status_code", [403, 429, 503])
    def test_job104_search_api_raises_blocked_on_403_429_and_503(self, status_code: int):
        from src.server.services.crawling.clients.job104_client import CrawlerBlockedException, Job104Crawler

        crawler = Job104Crawler()
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.status_code = status_code
        mock_client.get.return_value = mock_response

        with pytest.raises(CrawlerBlockedException, match=str(status_code)):
            crawler._fetch_from_104_sync(mock_client, "AI", limit=5, page=1)

    def test_job104_search_api_percent_encodes_non_ascii_referer(self):
        from src.server.services.crawling.clients.job104_client import Job104Crawler

        crawler = Job104Crawler()
        mock_client = MagicMock()
        mock_response = MagicMock(status_code=200, headers={"content-type": "application/json"}, json=lambda: {"data": []})
        mock_client.get.return_value = mock_response

        crawler._fetch_from_104_sync(mock_client, "AI系統整合", limit=5, page=1)
        sent_headers = mock_client.get.call_args.kwargs["headers"]
        sent_headers["Referer"].encode("latin-1")
        assert "AI%E7%B3%BB%E7%B5%B1%E6%95%B4%E5%90%88" in sent_headers["Referer"]


class TestLeadEvaluatorEdgePaths:
    @pytest.mark.asyncio
    async def test_generate_llm_response_missing_keys_and_token_log_failure(self):
        from src.server.services.crawling.lead_evaluator import LeadEvaluator

        ev = LeadEvaluator(rate_limiter=MagicMock(semaphore=AsyncMock(), acquire=AsyncMock()))
        ev.rate_limiter.semaphore.__aenter__ = AsyncMock(return_value=None)
        ev.rate_limiter.semaphore.__aexit__ = AsyncMock(return_value=False)

        with patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=[])):
            assert await ev.generate_llm_response("P", "def", {}) is None

        fake_resp = MagicMock(
            text="  ok answer  ",
            usage_metadata=MagicMock(prompt_token_count=10, candidates_token_count=5),
        )
        with (
            patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
            patch("src.server.services.prompt_service.prompt_service.get_prompt", return_value="hi {x}"),
            patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=fake_resp)),
            patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock(side_effect=RuntimeError("db"))),
        ):
            assert await ev.generate_llm_response("P", "def", {"x": "1"}) == "ok answer"

    @pytest.mark.asyncio
    async def test_hyde_cache_llm_judge_and_infer_need_fallback(self):
        from src.server.services.crawling.clients.job104_client import JobData
        from src.server.services.crawling.lead_evaluator import LeadEvaluator, LeadJudgeResult

        ev = LeadEvaluator(rate_limiter=MagicMock())
        ev._baseline_embedding_cache = [0.1, 0.2]
        assert await ev.get_hyde_baseline_embedding() == [0.1, 0.2]

        ev._baseline_embedding_cache = None
        ev.get_core_text = AsyncMock(return_value="core")  # type: ignore[method-assign]
        ev.generate_llm_response = AsyncMock(return_value="hyde")  # type: ignore[method-assign]
        with patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(side_effect=RuntimeError("embed down"))):
            assert await ev.get_hyde_baseline_embedding() is None

        ev.get_core_text = AsyncMock(return_value=None)  # type: ignore[method-assign]
        job = JobData(title="AI Lead", company="Co", description="Build AI")
        res = await ev.evaluate_lead_structured(job)
        assert res.category == "X"

        ev.evaluate_lead_structured = AsyncMock(return_value=LeadJudgeResult(category="A", confidence=0.9, reason="ok"))  # type: ignore[method-assign]
        assert await ev.llm_judge(job) is True

        ev.generate_llm_response = AsyncMock(return_value=None)  # type: ignore[method-assign]
        assert await ev.infer_need(job) == "Hiring for AI Lead"


class TestPhase74NonCompensatoryRubric:
    def test_parse_monthly_salary_bounds_and_layer15_option1(self):
        from src.server.services.crawling.clients.job104_client import JobData
        from src.server.services.crawling.helpers.lead_triage import (
            check_pre_llm_hard_filters,
            parse_monthly_salary_bounds,
        )

        assert parse_monthly_salary_bounds("月薪60,000~70,000元") == (60000, 70000, False)
        assert parse_monthly_salary_bounds("月薪70,000元以上") == (70000, 70000, True)
        assert parse_monthly_salary_bounds("年薪1,200,000元以上") == (100000, 100000, True)
        assert parse_monthly_salary_bounds("待遇面議") == (None, None, False)

        # < 50 employees blocked
        ok, reason = check_pre_llm_hard_filters(
            JobData(title="AI 架構師", company="木兮", location="台北市內湖區", salary="待遇面議", company_employees="25人")
        )
        assert (ok, reason) == (False, "company_too_small")

        # Capped < 80k blocked (e.g. 60k-70k)
        ok, reason = check_pre_llm_hard_filters(
            JobData(title="AI 應用工程師", company="輝葉", location="台北市松山區", salary="月薪60,000~70,000元", company_employees="400人")
        )
        assert (ok, reason) == (False, "salary_below_cap")

        # Open-ended < 60k blocked (e.g. 45k+)
        ok, reason = check_pre_llm_hard_filters(
            JobData(title="AI 應用暨系統開發工程師", company="正風", location="台北市中山區", salary="月薪45,000元以上", company_employees="170人")
        )
        assert (ok, reason) == (False, "salary_below_floor")

        # Open-ended >= 60k passes (e.g. 70k+)
        ok, reason = check_pre_llm_hard_filters(
            JobData(title="AI 架構師", company="拓緯", location="新北市中和區", salary="月薪70,000元以上", company_employees="300人")
        )
        assert (ok, reason) == (True, "")

        # Negotiable + >= 50 employees passes
        ok, reason = check_pre_llm_hard_filters(
            JobData(title="AI 平台架構師", company="龍星", location="台北市南港區", salary="待遇面議", company_employees="100人")
        )
        assert (ok, reason) == (True, "")

    def test_parse_judge_response_non_compensatory_veto(self):
        veto_ic = parse_judge_response(
            '{"category": "A", "confidence": 0.9, "role_level": "ic_executor", "tech_depth": "system_architecture", "reason": "陪跑與寫原型"}'
        )
        assert veto_ic.category == "A"
        assert veto_ic.effective_veto_reason == "role_level:ic_executor"
        assert veto_ic.is_qualified is False

        veto_glue = parse_judge_response(
            '{"category": "A", "confidence": 0.85, "role_level": "architect_lead", "tech_depth": "shallow_glue", "reason": "僅 OCR 與 LINE Bot"}'
        )
        assert veto_glue.effective_veto_reason == "tech_depth:shallow_glue"
        assert veto_glue.is_qualified is False

        passed = parse_judge_response(
            '{"category": "A", "confidence": 0.88, "role_level": "architect_lead", "tech_depth": "system_architecture", "reason": "資料治理與護欄架構"}'
        )
        assert passed.effective_veto_reason is None
        assert passed.is_qualified is True

    @pytest.mark.asyncio
    async def test_evaluate_lead_structured_does_not_bypass_veto_via_decisions_api(self):
        from types import SimpleNamespace

        from src.server.services.crawling.clients.job104_client import JobData
        from src.server.services.crawling.lead_evaluator import LeadEvaluator

        ev = LeadEvaluator(rate_limiter=MagicMock())
        ev.get_core_text = AsyncMock(return_value="core")  # type: ignore[method-assign]
        ev.generate_llm_response = AsyncMock(  # type: ignore[method-assign]
            return_value='{"category": "A", "confidence": 0.72, "role_level": "ic_executor", "tech_depth": "shallow_glue", "reason": "n8n 與報表工具"}'
        )

        job = JobData(title="AI 應用工程師", company="Co", description="n8n OCR")
        fake_dec_a = SimpleNamespace(choice="A", confidence=0.91)
        with patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(return_value=fake_dec_a),
        ):
            res_a = await ev.evaluate_lead_structured(job)

        ev.generate_llm_response.assert_awaited_once()
        assert res_a.effective_veto_reason == "role_level:ic_executor"
        assert res_a.is_qualified is False

        # C/X still short-circuits at Decisions API without calling ALICE_LEAD_JUDGE
        ev.generate_llm_response.reset_mock()
        fake_dec_c = SimpleNamespace(choice="C", confidence=0.95)
        with patch(
            "src.server.services.llm.decisions_client.decisions_client.classify_choice",
            AsyncMock(return_value=fake_dec_c),
        ):
            res_c = await ev.evaluate_lead_structured(job)

        ev.generate_llm_response.assert_not_awaited()
        assert res_c.category == "C"


