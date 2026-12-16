from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.settings import NotificationConfig
from src.server.services.marketing.sales_pitch import SalesPitchGenerator
from src.server.services.system.telegram_bot_gateway import TelegramBotGateway
from src.server.services.system.telegram_lead_handlers import (
    TelegramLeadAction,
    build_lead_card_payload,
    is_lead_callback,
)


def _tg_config() -> NotificationConfig:
    return NotificationConfig.model_validate({
        "TELEGRAM_TOKEN": "12345:test",
        "TELEGRAM_TO": "10001",
        "TELEGRAM_ALLOWED_CHAT_IDS": "10001",
    })


@pytest.mark.asyncio
async def test_sales_pitch_falls_back_from_403_gemini_key_to_google_key() -> None:
    sb = MagicMock()
    cred_calls: dict[str, str] = {
        "GEMINI_API_KEY": "bad-gemini-key",
        "GOOGLE_API_KEY": "good-google-key",
    }

    async def _fake_get_cred(key: str) -> str | None:
        return cred_calls.get(key)

    used_keys: list[str] = []

    class _FakeModels:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        async def generate_content(self, **kwargs: object) -> SimpleNamespace:
            used_keys.append(self.api_key)
            if self.api_key == "bad-gemini-key":
                raise RuntimeError("403 PERMISSION_DENIED")
            return SimpleNamespace(
                text="現況 (As-Is)：缺乏自動化治理。\n目標 (To-Be)：建立低維護債架構。\n結論：約 20 分鐘對齊。",
                usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=20),
            )

    def _fake_genai_client(api_key: str) -> SimpleNamespace:
        return SimpleNamespace(aio=SimpleNamespace(models=_FakeModels(api_key)))

    with (
        patch("src.server.services.credential_service.credential_service.get_credential", side_effect=_fake_get_cred),
        patch(
            "src.server.services.credential_service.credential_service.get_credentials_by_category",
            new=AsyncMock(return_value={}),
        ),
        patch("src.server.services.marketing.sales_pitch.genai.Client", side_effect=_fake_genai_client),
        patch("asyncio.sleep", new=AsyncMock()),
    ):
        res = await SalesPitchGenerator(sb).generate_pitch(
            company="永恆跨境數位有限公司",
            job_title="AI 主管",
            track="david",
            context={"location": "台北市松山區", "salary": "月薪60,000~90,000元"},
        )

    assert used_keys[0] == "bad-gemini-key"
    assert used_keys[-1] == "good-google-key"
    assert "As-Is" in res["content"]
    assert res["track"] == "david"
    assert "linkedin.com" in res["linkedin_xray_url"]


