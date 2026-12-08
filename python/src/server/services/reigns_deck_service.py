"""Service layer for Archon: AI Readiness Tabletop Simulator (SSOT deck, dynamic diagnostics, Swiss PDF & Inbound leads)."""

from __future__ import annotations

import base64
import hashlib
import random
from datetime import date
from typing import Any

from supabase import Client

from ..repositories.base_repository import BaseRepository
from ..schemas.settings import ReignsGameConfig
from .marketing.lead_handler import LeadHandler
from .settings_service import load_settings_model
from .system.briefing_renderer import BriefingColumn, BriefingDeckPayload, BriefingTheme, render_briefing_assets

TELEMETRY_AXES: tuple[tuple[str, str], ...] = (
    ("speed_aggression", "推進激進度 Speed Aggression"),
    ("security_discipline", "資安治理紀律 Security Discipline"),
    ("cost_control", "成本算力紀律 Cost Control"),
    ("org_alignment", "組織人才對齊 Org Alignment"),
)

ENDINGS_CATALOG: dict[str, dict[str, str]] = {
    "cash_low": {
        "title": "《資金斷鏈：算力比房租先欠費》",
        "tag": "現金流歸零 (0%)",
        "quote": "模型跑得再聰明，沒付帳單一樣得去咖啡廳借 Wi-Fi。",
        "unlock_relic": "action_keyword",
    },
    "cash_high": {
        "title": "《資本反噬：你被自己的對賭條款踢出董事會》",
        "tag": "資本失控 (100%)",
        "quote": "恭喜公司估值破億，但門禁卡明天起刷不進去了。",
        "unlock_relic": "action_leech",
    },
    "trust_low": {
        "title": "《全網封鎖社死：連自家業務都假裝不認識你》",
        "tag": "客戶信任歸零 (0%)",
        "quote": "省下了把關的時間，卻要用未來三年來打道歉電話。",
        "unlock_relic": "action_reranker",
    },
    "trust_high": {
        "title": "《客製化許願池：團隊淪為 VIP 專屬許願機》",
        "tag": "過度討好爆表 (100%)",
        "quote": "每位客戶都愛死你了，因為你的工程師已經 72 小時沒下班。",
        "unlock_relic": "action_dense",
    },
    "compute_low": {
        "title": "《全面斷線：整間公司回到手寫傳票時代》",
        "tag": "AI 穩定度歸零 (0%)",
        "quote": "沒有備援的單點依賴，只在一夕之間讓 AI 變回人工。",
        "unlock_relic": "action_emp",
    },
    "compute_high": {
        "title": "《天網覺醒：AI 決定先把人類老闆移出群組》",
        "tag": "過度自動化失控 (100%)",
        "quote": "系統認為你的審批延遲是公司最大瓶頸，已將你設為唯讀權限。",
        "unlock_relic": "action_overclock",
    },
    "buzz_low": {
        "title": "《隱形冠軍（字面意義）：做到倒閉都沒人知道》",
        "tag": "品牌聲量歸零 (0%)",
        "quote": "架構寫得像藝術品，可惜客戶連你的名字都沒聽過。",
        "unlock_relic": "action_trojan",
    },
    "buzz_high": {
        "title": "《流量炎上：全網同行聯手替你做免費壓力測試》",
        "tag": "公關過熱爆表 (100%)",
        "quote": "恭喜你真的出圈了，現在記者、酸民跟競爭對手都在同一間聊天室。",
        "unlock_relic": "action_xray",
    },
    "david_hidden": {
        "title": "《隱藏結局：雙倍年薪無縫轉職 AI 總監》",
        "tag": "David 隱藏支線",
        "quote": "公司撐不下去了沒關係，隔壁大廠剛遞來雙倍薪資聘書——條件是別再寫這種加班系統。",
        "unlock_relic": "action_graphrag",
    },
    "victory": {
        "title": "《穩健商轉：真正能賺錢的 AI 營運體系》",
        "tag": "第 12 季穩健落幕",
        "quote": "你沒有被熱血沖昏頭，也沒有被恐懼綁死——在失控邊緣守住了賺錢與合規的黃金平衡。",
        "unlock_relic": "action_neurotoxin",
    },
}

