# Phase 6.5: Bob 每日文章閉環（Search Grounding + 有界遞補 + TG 失敗回報）與跨實例通知去重

> **狀態**：規劃完成（Part A 已實作驗證，Part B 待核准後實作）
> **核心原則**：**不硬編碼、嚴守 SSOT / DRY、不造輪子、不改 A 壞 B、無虛假驗證**

---

## 1. Part A：跨實例完工通知去重（已完成）
- **位置**：[telegram_command_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_command_handlers.py#L162-L214)
- **機制**：在單機 `deque` 之後補上 Supabase `archon_logs` 跨實例去重（`source="telegram-completion-dedup"`），防止本機 Docker 與雲端 HF 雙開時重複發送「工單已完成」通知。
- **驗證**：`test_completion_notification_cross_instance_dedup`（`10 passed`）。

---

## 2. Part B：Bob 每日文章閉環架構（SSOT / DRY）

### A. SSOT 設定擴充（零硬編碼）
於 [blog_quality_settings.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/blog_quality_settings.py)（`BlogQualityConfig`）新增：
- `blog_candidate_fallback_limit: int = Field(default=3, alias="BLOG_CANDIDATE_FALLBACK_LIMIT")` — 每日最多遞補嘗試的高意向潛客家數。
- `blog_enable_search_grounding: bool = Field(default=True, alias="BLOG_ENABLE_SEARCH_GROUNDING")` — 每日文章產出與重寫是否啟用 Gemini 原生 `GoogleSearch()` grounding 補實證數據（複用 `draft_blog()` 既有模式，不造新輪子）。

### B. 候選傳遞與有界遞補流程（Short-Circuit）
1. **排程端（[leads_patrol.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/leads_patrol.py)）**：
   - `run_market_report()` 透過共用 `fetch_qualified_leads_since` 撈取 Top `N`（`limit=max(1, blog_config.blog_candidate_fallback_limit)`）潛客。
   - 保持 `task_desc` 聚焦第 1 家（維持現有單一產業聚焦與測試相容），並將完整候選摘要清單寫入 `archon_tasks.metadata["candidate_leads"]`。
2. **生成與遞補端（[blog_generator.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_generator.py) & [blog_research_audit.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_research_audit.py)）**：
   - `draft_daily_market_report_physical()` 依序嘗試 `metadata.candidate_leads`（若無則退回單篇 `task_data` 模式，100% 相容既有測試）：
     - 啟用 `GoogleSearch()` grounding（受 `blog_enable_search_grounding` 控制）減少缺數據扣分；
     - 任一篇達 `>= blog_min_send_score`（85 分）→ 送出 Telegram 審核卡並 **Short-circuit 立即結束**（不浪費多餘 Token）；
     - 若 `< 85` 分 → 存為 `draft` 並記錄 `(company_name, score, reasons)`，遞補下一家；
   - **全未通過閉環通知（Human Escalation）**：若試完所有候選仍無一篇達標，透過 `telegram_service.send_message(..., parse_mode="HTML")` 發送簡潔的閉環摘要（列出嘗試公司、分數、扣分原因、已存 `draft`），絕不靜默。
3. **檔案行數控制**：將候選清單建構與 Telegram 失敗總結格式化抽進 `blog_research_audit.py`（或 DRY helper），確保 `blog_generator.py` 維持 `<= 359L`（不觸發 `360L` 預警線）。

---

## 3. 物理驗證門禁（禁止虛假驗證）
1. `uv run --directory python ruff check && uv run --directory python mypy src/`
2. 新增／執行單元測試：
   - 候選 #1 未達 85 分 → 自動遞補候選 #2 達標並 short-circuit 停止
   - 所有候選皆未達 85 分 → 發送 Telegram HTML 閉環失敗摘要
   - `tests/services/test_blog_generator_keywords.py`、`tests/server/services/test_blog_quality_gate.py`、`tests/services/test_daily_market_report_strategy.py`、`tests/server/services/test_leads_patrol_and_triggers_batch4.py`、`tests/agents/workflow/test_phase_5_15_p2_a2a_and_telegram.py`
3. `uv run --directory python python ../scripts/preflight_telegram.py --dry-run`
4. `python/.venv/bin/python scripts/phase_audit.py --offline`（確認 0 monoliths、重複密度 `<= 4.5%`、0 硬編碼）。