def test_build_lead_card_payload_tracks_and_64byte_limit() -> None:
    lead_id = "12345678-1234-1234-1234-123456789012"
    base = {
        "id": lead_id,
        "company_name": "永恆跨境數位有限公司",
        "job_title": "AI 主管",
        "location": "台北市松山區",
        "salary": "月薪60,000~90,000元",
        "contact_name": "謝志彥",
        "source_job_url": "https://www.104.com.tw/job/96sd8",
    }

    both_payload = build_lead_card_payload({**base, "track": "both"}, "10001")
    assert "http" not in both_payload["text"]
    all_buttons = [btn for row in both_payload["reply_markup"]["inline_keyboard"] for btn in row]
    both_buttons = [btn["callback_data"] for btn in all_buttons if "callback_data" in btn]
    url_buttons = [btn["url"] for btn in all_buttons if "url" in btn]
    assert f"ld_d:{lead_id}" in both_buttons
    assert f"ld_a:{lead_id}" in both_buttons
    assert f"ld_s:{lead_id}" in both_buttons
    assert f"ld_x:{lead_id}" in both_buttons
    assert "https://www.104.com.tw/job/96sd8" in url_buttons
    assert any("tw.linkedin.com" in u for u in url_buttons)
    assert all(len(cb.encode("utf-8")) <= 64 for cb in both_buttons)
    assert all(is_lead_callback(cb) for cb in both_buttons)

    alice_payload = build_lead_card_payload(
        {
            **base,
            "track": "alice",
            "company_website": "https://example.com",
            "industry": "生技醫療",
            "company_employees": "80人",
        },
        "10001",
    )
    alice_row0 = [btn["callback_data"] for btn in alice_payload["reply_markup"]["inline_keyboard"][0]]
    assert alice_row0 == [f"ld_a:{lead_id}", f"ld_r:{lead_id}"]
    assert alice_payload["parse_mode"] == "HTML"
    assert "生技醫療 · 80人" in alice_payload["text"]
    assert "未提供" not in alice_payload["text"]
    alice_urls = [btn["url"] for btn in alice_payload["reply_markup"]["inline_keyboard"][1]]
    assert "https://example.com" in alice_urls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "expected_track"),
    [(TelegramLeadAction.DAVID_PITCH.value, "david"), (TelegramLeadAction.ALICE_PITCH.value, "alice")],
)
async def test_lead_callback_david_and_alice_generate_and_persist_pitch(action: str, expected_track: str) -> None:
    lead_id = "12345678-1234-1234-1234-123456789012"
    gateway = TelegramBotGateway()
    cfg = _tg_config()
    lead_row = {
        "id": lead_id,
        "company_name": "永恆跨境數位有限公司",
        "job_title": "AI 主管",
        "location": "台北市松山區",
        "salary": "月薪60,000~90,000元",
        "contact_name": "謝志彥",
        "industry": "廣告行銷公關業",
        "identified_need": "n8n 維護債",
    }

    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[lead_row]
    )
    sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[lead_row])

    api_calls: list[tuple[str, dict[str, object]]] = []

    async def _fake_post(method: str, payload: dict[str, object], _cfg: NotificationConfig) -> dict[str, object]:
        api_calls.append((method, payload))
        return {"ok": True}

    with (
        patch("src.server.services.system.telegram_lead_handlers.get_supabase_client", return_value=sb),
        patch(
            "src.server.services.marketing.sales_pitch.SalesPitchGenerator.generate_pitch",
            new=AsyncMock(return_value={"content": "結論版開發信內容", "linkedin_xray_url": "https://google.com/x"}),
        ) as mock_gen,
        patch.object(gateway, "_post_telegram_api", side_effect=_fake_post),
    ):
        res = await gateway.handle_update(
            {
                "update_id": 101,
                "callback_query": {
                    "id": "cb-1",
                    "data": f"{action}:{lead_id}",
                    "message": {"chat": {"id": 10001}},
                },
            },
            config=cfg,
        )

    assert res["status"] == "processed"
    assert res["track"] == expected_track
    assert mock_gen.await_args is not None
    assert mock_gen.await_args.kwargs["track"] == expected_track
    sb.table.return_value.update.assert_called_once_with({"pitch_content": "結論版開發信內容"})
    methods = [m for m, _ in api_calls]
    assert methods == ["answerCallbackQuery", "sendMessage"]
    sent_payload = api_calls[1][1]
    assert "結論版開發信內容" in str(sent_payload["text"])


@pytest.mark.asyncio
async def test_lead_callback_mark_contacted_sets_ssot_followup_date() -> None:
    lead_id = "12345678-1234-1234-1234-123456789012"
    gateway = TelegramBotGateway()
    cfg = _tg_config()

    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[{"id": lead_id, "company_name": "鑫享科技", "job_title": "AI Engineer"}]
    )
    sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[{"id": lead_id}])

    with (
        patch("src.server.services.system.telegram_lead_handlers.get_supabase_client", return_value=sb),
        patch(
            "src.server.services.settings_service.SettingsService.get_all_settings",
            return_value={"LEAD_FOLLOWUP_DAYS": "5"},
        ),
        patch.object(gateway, "_post_telegram_api", new=AsyncMock(return_value={"ok": True})),
    ):
        res = await gateway.handle_update(
            {
                "update_id": 102,
                "callback_query": {
                    "id": "cb-2",
                    "data": f"ld_s:{lead_id}",
                    "message": {"chat": {"id": 10001}},
                },
            },
            config=cfg,
        )

    assert res["status"] == "processed"
    assert res["followup_days"] == 5
    updated = sb.table.return_value.update.call_args[0][0]
    assert updated["status"] == "contacted"
    assert "last_contacted_at" in updated
    assert "next_followup_date" in updated