RELICS_CATALOG: list[dict[str, str]] = [
    {"key": "action_reranker", "name": "品質覆核閘門", "effect": "整局自動擋掉 1 次導致客戶信任歸零的致命失誤（鎖回 15%）。"},
    {"key": "action_emp", "name": "緊急斷電開關", "effect": "整局可解除 1 次已觸發的因果反噬（改為全指標輕微波動）。"},
    {"key": "action_xray", "name": "資安 X 光透視", "effect": "懸停選項時額外揭露「是否會埋下延遲伏筆」。"},
    {"key": "action_keyword", "name": "成本精算表", "effect": "全場所有節流或合規選項造成的現金流扣減減半。"},
    {"key": "action_dense", "name": "語意過濾網", "effect": "第一次面臨公關爭議或炎上時，聲量與信任傷害減半。"},
    {"key": "action_graphrag", "name": "知識圖譜護身符", "effect": "4 條指標維持安全帶時，緩步修復組織穩定度。"},
    {"key": "action_overclock", "name": "算力超頻券", "effect": "所有積極衝刺選項的現金流與聲量收益提升。"},
    {"key": "action_trojan", "name": "同行逆向情資", "effect": "面對公關／品牌挑戰卡時反客為主額外拉升聲量。"},
    {"key": "action_leech", "name": "對沖現金池", "effect": "每次現金扣減時，將部分損失轉化為客戶信任回補。"},
    {"key": "action_neurotoxin", "name": "極限鋼索大師", "effect": "指標進入警戒區時撐過回合可解鎖大師勳章。"},
]


