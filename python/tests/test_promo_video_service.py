"""Tests for 15s B2B promo video generation and Telegram bg_vid closed-loop."""

from __future__ import annotations

import io
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.settings import NotificationConfig
from src.server.services.system.promo_video_service import (
    build_promo_beat_html,
    distill_promo_script,
    generate_promo_video,
)
from src.server.services.system.telegram_blog_handlers import (
    TelegramBlogAction,
    handle_blog_callback_query,
    is_blog_callback,
)


def _make_silent_wav(seconds: float = 2.0, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


def _sample_beats() -> list[dict]:
    return [
        {
            "tag": "BOTTLENECK · 01/05",
            "headline": "產線報表\n還在人工對帳嗎？",
            "highlight": "人工對帳",
            "metric": "0%",
            "metric_label": "自動化覆蓋率",
            "caption": "產線報表還在人工對帳嗎？",
            "widget_left": "daily_v12.xlsx",
            "widget_mid": "人工貼上 × 42 欄",
        },
        {
            "tag": "PROBLEM · 02/05",
            "headline": "設備 × 系統孤立\n異常永遠慢半拍",
            "highlight": "慢半拍",
            "metric": "10+ hrs/週",
            "metric_label": "人工匯整與追帳",
            "caption": "現在設備與系統各自孤立。",
            "widget_left": "產線設備",
            "widget_mid": "斷鏈",
            "widget_right": "ERP 系統",
        },
        {
            "tag": "SOLUTION · 03/05",
            "headline": "不換核心系統\n外圍 API 串接",
            "highlight": "不換核心",
            "metric": "< 3 秒",
            "metric_label": "即時異常預警",
            "caption": "不汰換舊 ERP 也能即時預警。",
            "widget_left": "產線設備",
            "widget_mid": "API 即時串流",
            "widget_right": "決策儀表板",
        },
        {
            "tag": "TRADE-OFF · 04/05",
            "headline": "表單未標準化前\n先別急著上 AI",
            "highlight": "先別急",
            "metric": "邊界條件",
            "metric_label": "避免無效投資",
            "caption": "單據未統一前應先收斂流程。",
            "widget_left": "低頻例外",
            "widget_mid": "先標準化再導入",
            "widget_right": "分階段驗證",
        },
        {
            "tag": "CTA · ARCHON BOB 05/05",
            "headline": "製造業 AI 落地\n完整實戰拆解",
            "highlight": "完整實戰拆解",
            "metric": "20 MIN",
            "metric_label": "預約架構對焦診斷",
            "caption": "點下方看製造業 AI 落地拆解。",
        },
    ]


def test_build_promo_beat_html_escapes_and_highlights() -> None:
    cfg = NotificationConfig()
    beat = _sample_beats()[0]
    beat["caption"] = "<script>alert(1)</script>"
    rendered = build_promo_beat_html(0, beat, cfg)
    assert '<span class="hl">人工對帳</span>' in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "progress-track" in rendered


@pytest.mark.asyncio
async def test_distill_promo_script_enforces_max_chars() -> None:
    cfg = NotificationConfig(PROMO_VIDEO_MAX_TTS_CHARS=20)
    fake_resp = SimpleNamespace(
        text='{"voiceover": "' + ("測試" * 30) + '", "beats": [{}, {}, {}, {}, {}]}',
        usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=34),
    )
    with (
        patch("src.server.services.llm.gemini_client.get_gemini_api_keys", AsyncMock(return_value=["k1"])),
        patch("src.server.services.llm.gemini_client.generate_content_with_fallback", AsyncMock(return_value=fake_resp)),
        patch("src.server.services.system.promo_video_service.TokenUsageService.log_usage", AsyncMock()),
        patch("src.server.services.system.promo_video_service.prompt_service.get_prompt", return_value="sys"),
    ):
        script, in_tok, out_tok = await distill_promo_script("Title", "Body", cfg)
    assert len(script["voiceover"]) == 20
    assert "#Shorts" in script["yt_title"]
    assert (in_tok, out_tok) == (12, 34)