@pytest.mark.asyncio
async def test_lead_callback_skip_archives_and_missing_returns_not_found() -> None:
    lead_id = "12345678-1234-1234-1234-123456789012"
    gateway = TelegramBotGateway()
    cfg = _tg_config()

    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.side_effect = [
        MagicMock(data=[{"id": lead_id, "company_name": "Skip Co", "job_title": "PM"}]),
        MagicMock(data=[]),
    ]
    sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[{"id": lead_id}])

    with (
        patch("src.server.services.system.telegram_lead_handlers.get_supabase_client", return_value=sb),
        patch.object(gateway, "_post_telegram_api", new=AsyncMock(return_value={"ok": True})),
    ):
        res_skip = await gateway.handle_update(
            {
                "update_id": 103,
                "callback_query": {
                    "id": "cb-3",
                    "data": f"ld_x:{lead_id}",
                    "message": {"chat": {"id": 10001}},
                },
            },
            config=cfg,
        )
        res_missing = await gateway.handle_update(
            {
                "update_id": 104,
                "callback_query": {
                    "id": "cb-4",
                    "data": f"ld_x:{lead_id}",
                    "message": {"chat": {"id": 10001}},
                },
            },
            config=cfg,
        )

    assert res_skip["status"] == "processed"
    sb.table.return_value.update.assert_called_once_with(
        {"status": "archived", "auto_archived_reason": "telegram_skipped"}
    )
    assert res_missing["status"] == "not_found"


def test_prompt_service_refreshes_stale_cache_after_ttl() -> None:
    from datetime import UTC, datetime, timedelta

    from src.server.services.prompt_service import _PROMPT_CACHE_TTL_SECONDS, PromptService

    PromptService._reset_for_testing()
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"prompt": "NEW DB PROMPT"}]
    )
    svc = PromptService(sb)
    svc._prompts["SALES_PITCH"] = "OLD CACHED PROMPT"
    svc._prompt_cached_at["SALES_PITCH"] = datetime.now(UTC) - timedelta(seconds=_PROMPT_CACHE_TTL_SECONDS + 5)

    assert svc.get_prompt("SALES_PITCH") == "NEW DB PROMPT"
    PromptService._reset_for_testing()


@pytest.mark.asyncio
async def test_sales_pitch_injects_rag_case_evidence() -> None:
    captured_contents: list[str] = []

    async def _fake_generate(*, contents: str, **_: object) -> MagicMock:
        captured_contents.append(contents)
        return MagicMock(text="顧問提案內容", usage_metadata=None)

    with (
        patch("src.server.services.marketing.sales_pitch.get_gemini_api_keys", new=AsyncMock(return_value=["k1"])),
        patch("src.server.services.credential_service.credential_service.get_credentials_by_category", new=AsyncMock(return_value={})),
        patch("src.server.services.marketing.sales_pitch.prompt_service.get_prompt", return_value="sys"),
        patch(
            "src.server.services.search.rag_service.RAGService.perform_rag_query",
            new=AsyncMock(return_value=(True, {"results": [{"title": "製造業 AI 案例", "content": "導入自動化稽核省下 40% 人力"}]})),
        ),
        patch("src.server.services.marketing.blog_research_audit.evaluate_eeat_judge", new=AsyncMock(return_value=None)),
        patch("src.server.services.marketing.sales_pitch.generate_content_with_fallback", side_effect=_fake_generate),
    ):
        res = await SalesPitchGenerator(MagicMock()).generate_pitch(
            company="台萬工業",
            job_title="AI 整合專員",
            track="alice",
            context={"industry": "製造業", "identified_need": "ERP 串接"},
        )

    assert res["content"] == "顧問提案內容"
    assert len(captured_contents) == 1
    assert "製造業 AI 案例" in captured_contents[0]


