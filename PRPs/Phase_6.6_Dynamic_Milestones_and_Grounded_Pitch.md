# Phase 6.6: 目的導向 `>= 85` 品質門禁與非死板結構化圖卡（SSOT / DRY）

> **狀態**：已核准實作中
> **核心原則**：**不硬編碼、嚴守 SSOT / DRY、不造輪子、不改 A 壞 B、無虛假開發與驗證**

---

## 1. 核心架構修正（擺脫死板模板與字數閹割）
1. **解除固定字數緊箍咒**：`NotificationConfig.pitch_max_chars` 預設改為 `0`（不設硬性字數上限），`SALES_PITCH` / `DAVID_JOB_PITCH` / `DUAL_TRACK_PITCH` 移除 `260` / `120` 字上限與 `14天/30天` 固定承諾，改為要求達成 **McKinsey SCQA / 顧問提案目的**。
2. **全項目統一 `>= 85` 分門檻（複用 `BlogQualityConfig.blog_min_send_score = 85`，不造新輪子）**：
   - **Bob 每日文章**：維持既有 L1（`GuardrailService.score_b2b_article`）+ L2（`evaluate_eeat_judge`）雙層 `>= 85` 門檻。
   - **Alice 1-on-1 Pitch（Swiss）**：新增 L1 硬底線檢查 + 複用 L2 `evaluate_eeat_judge` 語意評審（不以關鍵字計數綁死），未達 `85` 分帶具體扣分原因自動重寫一次，並回傳 `ai_score`。
   - **深度背調工單（`🕵️ 深度背調`）**：`send_task_completion_notification()` 補入 `GuardrailService.score_b2b_article` 檢核，未達 `85` 分於通知明確標示警示與扣分原因。
3. **三張圖卡內容實證化（[briefing_payloads.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/briefing_payloads.py)）**：
   - **Swiss**：移除 `"PHASED"` 佔位字、清理公司名底線、消除 `C 衝突` 與 `01` 逐字重複。
   - **Editorial**：左側承載文章本體 3 段實質研報論述，右側顯示引用企業數與產業聚焦（不硬切公司全名），側欄改吃文章實質切入點。
   - **BMC**：全面移除「醫療/製造合規」等跨產業硬編碼公版，改依實際標的、研報洞見、實測 ROI 與 Strategyzer「待驗證紅燈假設」動態填入 9 宮格。

---

## 2. 物理驗證門禁
1. `uv run --directory python ruff check && uv run --directory python mypy src/`
2. `uv run --directory python pytest tests/services/test_briefing_renderer.py tests/services/test_leads_outreach.py tests/server/services/test_leads_patrol_and_triggers_batch4.py tests/services/test_commercial_pipeline.py tests/agents/workflow/test_phase_5_15_p2_a2a_and_telegram.py -q`
3. `uv run --directory python python ../scripts/preflight_telegram.py --dry-run`
4. `make phase-audit`
5. 以真實渲染產出新版 Swiss / Editorial / BMC PNG 供使用者視覺驗收。
