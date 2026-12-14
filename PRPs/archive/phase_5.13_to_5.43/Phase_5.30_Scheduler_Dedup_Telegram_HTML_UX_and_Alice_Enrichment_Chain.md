# Phase 5.30: 排程防重複、Telegram HTML 統一 UX、Alice 情報鏈與 Prompt SSOT 收斂

> **狀態**：已完成（本機品質門禁與雲端 SQL 實體對帳皆已通過）
> **目標分支**：`dev/twins`
> **核心原則**：嚴守 SSOT、DRY、不造輪子、不硬編碼、不改 A 漏 B、拒絕虛假開發與驗證。

---

## 背景與實測問題摘要（全數源自 2026-12-02～12-03 雲端 Supabase 與原始碼實查）

1. **日報 `16:18` 重複連發兩篇（`message_id: 253` & `254`）**：
   - `archon_tasks` 於 `2026-12-02T08:18:02Z` 建立 `5b522c1f`，僅隔 4 秒於 `08:18:06Z` 建立同標題 `1216821d`；`LAST_RUN_DAILY_EXECUTIVE_SUMMARY` 直到 `08:18:09Z` 才寫入。
   - **根因**：`scheduler_service.py` 的 `_build_stateful_wrapper` 先讀 `LAST_RUN_*`、執行完才寫回，缺乏跨實例（本機／HF Space）原子搶佔；且 `report_service.py` `_create_summary_task_and_log` 建單前未檢查同日同標題是否已存在。
2. **Telegram 報表破版與重複洗版（As-Is → To-Be）**：
   - 日／週／月報使用 `###` 標題與 GFM `| --- |` 表格搭配 `parse_mode="Markdown"`，導致手機端 `###` 原字外露與表格管線 `|` 歪斜破版。
   - 午間 `leads_patrol.py` 送出長篇戰鬥簡報（5 家摘要＋2 封破冰信）後又連發 3 張潛客互動卡，資訊高度重複。
3. **Alice 潛客卡與顧問結論情報鏈斷層（圖二／圖三實測）**：
   - `telegram_lead_handlers.py` 的 `handle_lead_callback_query` 僅傳 `location / salary / contact_name / industry / identified_need` 給 `SalesPitchGenerator`（無公司官網、核心產品、規模或真實決策者），卻在最後才讓使用者點 `[🔍 找決策者]`。
   - 現有 `EnrichmentService.enrich_lead`（`enrichment_service.py`）已可補齊 104 官網與公司規模／產業欄位，卻未串接於推卡／產話術前。
4. **Prompt 殘留硬編碼與雲端孤兒鍵**：
   - `ALL_PROMPTS`（53 支）與雲端 `archon_prompts` 雖 53/53 一致，但 `agent_registry.py`、`source_management_logic.py`、`ai_operations.py`、`nexus_oracle_agent.py` 仍有散落硬編碼 Prompt，多處呼叫端重複寫 `default="..."` Fallback，且雲端殘留 12 支已退場／重複舊鍵。

---

## 實作拆解 (Track A–D)

### Track A（P0）：排程原子搶佔與報表同日去重（防雙發）
- **不造輪子，直接補強現有排程與建單閘門**：
  1. **`python/src/server/services/scheduler_service.py`**：
     - `_build_stateful_wrapper` 在檢查 `should_run=True` 後、執行 `job_func()` **前**，優先嘗試以 `LAST_RUN_{JOB_ID}` 寫入當次執行標記（或比對舊 timestamp 樂觀鎖／冷卻窗），失敗才回滾，阻斷本機與 HF Space 同秒雙觸發。
  2. **`python/src/server/services/report_service.py`**：
     - `_create_summary_task_and_log` 建立 `[{title_prefix}] Executive Summary (...)` 前，先查詢 `archon_tasks` 是否已存在同 `title`（且非 `failed`）之當期工單；若已存在則記錄 info 並跳過重複建單與 Telegram 推播。