@pytest.mark.asyncio
async def test_lead_callback_deep_research_dispatches_manual_task() -> None:
    lead_id = "12345678-1234-1234-1234-123456789012"
    gateway = TelegramBotGateway()
    cfg = _tg_config()
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[{"id": lead_id, "company_name": "台萬工業", "job_title": "AI 整合專員", "track": "david", "location": "台北市"}]
    )

    with (
        patch("src.server.services.system.telegram_lead_handlers.get_supabase_client", return_value=sb),
        patch("src.server.services.system.telegram_command_handlers.create_inbound_task", new=AsyncMock(return_value="task-9999")) as mock_create,
        patch("src.server.services.system.telegram_command_handlers.dispatch_inbound_task") as mock_dispatch,
        patch.object(gateway, "_post_telegram_api", new=AsyncMock(return_value={"ok": True})),
    ):
        res = await gateway.handle_update(
            {
                "update_id": 109,
                "callback_query": {
                    "id": "cb-deep",
                    "data": f"ld_r:{lead_id}",
                    "message": {"chat": {"id": 10001}},
                },
            },
            config=cfg,
        )

    assert res["status"] == "processed"
    assert res["task_id"] == "task-9999"
    mock_create.assert_awaited_once()
    mock_dispatch.assert_called_once()


@pytest.mark.asyncio
async def test_sales_pitch_rewrites_once_on_ungrounded_percentage() -> None:
    from types import SimpleNamespace

    from src.server.services.marketing.sales_pitch import SalesPitchGenerator

    sb = MagicMock()
    first_resp = SimpleNamespace(
        text="- 現況假設：交易系統累積技術債\n- 系統邊界：降低 30% 除錯成本\n- 探索提問：影響哪些對帳流程？",
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=20),
    )
    second_resp = SimpleNamespace(
        text="- 現況假設：交易系統累積技術債\n- 系統邊界：於盤後對帳外圍建立稽核層\n- 探索提問：目前哪一段對帳最耗時？",
        usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=22),
    )
    with (
        patch("src.server.services.marketing.sales_pitch.get_gemini_api_keys", new=AsyncMock(return_value=["k1"])),
        patch("src.server.services.credential_service.credential_service.get_credentials_by_category", new=AsyncMock(return_value={})),
        patch("src.server.services.marketing.sales_pitch.prompt_service.get_prompt", return_value="sys"),
        patch("src.server.services.marketing.sales_pitch._fetch_rag_case_evidence", new=AsyncMock(return_value="")),
        patch("src.server.services.marketing.sales_pitch._fetch_company_website_snippet", new=AsyncMock(return_value="專注證券交易系統")),
        patch("src.server.services.marketing.blog_research_audit.evaluate_eeat_judge", new=AsyncMock(return_value=None)),
        patch("src.server.services.marketing.sales_pitch.generate_content_with_fallback", new=AsyncMock(side_effect=[first_resp, second_resp])) as mock_gen,
        patch("src.server.services.marketing.sales_pitch.TokenUsageService.log_usage", new=AsyncMock()),
    ):
        res = await SalesPitchGenerator(sb).generate_pitch("口袋證券", "Python 工程師", context={"company_website": "https://example.com"})

    assert mock_gen.await_count == 2
    assert "30%" not in res["content"]
    assert "未經來源佐證之百分比" in mock_gen.await_args_list[1].kwargs["contents"]


@pytest.mark.asyncio
async def test_b2b_quality_issues_and_ssrf_guard() -> None:
    from src.server.services.guardrail_service import GuardrailService
    from src.server.services.marketing.sales_pitch import _fetch_company_website_snippet

    assert GuardrailService.find_b2b_quality_issues("達成 50 % 轉換率", context_text="來源實證 50%") == []
    length_issues = GuardrailService.find_b2b_quality_issues("字" * 281, max_chars=280)
    assert any("字數超過 280 字上限" in issue for issue in length_issues)
    assert await _fetch_company_website_snippet("http://127.0.0.1:8080/internal") == ""
    assert await _fetch_company_website_snippet("http://169.254.169.254/latest/meta-data/") == ""


