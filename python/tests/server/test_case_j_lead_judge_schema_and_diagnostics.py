"""Case J isolated tests: ALICE_LEAD_JUDGE structured JSON schema/MIME and redacted per-item diagnostics."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from src.server.schemas.settings import CrawlerJobConfig
from src.server.services.crawling.clients.job104_client import JobData
from src.server.services.crawling.helpers.lead_judge_parser import (
    LeadJudgeOutputSchema,
    build_alice_lead_judge_config,
)
from src.server.services.crawling.lead_evaluator import LeadEvaluator, parse_judge_response
from src.server.services.job_board_service import JobBoardService, LeadTriageError
from src.server.services.llm.decisions_client import DecisionsUnavailableError
from src.server.utils.rate_limiter import RateLimitConfig, RateLimiter
from tests.server.p2_reconciliation_helpers import InMemorySupabase


def _fake_job(idx: int = 7) -> JobData:
    return JobData(
        title=f"AI Architect {idx}",
        company="測試大廠股份有限公司",
        url=f"https://www.104.com.tw/job/j{idx}",
        description="負責系統架構設計與跨部門資料治理平台建置",
        description_full="負責企業級多代理系統架構設計、Eval/Guardrail 評測護欄與資料治理。",
        location="台北市信義區",
        salary="月薪120,000元",
        company_employees="500人",
        industry="半導體製造業",
        keyword="AI",
    )


def test_case_j_schema_config_matches_prompt_contract() -> None:
    """Dedicated ALICE_LEAD_JUDGE config specifies JSON MIME and exact 5-field prompt schema."""
    cfg = build_alice_lead_judge_config()
    assert cfg.response_mime_type == "application/json"
    assert cfg.response_schema is LeadJudgeOutputSchema
    schema_fields = set(LeadJudgeOutputSchema.model_fields.keys())
    assert schema_fields == {"category", "confidence", "role_level", "tech_depth", "reason"}


@pytest.mark.asyncio
async def test_case_j_passes_structured_config_only_for_alice_lead_judge_and_no_unconditional_retry() -> None:
    """ALICE_LEAD_JUDGE passes JSON schema+MIME config; non-judge prompts keep config=None; invalid JSON does NOT retry."""
    seen_calls: list[dict[str, Any]] = []
    secret_raw = '{"category":"X","confidence":0.9,"reason":"SECRET_COMPANY_TOKEN_XYZ unescaped "quote" trunc'

    async def _fake_gen(**kwargs: Any) -> Any:
        seen_calls.append(kwargs)
        if kwargs.get("context_label") == "LeadEvaluator(ALICE_LEAD_JUDGE)":
            return SimpleNamespace(
                text=secret_raw,
                candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="MAX_TOKENS"))],
                usage_metadata=SimpleNamespace(prompt_token_count=1200, candidates_token_count=64),
            )
        return SimpleNamespace(
            text="Plain text response",
            candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
            usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=20),
        )

    evaluator = LeadEvaluator(RateLimiter(RateLimitConfig()))
    with (
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k-test"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", side_effect=_fake_gen),
        patch("src.server.services.token_usage_service.TokenUsageService.log_usage", AsyncMock()),
        patch("src.server.services.llm.decisions_client.decisions_client.classify_choice", AsyncMock(side_effect=DecisionsUnavailableError("skip"))),
        patch.object(evaluator, "get_core_text", AsyncMock(return_value="Archon Core")),
    ):
        await evaluator.generate_llm_response("ALICE_HYDE_BASELINE", "default", {"core_text": "x"})
        res = await evaluator.evaluate_lead_structured(_fake_job(7))

    assert len(seen_calls) == 2
    assert seen_calls[0]["config"] is None
    judge_cfg = seen_calls[1]["config"]
    assert judge_cfg is not None
    assert judge_cfg.response_mime_type == "application/json"
    assert judge_cfg.response_schema is LeadJudgeOutputSchema

    # Strictly 1 call for ALICE_LEAD_JUDGE (no unconditional retry on judge_invalid_json!)
    assert res.is_technical_failure is True
    assert res.error_code == "judge_invalid_json"
    assert res.error_detail is not None
    assert "finish_reason=MAX_TOKENS" in res.error_detail
    assert f"raw_len={len(secret_raw)}" in res.error_detail
    assert "pos=" in res.error_detail and "line=1" in res.error_detail and "out_tokens=64" in res.error_detail
    # Raw sensitive model output MUST NOT leak into error_detail or reason!
    assert "SECRET_COMPANY_TOKEN_XYZ" not in res.error_detail
    assert "SECRET_COMPANY_TOKEN_XYZ" not in res.reason


@pytest.mark.asyncio
async def test_case_j_persists_redacted_diagnostics_to_lead_receipt_items() -> None:
    """Real JobBoardService.identify_leads_and_save persists redacted judge diagnostics to lead_receipt_items.error_detail."""
    db = InMemorySupabase()
    svc = JobBoardService(supabase_client=db)  # type: ignore[arg-type]
    secret_raw = '{"category": "B", "confidence": 0.85, "reason": "SENSITIVE_INTERNAL_MEMO_999'

    async def _fake_gen(**kwargs: Any) -> Any:
        return SimpleNamespace(
            text=secret_raw,
            candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="MAX_TOKENS"))],
            usage_metadata=SimpleNamespace(prompt_token_count=900, candidates_token_count=48),
        )

    with (
        patch.object(svc, "_fetch_existing_urls", return_value=set()),
        patch.object(svc, "_fetch_excluded_companies", return_value=set()),
        patch.object(svc, "_get_crawler_config", return_value=CrawlerJobConfig()),
        patch.object(svc.evaluator, "get_hyde_baseline_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch.object(svc.evaluator, "get_core_text", AsyncMock(return_value="Archon Core")),
        patch("src.server.services.embeddings.embedding_service.create_embedding", AsyncMock(return_value=[1.0, 0.0])),
        patch("src.server.services.llm.decisions_client.decisions_client.classify_choice", AsyncMock(side_effect=DecisionsUnavailableError("skip"))),
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k-test"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", side_effect=_fake_gen),
        patch("src.server.services.token_usage_service.get_supabase_client", return_value=db),
        patch("src.server.services.stats.StatsService.add_agent_action_log", AsyncMock()),
    ):
        with pytest.raises(LeadTriageError):
            await svc.identify_leads_and_save([_fake_job(0)], run_id="run-case-j", batch_id="batch-j1")

    item_row = db.receipt_items[("ingest", "run-case-j", "batch-j1", 0)]
    assert item_row["item_status"] == "failed"
    assert item_row["error_code"] == "judge_invalid_json"
    detail = str(item_row.get("error_detail") or "")
    assert "code=judge_invalid_json" in detail
    assert "finish_reason=MAX_TOKENS" in detail
    assert f"raw_len={len(secret_raw)}" in detail
    assert "pos=" in detail
    assert "out_tokens=48" in detail
    assert "SENSITIVE_INTERNAL_MEMO_999" not in detail


@pytest.mark.parametrize(
    "raw,expected_code",
    [
        ("", "judge_empty_response"),
        ("分析如下：\n{\"category\":\"X\"}", "judge_non_object_json"),
        ("```json\n{\"category\":\"X\"", "judge_non_object_json"),
        ("{\"category\":\"X\", \"reason\": \"unterminated", "judge_invalid_json"),
        ("{\"category\":\"Z\", \"confidence\": 0.5}", "judge_unknown_category"),
        ("{\"category\":\"A\", \"confidence\": true}", "judge_invalid_confidence"),
        ("{\"category\":\"A\", \"confidence\": 1.5}", "judge_invalid_confidence"),
    ],
)
def test_case_j_strict_parser_contract_preserved(raw: str, expected_code: str) -> None:
    """All strict parser failure codes remain intact with redacted error_detail."""
    res = parse_judge_response(raw)
    assert res.is_technical_failure is True
    assert res.error_code == expected_code
    assert res.error_detail is not None
    assert f"code={expected_code}" in res.error_detail
