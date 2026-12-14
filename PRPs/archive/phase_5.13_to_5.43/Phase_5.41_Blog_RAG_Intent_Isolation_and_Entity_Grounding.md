# Phase 5.41: Blog RAG Intent Isolation, Two-Layer E-E-A-T Cascade, and B2B Marketing Voice

**Status**: Completed (2026-12-11) — 雲端 SQL 已執行生效  
**Source**: 物理鏈路追蹤（`leads_patrol.py` → `blog_generator.py` → `guardrail_service.py`）＋ 業界 B2B E-E-A-T / G-Eval 級聯門禁對照

---

## 1. 背景與實證依據（拒絕症狀補丁與關鍵字假分數）

透過對照實際程式碼、線上樣本（「欣欣天然氣」88 分八股文）與業界評測標準，確認三大結構性問題：

1. **RAG 指令污染查詢（Instruction-Polluted Query）**：
   - [leads_patrol.py#L218-L220](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/leads_patrol.py#L218-L220) 將英文 `LEADS_PATROL_PROMPT` 與商機資料混為 `task_desc`。
   - [blog_generator.py#L238-L239](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_generator.py#L238-L239) 直接拿 `task_desc[:300]` 查詢 RAG——前 300 字幾乎全是英文 Prompt 指令，導致知識庫檢索失效。
2. **單層關鍵字計數失效（Keyword Stuffing Trap）**：
   - 現有 `GuardrailService.score_b2b_article`（[guardrail_service.py#L173-L232](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/guardrail_service.py#L173-L232)）以靜態詞表計數打 `0–100` 分，導致八股文靠湊字數與名詞即可拿 `88` 分過關；且 `_extract_short_company_names`（`L292`）未剝除 Markdown `**` 粗體符號。
   - 依業界共識，確定性規則只能當 **Layer 1 地板守門**，語意與說服力必須交由 **Layer 2 E-E-A-T G-Eval** 把關。
3. **受眾與口味錯位（技術規格書 vs B2B 行銷顧問文）**：
   - 現行 `BLOG_DRAFT` / `LEADS_PATROL_PROMPT` 與 `BlogQualityConfig.blog_arch_terms` 過度獎勵後端縮寫（`DLQ`、`idempotency`、`Schema`、`SSOT`），迫使行銷文寫成工程師技術文件，不符合企業主／營運主管閱讀口味。

---

## 2. 實作項目 (Implementation Plan — 不造輪子、SSOT / DRY)

### Track A：RAG 實體隔離檢索與上下文補實（`leads_patrol.py` / `blog_generator.py`）
* **作法**：
  * `draft_daily_market_report_physical` 抽離純事實查詢（企業名、產業、職缺標題、`identified_need`）進行 `_get_expert_style_context(...)`，嚴禁再將英文 Prompt 頭 300 字送入 RAG。
  * 復用 `sales_pitch.py` 既有的官網摘要抓取函式補實目標企業上下文（不另造爬蟲輪子）。
  * 維持「實測數據為加分項、無數據不准捏造」原則。

### Track B：兩層級聯品質門禁（`blog_quality_settings.py` / `guardrail_service.py` / `blog_generator.py`）
* **Layer 1：確定性地板守門（$0 成本，未過直接攔截不進 Layer 2）**
  * 復用 `GuardrailService.find_b2b_quality_issues`：檢查紅線禁用詞（`blog_forbidden_terms`）、未佐證百分比、樣板／框架詞外洩、字數下限（`blog_stub_min_length` / `blog_min_length`）。
  * 修正 `_extract_short_company_names` 剝除 `**` Markdown 粗體（同步修復 `score_b2b_article` 與 `score_daily_report`），強制文章必須實際提及 Context 目標企業名稱。
* **Layer 2：E-E-A-T + 行銷口味 G-Eval Judge（通過 Layer 1 才觸發）**
  * 以 `SYSTEM_MODELS` SSOT 模型進行單次結構化評分（1–5 分制錨點，禁用 Verbosity Bias 不以字數多給分），權重全數集中於 `BlogQualityConfig`（預設對齊業界配比，可由 DB `archon_settings` 調整）：
    1. **痛點洞察與專業深度（Expertise）：`30%`（`0.30`）**
    2. **商業信任與顧問邊界（Trustworthiness）：`25%`（`0.25`）** — 誠實點出「何時先別導入」與維運代價，非硬銷
    3. **企業情境與第一手接地（Experience）：`20%`（`0.20`）** — 緊扣該企業真實職缺與營運場景
    4. **ICP 行銷說服與行動性（Actionability）：`15%`（`0.15`）** — 高管聽得懂的白話商業價值，禁止堆砌後端工程縮寫
    5. **來源佐證度（Authoritativeness）：`10%`（`0.10`）** — 正確引用 Context／RAG 事實（無外部數據時以不捏造、忠於 Context 為準，不因此誤殺）
  * **換算與重寫閉環**：加權總分換算 `0–100`；`< BLOG_MIN_SEND_SCORE (85)` 時帶具體維度扣分原因觸發 `1` 次重寫，仍 `< 85` 鎖定為 `status='draft'` 不推 Telegram。
  * **無金鑰／離線 Fallback**：若無可用 LLM Key，僅能以 Layer 1 上限控管並寫入警告，不得回傳虛假高分。

### Track C：Prompt 轉為 B2B 行銷顧問口味與雲端 SSOT 同步（`pm_prompts.py` + `migration/`）
* **作法**：
  * 更新 `BLOG_DRAFT` 與 `LEADS_PATROL_PROMPT`：明定受眾為企業主／營運決策者，要求用**營運／合規／重工代價**與**不拆既有系統的低風險解法**溝通；禁止直譯「負面邊界條件／負向邊界」，並禁止堆砌 `DLQ`、`idempotency`、`Schema` 等後端縮寫當賣點。
  * 產出對應 `migration/` SQL 更新雲端 `archon_prompts` 與 `archon_settings`，確保代碼與 DB SSOT 一致。

---

## 3. 驗收標準 (Acceptance Criteria — 零虛假驗證)
* [x] `BlogQualityConfig` 權重總和驗證為 `1.00`（`0.30 + 0.25 + 0.20 + 0.15 + 0.10`），無程式碼內硬編碼魔術數字或模型名稱。
* [x] `ruff check` 與 `mypy src/` 0 錯誤。
* [x] `pytest` 實跑 [test_blog_quality_gate.py](file:///Users/vincenta/GoogleKwok022/Archon/python/tests/server/services/test_blog_quality_gate.py)、[test_blog_generator_keywords.py](file:///Users/vincenta/GoogleKwok022/Archon/python/tests/services/test_blog_generator_keywords.py)、[test_daily_market_report_strategy.py](file:///Users/vincenta/GoogleKwok022/Archon/python/tests/services/test_daily_market_report_strategy.py) 與 `test_report_service.py` 全數通過（`32 passed, 3 warnings`）。
* [x] `scripts/phase_audit.py --offline` 通過（無 `>400L` Monolith、重複密度 `3.45% <= 4.5%`、`guardrail_service.py` `378L` 與 `blog_generator.py` `355L`）。
* [x] 實測驗證 RAG 查詢字串不含英文 Prompt 指令，且 `_extract_short_company_names` 可正確解析 `- **欣欣天然氣股份有限公司**`。