def test_david_qualitative_safeguards_and_title_inflation_warning() -> None:
    from src.server.services.crawling.clients.job104_client import JobData
    from src.server.services.crawling.lead_evaluator import classify_dual_track, detect_title_inflation_warning

    tiktok_job = JobData(
        title="AI 應用暨流程自動化主管",
        company="永恆跨境數位有限公司",
        location="台北市松山區",
        description="TikTok 台灣區正式官方廣告代理商",
    )
    assert classify_dual_track(tiktok_job, category="C") == "rejected"
    assert classify_dual_track(tiktok_job, category="A") == "alice"

    normal_job = JobData(title="資深AI架構師", company="維田科技股份有限公司", location="新北市中和區")
    assert classify_dual_track(normal_job, category="C", excluded_companies={"維田科技股份有限公司"}) == "rejected"

    assert detect_title_inflation_warning("AI 營運自動化架構師", "15人", "月薪45,000元") is not None
    assert detect_title_inflation_warning("資深 AI 架構師", "200人", "待遇面議") is None

    card = build_lead_card_payload(
        {
            "id": "lead-warn-1",
            "company_name": "京采國際",
            "job_title": "AI 營運自動化架構師",
            "location": "新北市三重區",
            "company_employees": "15人",
            "salary": "月薪45,000元",
        },
        chat_id="10001",
    )
    assert "落差警示" in card["text"]


@pytest.mark.asyncio
async def test_official_website_resolution_and_snippet_cleaning() -> None:
    from types import SimpleNamespace

    from src.server.services.marketing.sales_pitch import (
        _fetch_company_website_snippet,
        _unwrap_ddg_url,
        is_official_company_website,
        resolve_official_website,
    )

    assert not is_official_company_website("https://www.104.com.tw/company/aix42ps")
    assert await _fetch_company_website_snippet("https://www.104.com.tw/company/aix42ps") == ""
    assert is_official_company_website("https://www.nytex.com.tw/tw/index.phtml")
    assert _unwrap_ddg_url("//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.nytex.com.tw%2F") == "https://www.nytex.com.tw/"

    ddg_html = (
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.104.com.tw%2Fcompany%2Faix42ps">104</a>'
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.nytex.com.tw%2Ftw%2Findex.phtml">Nytex</a>'
    )
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.get = AsyncMock(return_value=SimpleNamespace(status_code=200, text=ddg_html))
    with patch("src.server.services.marketing.sales_pitch.httpx.AsyncClient", return_value=mock_client):
        resolved = await resolve_official_website("耐特科技材料股份有限公司", "https://www.104.com.tw/company/aix42ps")
    assert resolved == "https://www.nytex.com.tw/tw/index.phtml"

    site_client = MagicMock()
    site_client.__aenter__ = AsyncMock(return_value=site_client)
    site_client.__aexit__ = AsyncMock(return_value=False)
    site_client.get = AsyncMock(
        return_value=SimpleNamespace(status_code=200, text="<!-- hidden --><div>耐特&nbsp;特種塑膠</div>")
    )
    with patch("src.server.services.marketing.sales_pitch.httpx.AsyncClient", return_value=site_client):
        snip = await _fetch_company_website_snippet("https://www.nytex.com.tw/tw/index.phtml")
    assert snip == "耐特 特種塑膠"


@pytest.mark.asyncio
async def test_edit_in_place_stamp_and_reaction_ack() -> None:
    from typing import Any

    from src.server.services.system.telegram_formatting import react_to_message, reply_callback_and_message

    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_post(method: str, payload: dict[str, Any], _cfg: Any) -> dict[str, Any]:
        calls.append((method, payload))
        return {"ok": True}

    await reply_callback_and_message(
        _fake_post, _tg_config(), 10001, "cb-edit", "已封存", "🗑️ 已封存",
        message_id=777, clear_markup=True, edit_in_place=True,
    )
    assert [m for m, _ in calls] == ["answerCallbackQuery", "editMessageReplyMarkup", "editMessageText"]

    calls.clear()
    await react_to_message(_fake_post, _tg_config(), 10001, 888, "👀")
    assert calls[0][0] == "setMessageReaction"
    assert calls[0][1]["reaction"] == [{"type": "emoji", "emoji": "👀"}]




