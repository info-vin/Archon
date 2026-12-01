from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from PIL import Image

from src.server.schemas.settings import NotificationConfig
from src.server.services.system.telegram_bot_gateway import TelegramBotGateway
from src.server.services.system.telegram_executive_card import (
    ExecutiveCardPayload,
    ExecutiveDecisionAction,
    build_executive_card_caption,
    build_executive_decision_markup,
    is_executive_decision_callback,
    render_executive_card_png,
)
from src.server.services.system.telegram_service import TelegramService


def _sample_payload() -> ExecutiveCardPayload:
    return {
        "title": "2026-12 業務獲客與營運月報",
        "period": "2026-11-01 ~ 2026-12-01",
        "kpis": [
            {"label": "合格高意向潛客", "value": "31 家", "delta": "+675% MoM", "favorable": True},
            {"label": "單筆獲客 AI 成本", "value": "$0.024", "delta": "-54% MoM (優化)", "favorable": True},
            {"label": "業務跟進回填率", "value": "0%", "delta": "尚未接棒追蹤", "favorable": False},
        ],
        "chart_title": "12 月合格商機暴增 7.7 倍，但業務接棒仍是空白",
        "bars": [
            {"label": "09月", "value": 0, "display_value": "0"},
            {"label": "10月", "value": 0, "display_value": "0"},
            {"label": "11月", "value": 4, "display_value": "4"},
            {"label": "12月", "value": 31, "display_value": "31", "highlight": True},
            {"label": "已聯繫", "value": 0, "display_value": "未追蹤", "missing": True},
        ],
        "decisions": [
            {
                "id": "dec-1201-fu",
                "action": ExecutiveDecisionAction.APPROVE_FOLLOWUP.value,
                "button_label": "✅ 核准①：派發 31 家製造業名單跟進",
                "summary": "本週派發 31 家製造業高意向名單跟進，並追蹤聯繫→會議→成交。",
            },
            {
                "id": "dec-1201-bg",
                "action": ExecutiveDecisionAction.APPROVE_BUDGET.value,
                "button_label": "✅ 核准②：改單筆商機上限 $0.05",
                "summary": "改以單筆合格商機成本 ≤ $0.05 USD 控管算力預算。",
            },
        ],
        "dashboard_url": "https://example.com/#/dashboard",
    }


def test_render_executive_card_png_and_markup() -> None:
    payload = _sample_payload()
    png_bytes = render_executive_card_png(payload)
    assert png_bytes.startswith(b"\x89PNG")
    img = Image.open(BytesIO(png_bytes))
    assert img.size == (1200, 720)

    caption = build_executive_card_caption(payload)
    assert "待拍板決策" in caption
    assert len(caption) <= 1024

    markup = build_executive_decision_markup(payload["decisions"], payload.get("dashboard_url"))
    rows = markup["inline_keyboard"]
    assert len(rows) == 3
    for row in rows[:2]:
        cb = row[0]["callback_data"]
        assert len(cb.encode("utf-8")) <= 64
        assert is_executive_decision_callback(cb) is True
    assert rows[2][0]["url"] == "https://example.com/#/dashboard"
    assert is_executive_decision_callback("invalid") is False


