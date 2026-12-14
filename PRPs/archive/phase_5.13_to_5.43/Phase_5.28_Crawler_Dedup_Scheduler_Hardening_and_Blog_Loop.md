# Phase 5.28: 104 爬蟲預先去重、Bob 文章 Telegram 閉環、TaskDispatcher 回收重派與排程精簡

> **狀態**：已完成（本機品質門禁與雲端 Supabase 實體對帳皆已通過）
> **目標分支**：`dev/twins`
> **核心原則**：嚴守 SSOT、DRY、不造輪子、不硬編碼、不改 A 壞 B、拒絕虛假開發與驗證。

---

## 背景與實測問題摘要（全數源自雲端 Supabase 與原始碼實查）

1. **104 爬蟲去重順序顛倒（重複頁空耗 ~5 分鐘 + Token 浪費）**：
   - `job104_client.py` 抓完列表頁後，對所有職缺逐筆 `sleep(3~7s)` 抓明細頁；回到 `job_board_service.py` 后，`_process_single_job` 又未先檢查 `existing_urls` 就跑向量比對與 LLM 評分，直到最後第 303 行才丟棄已存在 URL。
2. **`bob_market_report` 文章端斷鏈（歷史 66 次任務 0 篇產出）**：
   - `BlogGenerator.draft_daily_market_report_physical` 未檢查 `execute_query` 回傳值，寫入失敗仍回傳 `"Successfully generated..."` 使工單標為 `done`；寫入後僅設 `status="draft"`，未推送 Telegram 審核按鈕接上 `ApprovalManager`。
3. **31 筆 `Auto-Repair` 永久卡死在 `todo`**：
   - `task-sentinel` 將超時任務從 `processing/doing` 退回 `todo` 後，`task_dispatcher.py` 第 129 行只撈 `is_recurring=True` 重派，導致所有被回收的一次性任務永久孤立卡死。
4. **排程日誌噪音與週期錯配**：
   - `model_verification`（7 天 150 筆 log）無下游消費端，已由 CI 與 pre-commit hook 取代；
   - `system_probe` 正常通過時每小時寫 `archon_logs`（7 天 245 筆噪音）；
   - `whitelist_crawler_patrol` 目標設 `bi-weekly` 卻每日空轉（7 天 8 次 0 筆目標）。
   - *註*：`token_analysis` 已實查為 Cost Sentinel（7 天觸發 2 次預算超標 Telegram + 語音告警），**完整保留**。

---

## 實作拆解 (Track A–D)

### Track A：104 爬蟲預先 URL 去重（跳過重複頁 `sleep` 與重複評分）
- **修改檔案**：
  - `python/src/server/services/crawling/clients/job104_client.py`
  - `python/src/server/services/job_board_service.py`
- **實作細節（DRY 複用去重查詢）**：
  1. 在 `JobBoardService` 抽出共用 helper `_fetch_existing_urls(job_urls: list[str]) -> set[str]`。
  2. 在 `Job104Crawler.search_jobs(..., skip_urls: set[str] | None = None)` 與 `_fetch_all`：抓完列表頁取得 URL 清單後，先排除 `skip_urls` 再進入逐筆 `sleep(3~7s)` 與 `_fetch_job_detail_payload_sync`。
  3. 在 `JobBoardService.auto_fetch_daily_leads()` 取得列表後或透過 `search_jobs` 先查 `existing_urls`，且在 `identify_leads_and_save` 的 `_process_single_job` 入口處先檢查 `job.url in existing_urls` 直接略過，杜絕重複職缺浪費向量與 LLM 額度。
- **驗證**：擴充 `python/tests/server/services/test_job_board_service.py`，斷言已存在 URL 不會呼叫明細抓取與 `evaluate_lead_structured`。

### Track B：`bob_market_report` 修正假成功 + Telegram 文章審核閉環
- **修改檔案**：
  - `python/src/server/services/marketing/blog_generator.py`
  - `python/src/server/services/system/telegram_bot_gateway.py`（視行數上限可複用/委派 helper，確保 `<400L` 不觸發 monolith）
