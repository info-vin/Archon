"""Unit tests for Phase 5.36 Reigns tabletop SSOT, dynamic diagnostics, PDF & Inbound lead capture."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.server.schemas.settings import ReignsGameConfig
from src.server.services.reigns_deck_service import ReignsDeckService, compute_dynamic_diagnostic


def _sample_cards() -> list[dict]:
    return [
        {
            "card_key": "card-01-shadow-ai",
            "act": 1,
            "sort_order": 1,
            "is_backlash": False,
            "trigger_flag": None,
            "agent_role": "alice",
            "role_label": "業務總監",
            "title": "業務部偷跑的外掛",
            "prompt_text": "測試題目一",
            "left_choice": {
                "label": "默許",
                "delta": {"cash": 12, "trust": -10, "compute": -8, "buzz": 6},
                "telemetry": {"speed_aggression": 15, "security_discipline": -18, "cost_control": 5, "org_alignment": -5},
                "reaction": "好",
                "plant_flag": "FLAG_SHADOW_AI",
                "blind_spot_summary": "影子 AI 外流盲點",
                "agenda_topic": "盤點外部工具邊界",
            },
            "right_choice": {
                "label": "叫停",
                "delta": {"cash": -10, "trust": 10, "compute": 8, "buzz": -6},
                "telemetry": {"speed_aggression": -10, "security_discipline": 15, "cost_control": -5, "org_alignment": 8},
                "reaction": "行",
                "plant_flag": None,
                "blind_spot_summary": None,
                "agenda_topic": None,
            },
        },
        {
            "card_key": "card-04-dirty-rush",
            "act": 2,
            "sort_order": 4,
            "is_backlash": False,
            "trigger_flag": None,
            "agent_role": "alice",
            "role_label": "業務總監",
            "title": "大廠三天急單",
            "prompt_text": "測試題目二",
            "left_choice": {
                "label": "先簽再說",
                "delta": {"cash": 24, "trust": -18, "compute": -20, "buzz": 10},
                "telemetry": {"speed_aggression": 18, "security_discipline": -20, "cost_control": -10, "org_alignment": -12},
                "reaction": "簽了",
                "plant_flag": "FLAG_DIRTY_DATA_DEBT",
                "blind_spot_summary": "髒資料急單債",
                "agenda_topic": "建立前處理清洗閘門",
            },
            "right_choice": {
                "label": "先清洗",
                "delta": {"cash": -18, "trust": 16, "compute": 15, "buzz": -8},
                "telemetry": {"speed_aggression": -15, "security_discipline": 18, "cost_control": 10, "org_alignment": 10},
                "reaction": "穩",
                "plant_flag": None,
                "blind_spot_summary": None,
                "agenda_topic": None,
            },
        },
    ]


def test_reigns_game_config_ssot_defaults_and_aliases() -> None:
    cfg = ReignsGameConfig.model_validate({"REIGNS_DECK_SIZE": "10", "REIGNS_BG_OVERLAY_TOP_ALPHA": "0.42"})
    assert cfg.reigns_deck_size == 10
    assert cfg.reigns_bg_overlay_top_alpha == 0.42
    assert cfg.reigns_initial_meter_value == 50
    assert cfg.reigns_default_bgm_track == "bgm_cyberpunk"


def test_compute_dynamic_diagnostic_normalizes_opposite_styles() -> None:
    cfg = ReignsGameConfig()
    cards_by_key = {c["card_key"]: c for c in _sample_cards()}

    aggressive = compute_dynamic_diagnostic(
        [
            {"card_key": "card-01-shadow-ai", "side": "left"},
            {"card_key": "card-04-dirty-rush", "side": "left"},
        ],
        cards_by_key,
        cfg,
    )
    assert aggressive["scores"]["speed_aggression"] == 100
    assert aggressive["scores"]["security_discipline"] == 0
    assert aggressive["archetype"] == "高速擴張型先鋒"
    assert aggressive["blind_spots"] == ["髒資料急單債", "影子 AI 外流盲點"]
    assert aggressive["agenda_topics"] == ["建立前處理清洗閘門", "盤點外部工具邊界"]

    compliant = compute_dynamic_diagnostic(
        [
            {"card_key": "card-01-shadow-ai", "side": "right"},
            {"card_key": "card-04-dirty-rush", "side": "right"},
        ],
        cards_by_key,
        cfg,
    )
    assert compliant["scores"]["speed_aggression"] == 0
    assert compliant["scores"]["security_discipline"] == 100
    assert compliant["archetype"] == "穩健平衡型架構師"
    assert compliant["blind_spots"] == []


@pytest.mark.asyncio
async def test_get_public_daily_deck_is_deterministic_per_date() -> None:
    mock_sb = MagicMock()
    svc = ReignsDeckService(supabase_client=mock_sb)
    svc._load_active_cards = AsyncMock(return_value=_sample_cards())  # type: ignore[method-assign]

    with patch("src.server.services.reigns_deck_service.load_settings_model", return_value=ReignsGameConfig()):
        deck_a = await svc.get_public_daily_deck(seed_day=date(2026, 12, 7))
        deck_b = await svc.get_public_daily_deck(seed_day=date(2026, 12, 7))

    assert deck_a["seed_number"] == deck_b["seed_number"]
    assert [c["card_key"] for c in deck_a["cards"]] == [c["card_key"] for c in deck_b["cards"]]
    assert deck_a["config"]["reigns_bg_overlay_top_alpha"] == 0.38


@pytest.mark.asyncio
async def test_generate_diagnostic_report_reuses_briefing_and_writes_inbound_lead() -> None:
    mock_sb = MagicMock()
    svc = ReignsDeckService(supabase_client=mock_sb)
    svc._load_active_cards = AsyncMock(return_value=_sample_cards())  # type: ignore[method-assign]

    fake_create_lead = AsyncMock(return_value=(True, {"lead": {"id": "lead-1"}}))
    with (
        patch("src.server.services.reigns_deck_service.load_settings_model", return_value=ReignsGameConfig()),
        patch(
            "src.server.services.reigns_deck_service.render_briefing_assets",
            new=AsyncMock(return_value=(b"PNG", b"%PDF-1.4-MOCK")),
        ) as mock_render,
        patch(
            "src.server.services.reigns_deck_service.LeadHandler",
            return_value=SimpleNamespace(create_lead=fake_create_lead),
        ),
    ):
        res = await svc.generate_diagnostic_report_and_lead(
            email="cto@acme-mfg.tw",
            company_name="Acme Mfg",
            turns_survived=5,
            ending_key="trust_low",
            choices=[{"card_key": "card-01-shadow-ai", "side": "left"}],
        )

    assert res["status"] == "success"
    assert res["filename"] == "archon-ai-readiness-acme-mfg.pdf"
    assert mock_render.await_count == 1
    fake_create_lead.assert_awaited_once()
    lead_payload = fake_create_lead.call_args.args[0]
    assert lead_payload["source"] == "reigns_tabletop"
    assert lead_payload["source_job_url"] == "reigns://cto@acme-mfg.tw"
    assert lead_payload["contact_email"] == "cto@acme-mfg.tw"
    assert "影子 AI 外流盲點" in lead_payload["identified_need"]