def _seed_int(seed_day: date) -> int:
    digest = hashlib.sha256(seed_day.isoformat().encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


def _deterministic_act_order(cards: list[dict[str, Any]], seed_num: int) -> list[dict[str, Any]]:
    """Preserve Act 1 -> Act 2 -> Act 3 tension curve while shuffling within Acts 2 and 3 by Daily Seed."""
    act1 = sorted([c for c in cards if c.get("act") == 1], key=lambda c: int(c.get("sort_order", 0)))
    act2 = [c for c in cards if c.get("act") == 2]
    act3 = [c for c in cards if c.get("act") == 3]
    rng = random.Random(seed_num)
    rng.shuffle(act2)
    rng.shuffle(act3)
    return act1 + act2 + act3


def compute_dynamic_diagnostic(
    choices_log: list[dict[str, str]],
    cards_by_key: dict[str, dict[str, Any]],
    cfg: ReignsGameConfig,
) -> dict[str, Any]:
    """Compute min-max normalized 4-axis telemetry scores and extract top 2 real blind spots."""
    actual = {k: 0 for k, _ in TELEMETRY_AXES}
    min_possible = {k: 0 for k, _ in TELEMETRY_AXES}
    max_possible = {k: 0 for k, _ in TELEMETRY_AXES}
    scored_blind_spots: list[tuple[int, str, str]] = []

    for entry in choices_log:
        card = cards_by_key.get(str(entry.get("card_key", "")))
        side = entry.get("side")
        if not card or side not in ("left", "right"):
            continue

        left_t = card["left_choice"].get("telemetry", {})
        right_t = card["right_choice"].get("telemetry", {})
        chosen = card[f"{side}_choice"]
        chosen_t = chosen.get("telemetry", {})

        for axis, _ in TELEMETRY_AXES:
            lv = int(left_t.get(axis, 0))
            rv = int(right_t.get(axis, 0))
            actual[axis] += int(chosen_t.get(axis, 0))
            min_possible[axis] += min(lv, rv)
            max_possible[axis] += max(lv, rv)

        summary = chosen.get("blind_spot_summary")
        agenda = chosen.get("agenda_topic")
        if summary:
            governance_score = (
                int(chosen_t.get("security_discipline", 0))
                + int(chosen_t.get("cost_control", 0))
                + int(chosen_t.get("org_alignment", 0))
            )
            scored_blind_spots.append((governance_score, str(summary), str(agenda or "")))

    axes_result: list[dict[str, Any]] = []
    scores_map: dict[str, int] = {}
    for axis, label in TELEMETRY_AXES:
        lo, hi = min_possible[axis], max_possible[axis]
        score = 50 if hi <= lo else round(((actual[axis] - lo) / (hi - lo)) * 100)
        score = max(0, min(100, score))
        scores_map[axis] = score

        if axis == "speed_aggression":
            tier = "high_pressure" if score > cfg.reigns_diagnostic_moderate_max else "balanced"
        elif score <= cfg.reigns_diagnostic_high_risk_max:
            tier = "high_risk"
        elif score <= cfg.reigns_diagnostic_moderate_max:
            tier = "moderate"
        else:
            tier = "strong"
        axes_result.append({"key": axis, "label": label, "score": score, "tier": tier})

    scored_blind_spots.sort(key=lambda item: item[0])
    top_blind_spots = [item[1] for item in scored_blind_spots[:2]]
    top_agendas = [item[2] for item in scored_blind_spots[:2] if item[2]]

    archetype = (
        "高速擴張型先鋒"
        if scores_map["speed_aggression"] > cfg.reigns_diagnostic_moderate_max
        and scores_map["security_discipline"] <= cfg.reigns_diagnostic_high_risk_max
        else "穩健平衡型架構師"
        if scores_map["security_discipline"] > cfg.reigns_diagnostic_moderate_max
        else "務實成長型營運者"
    )
    return {
        "archetype": archetype,
        "axes": axes_result,
        "scores": scores_map,
        "blind_spots": top_blind_spots,
        "agenda_topics": top_agendas,
    }


class ReignsDeckService(BaseRepository):
    """Handles public deck loading, daily run recording, Swiss PDF generation, and Inbound lead capture."""

    def __init__(self, supabase_client: Client | None = None) -> None:
        super().__init__(supabase_client)

    async def _load_active_cards(self) -> list[dict[str, Any]]:
        query = (
            self.supabase_client.table("game_reigns_cards")
            .select("*")
            .eq("is_active", True)
            .order("act")
            .order("sort_order")
        )
        success, res = await self.execute_query_async(query, "Failed to load active reigns cards")
        if not success or not isinstance(res, dict):
            raise ValueError("Failed to load active reigns cards.")
        return list(res.get("data", []))

    async def get_public_daily_deck(self, seed_day: date | None = None) -> dict[str, Any]:
        target_day = seed_day or date.today()
        seed_num = _seed_int(target_day)
        cfg = load_settings_model(ReignsGameConfig, self.supabase_client)
        all_cards = await self._load_active_cards()

        main_cards = [c for c in all_cards if not c.get("is_backlash")]
        backlash_cards = [c for c in all_cards if c.get("is_backlash")]
        ordered_main = _deterministic_act_order(main_cards, seed_num)[: cfg.reigns_deck_size]

        return {
            "seed_date": target_day.isoformat(),
            "seed_number": seed_num % 1000,
            "config": cfg.model_dump(),
            "cards": ordered_main,
            "backlash_cards": backlash_cards,
            "endings": ENDINGS_CATALOG,
            "relics": RELICS_CATALOG,
        }

    async def record_daily_run(
        self,
        *,
        seed_date_str: str,
        player_key: str,
        turns_survived: int,
        ending_key: str,
        choices: list[dict[str, str]],
    ) -> dict[str, Any]:
        cfg = load_settings_model(ReignsGameConfig, self.supabase_client)
        all_cards = await self._load_active_cards()
        cards_by_key = {str(c["card_key"]): c for c in all_cards}
        diagnostic = compute_dynamic_diagnostic(choices, cards_by_key, cfg)

        payload = {
            "seed_date": seed_date_str,
            "player_key": player_key[:64],
            "turns_survived": turns_survived,
            "ending_key": ending_key,
            "telemetry_scores": diagnostic["scores"],
        }
        query = self.supabase_client.table("game_reigns_daily_runs").insert(payload)
        await self.execute_query_async(query, "Failed to record daily run")
        return diagnostic

    async def generate_diagnostic_report_and_lead(
        self,
        *,
        email: str,
        company_name: str | None,
        turns_survived: int,
        ending_key: str,
        choices: list[dict[str, str]],
    ) -> dict[str, Any]:
        cfg = load_settings_model(ReignsGameConfig, self.supabase_client)
        all_cards = await self._load_active_cards()
        cards_by_key = {str(c["card_key"]): c for c in all_cards}
        diagnostic = compute_dynamic_diagnostic(choices, cards_by_key, cfg)

        resolved_company = (company_name or "").strip() or email.split("@")[-1].split(".")[0].upper()
        ending_info = ENDINGS_CATALOG.get(ending_key, ENDINGS_CATALOG["victory"])
        blind_spots = diagnostic["blind_spots"] or ["本次決策過程未暴露顯著高危盲點，建議聚焦規模化標準交付。"]
        agendas = diagnostic["agenda_topics"] or ["盤點最高重複性人工流程，設計 14 天低風險試點。"]

        columns: list[BriefingColumn] = [
            {
                "index_label": "01 / 行為診斷原型",
                "title": diagnostic["archetype"],
                "body": " · ".join(f"{a['label'].split()[0]} {a['score']}/100" for a in diagnostic["axes"]),
                "metric_value": str(diagnostic["scores"]["security_discipline"]),
                "metric_unit": "/100 資安治理紀律",
            },
            {
                "index_label": "02 / 沙盤曝光盲點",
                "title": "最急需補強的 2 個風險點",
                "body": " / ".join(blind_spots),
            },
            {
                "index_label": "03 / 20 分鐘會議議程",
                "title": "低風險試點切入順序",
                "body": " → ".join(agendas),
            },
        ]
        deck_payload: BriefingDeckPayload = {
            "masthead_left": "ARCHON EXECUTIVE AI READINESS DIAGNOSTIC",
            "masthead_right": date.today().isoformat(),
            "kicker": f"企業對象：{resolved_company} ({email})",
            "headline": f"AI 導入風險體檢簡報 — {diagnostic['archetype']}",
            "subtitle": f"沙盤存活 {turns_survived} 季 · 結局：{ending_info['title']}",
            "columns": columns,
            "sources": [{"label": "Inbound", "text": f"依 {len(choices)} 次實際滑牌決策動態計算"}],
            "footer_left": "Archon B2B AI Architecture Advisory",
            "footer_right": "Confidential Executive Brief",
        }
        _, pdf_bytes = await render_briefing_assets(deck_payload, BriefingTheme.SWISS)

        lead_handler = LeadHandler(self.supabase_client)
        await lead_handler.create_lead(
            {
                "company_name": resolved_company,
                "source_job_url": f"reigns://{email}",
                "contact_email": email,
                "email": email,
                "source": "reigns_tabletop",
                "status": "qualified",
                "identified_need": " | ".join(blind_spots),
                "pitch_content": f"[{diagnostic['archetype']}] 建議 20 分鐘會議切入：{'；'.join(agendas)}",
                "enrichment_score": max(50, 100 - int(diagnostic["scores"]["security_discipline"])),
            }
        )

        return {
            "status": "success",
            "diagnostic": diagnostic,
            "pdf_base64": base64.b64encode(pdf_bytes).decode("ascii"),
            "filename": f"archon-ai-readiness-{resolved_company.lower().replace(' ', '-')}.pdf",
        }


_reigns_deck_service: ReignsDeckService | None = None


def get_reigns_deck_service() -> ReignsDeckService:
    """Lazy-initialize ReignsDeckService so importing this module never requires live env at collection time."""
    global _reigns_deck_service
    if _reigns_deck_service is None:
        _reigns_deck_service = ReignsDeckService()
    return _reigns_deck_service
