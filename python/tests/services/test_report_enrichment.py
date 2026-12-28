from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.services.report_enrichment_service import ReportEnrichmentService


@patch("src.server.utils.get_supabase_client")
def test_prune_expired_podcast_audio_success(mock_get_supabase):
    mock_supabase = MagicMock()
    mock_get_supabase.return_value = mock_supabase

    now = datetime.now(UTC)
    old_time_1 = (now - timedelta(days=30)).isoformat()
    old_time_2 = (now - timedelta(days=20)).isoformat()
    recent_time = (now - timedelta(days=2)).isoformat()

    mock_files = [
        {"name": "podcast_old_1.wav", "created_at": old_time_1},
        {"name": "podcast_old_2.wav", "created_at": old_time_2},
        {"name": "podcast_recent.wav", "created_at": recent_time},
        {"name": "user_contract.pdf", "created_at": old_time_1},
        {"name": "podcast_no_date.wav", "created_at": None},
        {"name": "not_a_dict"},
    ]

    mock_bucket = MagicMock()
    mock_bucket.list.return_value = mock_files
    mock_bucket.remove.return_value = [{"name": "podcast_old_1.wav"}, {"name": "podcast_old_2.wav"}]
    mock_supabase.storage.from_.return_value = mock_bucket

    pruned = ReportEnrichmentService.prune_expired_podcast_audio(ttl_days=14)

    assert pruned == 2
    mock_bucket.list.assert_called_once()
    mock_bucket.remove.assert_called_once_with(["podcast_old_1.wav", "podcast_old_2.wav"])
    mock_supabase.table.assert_called_with("archon_logs")


@patch("src.server.utils.get_supabase_client")
def test_prune_expired_podcast_audio_empty(mock_get_supabase):
    mock_supabase = MagicMock()
    mock_get_supabase.return_value = mock_supabase

    mock_bucket = MagicMock()
    mock_bucket.list.return_value = []
    mock_supabase.storage.from_.return_value = mock_bucket

    pruned = ReportEnrichmentService.prune_expired_podcast_audio(ttl_days=14)

    assert pruned == 0
    mock_bucket.remove.assert_not_called()


@patch("src.server.utils.get_supabase_client")
def test_prune_expired_podcast_audio_storage_error_handled(mock_get_supabase):
    mock_supabase = MagicMock()
    mock_get_supabase.return_value = mock_supabase

    mock_bucket = MagicMock()
    mock_bucket.list.side_effect = Exception("Storage service unavailable")
    mock_supabase.storage.from_.return_value = mock_bucket

    pruned = ReportEnrichmentService.prune_expired_podcast_audio(ttl_days=14)

    assert pruned == 0


@pytest.mark.asyncio
@patch("src.server.services.report_enrichment_service.asyncio.sleep", new_callable=AsyncMock)
@patch("src.server.services.report_enrichment_service.ReportEnrichmentService._generate_script_with_llm", new_callable=AsyncMock)
@patch("src.server.services.text_to_speech_service.text_to_speech_service.generate_audio", new_callable=AsyncMock)
@patch("src.server.services.system.telegram_service.telegram_service.send_voice", new_callable=AsyncMock)
@patch("src.server.utils.get_supabase_client")
async def test_dispatch_dual_voice_briefings_zh_and_en(
    mock_get_supabase,
    mock_send_voice,
    mock_generate_audio,
    mock_gen_script,
    mock_sleep,
):
    """Verify dispatch_dual_voice_briefings produces 2 distinct Telegram voice bubbles (ZH Puck, EN Fenrir)."""
    from src.server.services.report_enrichment_service import report_enrichment_service

    mock_gen_script.side_effect = [
        "各位早安，今日業務線新增潤御開發等合格潛客，請優先跟進。",
        "Good morning. This is your Archon Executive Intelligence Briefing. Stay sharp.",
    ]
    mock_generate_audio.side_effect = [(True, b"WAV_ZH_BYTES"), (True, b"WAV_EN_BYTES")]
    mock_send_voice.return_value = True

    mock_sb = MagicMock()
    mock_sb.storage.from_.return_value.create_signed_url.return_value = {
        "signedURL": "https://supabase.test/podcast.wav"
    }
    mock_get_supabase.return_value = mock_sb

    urls = await report_enrichment_service.dispatch_dual_voice_briefings("Full Executive Summary Markdown")

    assert len(urls) == 2
    assert mock_generate_audio.await_count == 2
    assert mock_generate_audio.call_args_list[0].kwargs["voice_name"] == "Puck"
    assert mock_generate_audio.call_args_list[1].kwargs["voice_name"] == "Fenrir"
    assert mock_send_voice.await_count == 2
    assert "執行長重點語音速報" in mock_send_voice.call_args_list[0].kwargs["caption"]
    assert "CNN Business Flash" in mock_send_voice.call_args_list[1].kwargs["caption"]
    mock_sleep.assert_awaited_once_with(5.0)