- **實作細節（不造輪子，直接複用 `ApprovalManager` 與 `TelegramBotGateway`）**：
  1. `BlogGenerator.draft_daily_market_report_physical`：改為接收 `ok, res = self.execute_query(...)`；若 `not ok`，記錄錯誤並明確回傳 `"Failed to insert Daily Market Intelligence blog post..."`，使 `DailyMarketReportStrategy` 正確標記 `failed`。
  2. 寫入成功時 `status` 設為 `"review"` 並取得 `post_id`，複用 `TelegramBotGateway` 發送「📝 **【Bob 每日市場文章待審核】**」卡片與 Inline 按鈕：
     - `✅ 核准發布` (`callback_data = f"blog_approve:{post_id}"`)
     - `❌ 退回修改` (`callback_data = f"blog_reject:{post_id}"`)
  3. 在 `TelegramBotGateway._handle_callback_query` 新增 `blog_approve:` / `blog_reject:` 分支，直接呼叫 `ApprovalManager(supabase).process_approval("blog", post_id, action, notes)` 並回覆 Telegram 確認結果。
- **驗證**：新增單元測試覆蓋 DB insert 失敗時不假成功、`blog_approve:` 轉 `published`、`blog_reject:` 轉 `changes_requested`。

### Track C：`task_dispatcher` 回收重派上限 + 清理歷史 31 筆卡死 `todo`
- **修改檔案**：
  - `python/src/server/schemas/settings.py`（`TaskDispatcherConfig`）
  - `python/src/server/services/scheduler/jobs/task_dispatcher.py`
  - `migration/2026_02_settings_consolidated.sql`
  - `migration/2026_01_schema_and_security.sql`（清理歷史超時卡死 `Auto-Repair` `todo` 單）
- **實作細節（SSOT 可控重試）**：
  1. `TaskDispatcherConfig` 新增 `max_reclaim_retries: int = Field(default=2, alias="MAX_RECLAIM_RETRIES")`。
  2. `task_dispatcher.py` 回收 `processing/doing` 超時任務時，遞增 `metadata.reclaim_count`：
     - `reclaim_count <= max_reclaim_retries`：退回 `todo` 並標記可重派，在 Step 2 一併重派執行。
     - `reclaim_count > max_reclaim_retries`：直接標記 `status = "failed"`（符合 `public.task_status` enum）並寫入告警日誌，防止無限重試或永久卡死。
- **驗證**：擴充 `python/tests/server/services/test_credentials_and_patrol_batch7_9.py` 的 `TestTaskDispatcher`，覆蓋第 1 次回收重派與達重試上限轉 `failed`。

### Track D：排程精簡與降噪（保留 `token_analysis`）
- **修改檔案**：
  - `python/src/server/schemas/settings.py`（`SchedulerConfig`）
  - `python/src/server/services/scheduler_service.py`
  - `python/src/server/services/scheduler/jobs/patrol.py`
  - `python/src/server/api_routes/admin_api.py`、`python/src/server/api_routes/internal_api.py`
  - `python/src/server/services/stats/_helpers.py`
  - `python/tests/unit/services/test_scheduler_service.py`、`python/tests/server/services/test_credentials_and_patrol_batch7_9.py`
- **實作細節**：
  1. **拔除 `model_verification`**：自排程、`SchedulerConfig`、手動觸發 API 白名單與 `STATELESS_PATROL_JOBS` 移除，模型檢查統一交由 CI 與 pre-commit hook。
  2. **`system_probe` 降噪**：正常 `Passed` 改為 `logger.debug`（不寫 `archon_logs`），僅失敗時寫 `ERROR`。
  3. **`whitelist_crawler_patrol` 改為每週執行（不靜默）**：於 `SchedulerConfig` 新增 `whitelist_crawler_patrol_days: str = Field(default="mon", alias="WHITELIST_CRAWLER_PATROL_DAYS")`，於 `scheduler_service.py` 改為每週 `CronTrigger(day_of_week=...)` + `_should_run_scheduled_job`，每次執行保留 `archon_logs` 巡檢紀錄。

---

## 品質門禁與驗證清單
- [x] `cd python && .venv/bin/ruff check src/ tests/`（0 errors）
- [x] `cd python && .venv/bin/mypy src`（0 errors）
- [x] `HOME=/tmp python/.venv/bin/pytest python/tests/server/services/test_job_board_service.py python/tests/server/services/test_credentials_and_patrol_batch7_9.py python/tests/unit/services/test_scheduler_service.py -v`（全數通過、0 skipped）
- [x] `python/.venv/bin/python scripts/phase_audit.py --offline`（0 monoliths `>400L`、0 repository bypasses、SSOT 通過）
- [x] 雲端 Supabase 執行更新後的 `migration/2026_01_schema_and_security.sql` 與 `migration/2026_02_settings_consolidated.sql` 並實測對帳（2026-12-02 實查：`schema_migrations` 就位、`Auto-Repair` `todo` 殘留 0 筆、`MAX_RECLAIM_RETRIES=2`、`LOG_PATROL_COOLDOWN_MINS=120`）