@pytest.mark.asyncio
async def test_generate_promo_video_produces_real_mp4_and_hd_track() -> None:
    cfg = NotificationConfig(
        PROMO_VIDEO_DURATION_SEC=4.0,
        PROMO_VIDEO_BEAT_DURATIONS="1.0,1.0,1.0,1.0,1.0",
        PROMO_VIDEO_TRANSITIONS="fadefast,fadefast,fadefast,fadefast",
    )
    fake_script = {
        "voiceover": "產線報表還在人工對帳嗎？",
        "beats": _sample_beats(),
        "yt_title": "製造業 AI 落地 #Shorts",
        "yt_description": "摘要 #Shorts",
        "yt_tags": ["AI落地", "Shorts"],
    }
    with (
        patch("src.server.services.system.promo_video_service.distill_promo_script", AsyncMock(return_value=(fake_script, 10, 20))),
        patch("src.server.services.system.promo_video_service.TextToSpeechService.generate_audio", AsyncMock(return_value=(True, _make_silent_wav(2.0)))),
    ):
        res = await generate_promo_video("製造業 AI 落地", "內文", config=cfg, include_youtube_hd=True)

    assert res["video_bytes"][4:8] == b"ftyp"
    assert res["hd_video_bytes"] is not None
    assert res["hd_video_bytes"][4:8] == b"ftyp"
    assert res["video_size_bytes"] < 2_500_000
    assert res["llm_input_tokens"] == 10
    assert res["llm_output_tokens"] == 20


@pytest.mark.asyncio
async def test_telegram_blog_approve_attaches_video_button_and_bg_vid_sends_video() -> None:
    assert is_blog_callback("bg_vid:post-1234")
    cfg = NotificationConfig(PROMO_VIDEO_ENABLED=True)
    post_api = AsyncMock(return_value={"ok": True})
    fake_sb = MagicMock()
    mock_send_doc = AsyncMock(return_value=True)
    mock_send_vid = AsyncMock(return_value=True)
    mock_promo = AsyncMock(
        return_value={
            "video_bytes": b"0000ftypmp42",
            "voiceover": "測試口白",
            "tts_duration_sec": 14.0,
            "llm_input_tokens": 11,
            "llm_output_tokens": 22,
            "video_size_bytes": 1024,
        }
    )

    with (
        patch("src.server.services.system.telegram_blog_handlers.get_supabase_client", return_value=fake_sb),
        patch(
            "src.server.services.system.telegram_blog_handlers.BaseRepository.execute_query",
            return_value=(True, {"data": [{"title": "測試文章", "content": "測試內文", "ai_score": 90}]}),
        ),
        patch("src.server.services.marketing.content_handler.ApprovalManager.process_approval", AsyncMock(return_value=True)),
        patch("src.server.services.system.briefing_renderer.render_briefing_assets", AsyncMock(return_value=(b"png", b"%PDF"))),
        patch("src.server.services.system.telegram_service.telegram_service.send_document", mock_send_doc),
        patch("src.server.services.system.telegram_service.telegram_service.send_video", mock_send_vid),
        patch("src.server.services.system.promo_video_service.generate_promo_video", mock_promo),
    ):
        res_ok = await handle_blog_callback_query(
            action_raw=TelegramBlogAction.APPROVE.value,
            post_id="post-1234",
            chat_id="123",
            callback_id="cb-1",
            config=cfg,
            post_api_fn=post_api,
        )
        assert res_ok["status"] == "processed"
        markup = mock_send_doc.call_args.kwargs["reply_markup"]
        assert markup["inline_keyboard"][0][0]["callback_data"] == "bg_vid:post-1234"

        res_vid = await handle_blog_callback_query(
            action_raw=TelegramBlogAction.PROMO_VIDEO.value,
            post_id="post-1234",
            chat_id="123",
            callback_id="cb-2",
            config=cfg,
            post_api_fn=post_api,
        )
        assert res_vid["status"] == "processed"
        mock_send_vid.assert_awaited_once()