@pytest.mark.asyncio
@patch("src.server.services.report_enrichment_service.ReportEnrichmentService._generate_script_with_llm", new_callable=AsyncMock)
@patch("src.server.services.text_to_speech_service.text_to_speech_service.generate_audio", new_callable=AsyncMock)
@patch("src.server.services.system.telegram_service.telegram_service.send_voice", new_callable=AsyncMock)
@patch("src.server.utils.get_supabase_client")
async def test_trigger_emergency_voice_alert_respects_daily_cap(
    mock_get_supabase,
    mock_send_voice,
    mock_generate_audio,
    mock_gen_script,
):
    """Verify emergency voice alert sends voice bubble when under cap and blocks when >= 3 today."""
    from src.server.services.report_enrichment_service import report_enrichment_service

    mock_sb = MagicMock()
    mock_sb.table.return_value.select.return_value.eq.return_value.gte.return_value.execute.return_value = MagicMock(
        data=[{"id": 1}]
    )
    mock_get_supabase.return_value = mock_sb
    mock_gen_script.return_value = "Archon 系統緊急告警，請立即查閱。"
    mock_generate_audio.return_value = (True, b"WAV_EMERGENCY_BYTES")
    mock_send_voice.return_value = True

    res = await report_enrichment_service.trigger_emergency_voice_alert("Circuit Breaker Tripped")
    assert res is True
    mock_send_voice.assert_awaited_once()

    mock_send_voice.reset_mock()
    mock_sb.table.return_value.select.return_value.eq.return_value.gte.return_value.execute.return_value = MagicMock(
        data=[{"id": 1}, {"id": 2}, {"id": 3}]
    )
    res_capped = await report_enrichment_service.trigger_emergency_voice_alert("Another failure")
    assert res_capped is False
    mock_send_voice.assert_not_awaited()


@pytest.mark.asyncio
@patch("src.server.services.token_usage_service.TokenUsageService.log_usage", new_callable=AsyncMock)
@patch("src.server.services.credential_service.credential_service.get_credential", new_callable=AsyncMock)
@patch("google.genai.Client")
async def test_generate_script_with_llm_model_fallback_and_token_logging(
    mock_genai_client, mock_get_cred, mock_log_usage
):
    """Verify _generate_script_with_llm model fallback, markdown stripping, token logging, and EN outage fallback."""
    mock_get_cred.side_effect = ["key-primary", "key-primary"]

    mock_ok_resp = MagicMock()
    mock_ok_resp.text = "**Good morning!** [CNN] `#Flash` _Update_"
    mock_ok_resp.usage_metadata = MagicMock(prompt_token_count=120, candidates_token_count=45)

    mock_instance = mock_genai_client.return_value
    mock_instance.aio.models.generate_content = AsyncMock(
        side_effect=[Exception("429 Quota exceeded"), mock_ok_resp]
    )

    script = await ReportEnrichmentService._generate_script_with_llm(
        "DAILY_VOICE_BRIEF_EN", "Prompt instruction", "Raw summary markdown"
    )
    assert script == "Good morning! CNN Flash Update"
    assert mock_instance.aio.models.generate_content.await_count == 2
    assert mock_instance.aio.models.generate_content.call_args_list[0].kwargs["model"] == "gemini-3.6-flash"
    assert mock_instance.aio.models.generate_content.call_args_list[1].kwargs["model"] == "gemini-3.5-flash-lite"
    mock_log_usage.assert_awaited_once()
    assert mock_log_usage.call_args.kwargs["model"] == "gemini-3.5-flash-lite"
    assert mock_log_usage.call_args.kwargs["input_tokens"] == 120
    assert mock_log_usage.call_args.kwargs["output_tokens"] == 45

    mock_get_cred.side_effect = ["key-primary", "key-primary"]
    mock_instance.aio.models.generate_content = AsyncMock(side_effect=Exception("All models down"))
    en_fallback = await ReportEnrichmentService._generate_script_with_llm(
        "DAILY_VOICE_BRIEF_EN", "Prompt instruction", "中文原始內容不應出現在英文主播保底"
    )
    assert "Good morning. This is your Archon Executive Intelligence Briefing." in en_fallback
    assert "中文" not in en_fallback