### Track B（P0）：補齊 Alice 情報鏈 ＋ 商業雷達簡報瘦身
- **複用現有 `EnrichmentService`（不造輪子）**：
  1. **`python/src/server/services/scheduler/jobs/leads_patrol.py`**：
     - 推播 `leads[:3]` 互動卡前，若 `not lead.get("company_website")` 或 `not lead.get("industry")`，先呼叫既有的 `EnrichmentService.enrich_lead(lead["id"])` 補齊公司官網、人數規模與產業別並重讀最新資料。
     - 將商業雷達戰鬥簡報瘦身為 **5 行總覽**（日期、合格家數、Top 3 公司＋分數＋地點），不再重複貼長篇破冰信（詳細提案收斂在互動卡按鈕）。
  2. **`python/src/server/services/system/telegram_lead_handlers.py`**：
     - `build_lead_card_payload` 顯示企業規模（`company_employees`）、產業別（`industry`）、評分與切入點；若有 `company_website` 則在連結列附上 `[🌐 公司官網]`。
     - `handle_lead_callback_query`（`ld_a` / `ld_d`）若偵測到該 lead 尚未補齊 `company_website` / `industry`，先觸發一次 `EnrichmentService.enrich_lead(lead_id)`，並將 `company_website`、`company_employees` 一併傳入 `SalesPitchGenerator.generate_pitch` 的 `context`；若窗口仍僅為 `HR` 或空白，話術開頭明確標註「`⚠️ 尚未鎖定決策者，建議先點下方找決策者後再寄出`」。

### Track C（P1）：Telegram 報表 UX 統一（Telegram HTML 零破版）
- **複用既有 `telegram_service.send_message(parse_mode="HTML")` 與 `enduser-ui-fe/api/telegram.js`**：
  1. **`python/src/server/services/system/telegram_formatting.py`**：
     - 新增純函式 `markdown_report_to_telegram_html(text: str) -> str`（DRY 共用於 Daily / Weekly / Monthly / Fallback）：
       - 逸出 `<`、`>`、`&`
       - 將 `### 標題` 與 `**粗體**` 轉為 `<b>...</b>`
       - 將 GFM Markdown 表格轉為緊湊條列或 `<pre>` 等寬區塊（手機不破版）
       - 保留金字塔結構順序：`🎯 下一步行動` ← `📌 3 條核心論述` ← `📊 佐證數據`
  2. **`python/src/server/services/report_service.py`**：
     - `send_summary_telegram` 改以 `parse_mode="HTML"` 發送，Admin UI 連結改為 `<a href="...">點擊前往</a>`。

### Track D（P2）：Prompt SSOT 收斂與雲端孤兒鍵清理
- **修改檔案**：
  - `python/src/server/prompts/__init__.py`、`python/src/server/services/agent_registry.py`、`python/src/server/services/source_management_logic.py`、`python/src/server/services/projects/tasks/ai_operations.py`、`python/src/agents/nexus_oracle_agent.py`
  - `migration/20261203_cleanup_orphan_prompts_and_ssot.sql`（清理雲端 12 支已退場／重複舊鍵，保留 38 支 `ART_ASSET_*` 與 `ALL_PROMPTS`）
- **原則**：
  - 散落硬編碼收斂入 `ALL_PROMPTS` 並統一走 `prompt_service.get_prompt(...)`；移除多餘的呼叫端簡化 `default="..."` 字串。
  - **防改 A 漏 B**：逐一檢查 `test_prompt_ssot.py` 與各 Agent 單元測試 Mock，確認無任何測試依賴舊鍵或舊 fallback 字串。

---

## 品質門禁與驗證清單（實作完成後執行，拒絕虛假開發與驗證）
- [x] `cd python && .venv/bin/ruff check src/ tests/`（0 errors）
- [x] `cd python && .venv/bin/mypy src`（0 errors）
- [x] `python3 scripts/phase_audit.py --offline`（0 monoliths `>400L`、0 repository bypasses、SSOT 通過）
- [x] `pytest` 覆蓋並通過（81 passed, 0 skipped）：
  - 排程搶佔與 `ReportService` 同日同標題去重測試（驗證不重複建單、不雙發 Telegram）
  - `markdown_report_to_telegram_html` 單元測試（驗證無 `###`、無破版 `| --- |`、HTML 標籤成對合法）
  - `leads_patrol` ＋ `handle_lead_callback_query` 串接 `EnrichmentService.enrich_lead` 與公司官網/規模注入測試
  - `test_prompt_ssot.py` 與全量受影響測試套件
- [x] 雲端執行 `migration/20261203_cleanup_orphan_prompts_and_ssot.sql` 後再做實體對帳（2026-12-03 實查：`schema_migrations` 就位、8 支孤兒鍵全清、`ALL_PROMPTS` 60/60 覆蓋雲端）。