@pytest.mark.asyncio
async def test_telegram_service_send_video_uses_video_base64_and_mp4_mime() -> None:
    from src.server.services.system.telegram_service import telegram_service

    with patch.object(telegram_service, "_send_media", AsyncMock(return_value=True)) as mock_send:
        ok = await telegram_service.send_video(b"0000ftypmp42", caption="cap", filename="demo.mp4", parse_mode="")
    assert ok is True
    assert mock_send.call_args.kwargs["endpoint"] == "sendVideo"
    assert mock_send.call_args.kwargs["proxy_b64_key"] == "video_base64"
    assert mock_send.call_args.kwargs["mime_type"] == "video/mp4"


@pytest.mark.asyncio
async def test_bg_vid_reports_error_to_telegram_instead_of_silent_failure() -> None:
    cfg = NotificationConfig()
    post_api = AsyncMock(return_value={"ok": True})
    fake_sb = MagicMock()
    with (
        patch("src.server.services.system.telegram_blog_handlers.get_supabase_client", return_value=fake_sb),
        patch(
            "src.server.services.system.telegram_blog_handlers.BaseRepository.execute_query",
            return_value=(True, {"data": [{"title": "測試文章", "content": "測試內文"}]}),
        ),
        patch("src.server.services.system.promo_video_service.generate_promo_video", AsyncMock(side_effect=RuntimeError("ffmpeg missing"))),
    ):
        res = await handle_blog_callback_query(
            action_raw=TelegramBlogAction.PROMO_VIDEO.value,
            post_id="post-9999",
            chat_id="123",
            callback_id="cb-err",
            config=cfg,
            post_api_fn=post_api,
        )
    assert res["status"] == "failed"
    assert any(call.args[0] == "sendMessage" and "ffmpeg missing" in call.args[1]["text"] for call in post_api.await_args_list)


def test_build_promo_beat_html_uses_dynamic_cta_label_and_config_default() -> None:
    cfg = NotificationConfig(PROMO_VIDEO_DEFAULT_CTA_LABEL="SSOT 預設 CTA →")
    beat_default = _sample_beats()[4]
    assert "SSOT 預設 CTA →" in build_promo_beat_html(4, beat_default, cfg, total_beats=5)
    beat_custom = {**beat_default, "cta_label": "生醫合規實戰拆解 →"}
    assert "生醫合規實戰拆解 →" in build_promo_beat_html(4, beat_custom, cfg, total_beats=5)


@pytest.mark.asyncio
async def test_upload_youtube_short_missing_credentials_fails_fast() -> None:
    from src.server.services.system.youtube_upload_service import upload_youtube_short

    with patch("src.server.services.system.youtube_upload_service.credential_service.get_credential", AsyncMock(return_value="")):
        with pytest.raises(RuntimeError, match="Missing YouTube OAuth credentials"):
            await upload_youtube_short(video_bytes=b"0000ftyp", title="Test", description="Desc")


@pytest.mark.asyncio
async def test_upload_youtube_short_inserts_and_returns_studio_urls() -> None:
    from src.server.services.system.youtube_upload_service import upload_youtube_short

    fake_creds = MagicMock()
    fake_request = MagicMock()
    fake_request.next_chunk.return_value = (None, {"id": "yt_abc123"})
    fake_yt = MagicMock()
    fake_yt.videos.return_value.insert.return_value = fake_request

    with (
        patch("src.server.services.system.youtube_upload_service._load_youtube_credentials", AsyncMock(return_value=fake_creds)),
        patch("src.server.services.system.youtube_upload_service.build", return_value=fake_yt),
    ):
        res = await upload_youtube_short(
            video_bytes=b"0000ftyp",
            title="製造業 AI 落地指南",
            description="重點摘要",
            tags=["AI落地"],
            config=NotificationConfig(YOUTUBE_PRIVACY_STATUS="private"),
        )

    assert res["video_id"] == "yt_abc123"
    assert res["watch_url"] == "https://youtube.com/shorts/yt_abc123"
    assert res["studio_url"] == "https://studio.youtube.com/video/yt_abc123/edit"
    assert res["privacy_status"] == "private"
    insert_body = fake_yt.videos.return_value.insert.call_args.kwargs["body"]
    assert "#Shorts" in insert_body["snippet"]["title"]