@pytest.mark.asyncio
async def test_telegram_service_send_photo_proxy_and_direct_fallback() -> None:
    svc = TelegramService()
    cfg = NotificationConfig(
        TELEGRAM_TOKEN="tok-1",
        TELEGRAM_TO="chat-1",
        TELEGRAM_PROXY_URL="https://proxy.example.com/api/telegram",
        TELEGRAM_RETRIES=1,
    )
    svc._get_config_async = AsyncMock(return_value=cfg)  # type: ignore[method-assign]

    markup = {"inline_keyboard": [[{"text": "OK", "callback_data": "ed_f:1"}]]}

    # 1. Proxy path succeeds with photo_base64 and reply_markup
    mock_client = MagicMock()
    mock_resp = MagicMock(status_code=200)
    mock_resp.raise_for_status = MagicMock()
    mock_client.post = AsyncMock(return_value=mock_resp)
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=mock_client)
    cm.__aexit__ = AsyncMock(return_value=False)

    with patch("src.server.services.system.telegram_service.httpx.AsyncClient", return_value=cm):
        ok = await svc.send_photo(b"\x89PNGfake", caption="Report", reply_markup=markup)
    assert ok is True
    sent_json = mock_client.post.call_args.kwargs["json"]
    assert "photo_base64" in sent_json
    assert sent_json["reply_markup"] == markup

    # 2. Proxy fails -> falls back to direct /sendPhoto multipart
    direct_resp = MagicMock(status_code=200)
    direct_resp.raise_for_status = MagicMock()
    mock_client.post = AsyncMock(side_effect=[httpx.RequestError("proxy down"), direct_resp])
    with patch("src.server.services.system.telegram_service.httpx.AsyncClient", return_value=cm):
        ok_fb = await svc.send_photo(b"\x89PNGfake", caption="Report", reply_markup=markup)
    assert ok_fb is True
    assert "/sendPhoto" in mock_client.post.call_args.args[0]
    assert "photo" in mock_client.post.call_args.kwargs["files"]


@pytest.mark.asyncio
async def test_gateway_handles_executive_decision_callbacks_and_blocks_unauthorized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gw = TelegramBotGateway()
    cfg = NotificationConfig(TELEGRAM_TOKEN="tok", TELEGRAM_TO="999", TELEGRAM_ALLOWED_CHAT_IDS="999")
    gw._post_telegram_api = AsyncMock(return_value={"ok": True})  # type: ignore[method-assign]

    # Unauthorized chat_id blocked
    unauth = await gw.handle_update(
        {"update_id": 1001, "callback_query": {"id": "cb0", "data": "ed_f:d1", "message": {"chat": {"id": 111}}}},
        config=cfg,
    )
    assert unauth["status"] == "unauthorized"

    mock_sb = MagicMock()
    monkeypatch.setattr("src.server.services.system.telegram_executive_card.get_supabase_client", lambda: mock_sb)
    monkeypatch.setattr("src.server.services.system.telegram_executive_card.get_default_project_id", lambda *_a: "proj-1")

    task_svc = MagicMock()
    task_svc.create_task = AsyncMock(return_value=(True, {"task": {"id": "task-exec-1"}}))
    monkeypatch.setattr("src.server.services.system.telegram_executive_card.task_service", task_svc)

    settings_store: dict[str, str] = {}
    settings_inst = MagicMock()
    settings_inst.get_setting.side_effect = lambda k: settings_store.get(k)
    settings_inst.set_setting.side_effect = lambda k, v: settings_store.__setitem__(k, v)
    monkeypatch.setattr("src.server.services.system.telegram_executive_card.SettingsService", lambda _sb=None: settings_inst)

    # 1. Followup decision -> creates task + writes MANAGEMENT_STEERING_FOCUS + sends callback & confirm message
    res_f = await gw.handle_update(
        {"update_id": 1002, "callback_query": {"id": "cb1", "data": "ed_f:dec-1201-fu", "message": {"chat": {"id": 999}}}},
        config=cfg,
    )
    assert res_f["status"] == "processed"
    assert res_f["task_id"] == "task-exec-1"
    task_svc.create_task.assert_awaited_once()
    assert "dec-1201-fu" in settings_store["MANAGEMENT_STEERING_FOCUS"]
    assert gw._post_telegram_api.await_count == 2

    # 2. Budget decision -> sets BUDGET_UNIT_LEAD_LIMIT_USD + appends MANAGEMENT_STEERING_FOCUS
    res_b = await gw.handle_update(
        {"update_id": 1003, "callback_query": {"id": "cb2", "data": "ed_b:dec-1201-bg", "message": {"chat": {"id": 999}}}},
        config=cfg,
    )
    assert res_b["status"] == "processed"
    assert settings_store["BUDGET_UNIT_LEAD_LIMIT_USD"] == "0.05"
    assert "dec-1201-bg" in settings_store["MANAGEMENT_STEERING_FOCUS"]