@pytest.mark.asyncio
async def test_bg_vid_uploads_youtube_short_when_enabled() -> None:
    cfg = NotificationConfig(PROMO_VIDEO_ENABLED=True, YOUTUBE_UPLOAD_ENABLED=True)
    post_api = AsyncMock(return_value={"ok": True})
    fake_sb = MagicMock()
    mock_promo = AsyncMock(
        return_value={
            "video_bytes": b"0000ftypmp42",
            "hd_video_bytes": b"0000ftyphd",
            "voiceover": "測試口白",
            "yt_title": "測試短片 #Shorts",
            "yt_description": "摘要 #Shorts",
            "yt_tags": ["AI落地"],
            "tts_duration_sec": 39.0,
            "llm_input_tokens": 11,
            "llm_output_tokens": 22,
            "video_size_bytes": 1024,
        }
    )
    mock_yt = AsyncMock(
        return_value={
            "video_id": "vid999",
            "watch_url": "https://youtube.com/shorts/vid999",
            "studio_url": "https://studio.youtube.com/video/vid999/edit",
            "privacy_status": "private",
        }
    )

    with (
        patch("src.server.services.system.telegram_blog_handlers.get_supabase_client", return_value=fake_sb),
        patch(
            "src.server.services.system.telegram_blog_handlers.BaseRepository.execute_query",
            return_value=(True, {"data": [{"title": "測試文章", "content": "測試內文"}]}),
        ),
        patch("src.server.services.system.promo_video_service.generate_promo_video", mock_promo),
        patch("src.server.services.system.telegram_service.telegram_service.send_video", AsyncMock(return_value=True)),
        patch("src.server.services.system.youtube_upload_service.backup_promo_video_to_storage", AsyncMock(return_value="archon_documents/promo_videos/bob_promo_post-yt-.mp4")),
        patch("src.server.services.system.youtube_upload_service.upload_youtube_short", mock_yt),
    ):
        res = await handle_blog_callback_query(
            action_raw=TelegramBlogAction.PROMO_VIDEO.value,
            post_id="post-yt-1",
            chat_id="123",
            callback_id="cb-yt",
            config=cfg,
            post_api_fn=post_api,
        )

    assert res["status"] == "processed"
    assert res["youtube"]["video_id"] == "vid999"
    mock_yt.assert_awaited_once()
    assert any(
        call.args[0] == "sendMessage" and "https://studio.youtube.com/video/vid999/edit" in call.args[1]["text"]
        for call in post_api.await_args_list
    )


@pytest.mark.asyncio
async def test_bg_ok_preserves_promo_button_when_pdf_render_fails() -> None:
    cfg = NotificationConfig(PROMO_VIDEO_ENABLED=True)
    post_api = AsyncMock(return_value={"ok": True})
    fake_sb = MagicMock()
    with (
        patch("src.server.services.system.telegram_blog_handlers.get_supabase_client", return_value=fake_sb),
        patch(
            "src.server.services.system.telegram_blog_handlers.BaseRepository.execute_query",
            return_value=(True, {"data": [{"title": "測試文章", "content": "測試內文", "ai_score": 90}]}),
        ),
        patch("src.server.services.marketing.content_handler.ApprovalManager.process_approval", AsyncMock(return_value=True)),
        patch("src.server.services.system.briefing_renderer.render_briefing_assets", AsyncMock(side_effect=RuntimeError("pdf boom"))),
    ):
        res_ok = await handle_blog_callback_query(
            action_raw=TelegramBlogAction.APPROVE.value,
            post_id="post-pdf-err",
            chat_id="123",
            callback_id="cb-pdf",
            config=cfg,
            post_api_fn=post_api,
        )
    assert res_ok["status"] == "processed"
    fallback_msgs = [
        call.args[1] for call in post_api.await_args_list
        if call.args[0] == "sendMessage" and call.args[1].get("reply_markup")
    ]
    assert len(fallback_msgs) == 1
    assert fallback_msgs[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "bg_vid:post-pdf-err"
