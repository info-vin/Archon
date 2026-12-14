# Phase 5.39: Hotspot Decomposition, Key Parity Audit, and Git Behavioral Health Gate

**Status**: Completed (2026-12-10)  
**Source**: 30-day `git log` behavioral forensics (`2026-11-10` ～ `2026-12-10`, 165 commits)

---

## 1. 背景與實證依據

透過 30 天 `git log` 行為分析，識別出 3 項須優先收斂的結構與營運風險：

1. **高熱點與高複雜度模組**：`python/src/server/services/system/telegram_lead_handlers.py` 為近 30 天第 3 大熱點（14 commits / 879 churn），目前達 **381 行**（`>360` 預警線），且 `handle_lead_callback_query()` 循環複雜度 **CC=36**，同時與 `sales_pitch.py` 存在 6 次時間耦合。
2. **`Phase_5.13` 金鑰輪換殘餘 401 風險**：[Phase_5.13_Security_Key_Rotation_and_Crawler_Hardening.md](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/Phase_5.13_Security_Key_Rotation_and_Crawler_Hardening.md#L48) 雖已結案（`...bcSQ`），但 2026-12-09 `make test-be` 執行 `test_audio_semantic_loop.py` 仍出現 `GEMINI_API_KEY` 401 `UNAUTHENTICATED`，顯示 `.env` 與雲端 `archon_settings` 可能存在新舊金鑰不同步。
3. **缺乏常態 Git 行為健康門禁**：[scripts/phase_audit.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/phase_audit.py) 目前僅含靜態檢查（Step 1～12），缺少對「30 天 `fix` 返工率（目標 `< 20%`，預警 `> 25%`）」與「高頻熱點交叉 `>360` 行」的自動化預警。

---

## 2. 實作項目 (Implementation Plan)

### Track A：拆解 `telegram_lead_handlers.py`（降 CC、不新增碎檔）
* **目標檔案**：`python/src/server/services/system/telegram_lead_handlers.py`
* **作法**：
  * 維持單檔內聚（不違反 `anti-fragmentation`，不產生 `<50L` 碎檔），將 `handle_lead_callback_query()` 的 3 個業務分支拆為獨立 private async helper：
    * `_handle_pitch_generation_action(...)`（`DAVID_PITCH` / `ALICE_PITCH`、官網解析、Swiss PNG 渲染與 fallback）
    * `_handle_mark_contacted_action(...)`（`MARK_CONTACTED` 狀態更新與 Swiss PDF 寄送）
    * `_handle_skip_archive_action(...)`（`SKIP_ARCHIVE`）
  * 保留既有模組內 `SalesPitchGenerator`、`telegram_service` 等 import 路徑，確保現有測試 mock 不受影響（不改 A 壞 B）。

### Track B：`Phase_5.13` 401 金鑰實證對帳（唯讀探針、不虛假結案）
* **作法**：
  * 撰寫唯讀一次性探針指令，比對 `.env` 與雲端 `archon_settings` 中 `GEMINI_API_KEY` / `GOOGLE_API_KEY` 的**末 4 碼**與最小 Gemini API 連線結果（嚴禁印出完整金鑰）。
  * 若發現 `.env` 或 DB 殘留失效舊鑰匙，明確回報差異位置供人工同步更新。

### Track C：於 `scripts/phase_audit.py` 新增 Step 13（Git Behavioral Health）
* **目標檔案**：`scripts/phase_audit.py`
* **作法**：
  * 新增常數 `GIT_LOOKBACK_DAYS = 14`、`GIT_FIX_RATIO_WARN = 0.25`、`GIT_FIX_RATIO_TARGET = 0.20`（無魔法數字，以 14 天 Change Bursts 捕捉新戰場早期脆性）。
  * 新增 `audit_git_behavioral_health()`（Step 13）：統計過去 14 天 commit 總數、`fix` 佔比，以及 Top 5 變動檔案（標註同時 `>360` 行的熱點）。
  * 若在無 `.git` 目錄環境執行時優雅退讓，不中斷整體稽核。

---

## 3. 驗收標準 (Acceptance Criteria)
* [x] `ruff check` 與 `mypy src/` 0 錯誤。
* [x] `pytest`（`test_telegram_lead_closed_loop.py`、`test_briefing_renderer.py`、`test_leads_patrol_and_triggers_batch4.py`）全數通過（31 passed）。
* [x] `python3 scripts/phase_audit.py --offline` 通過：`handle_lead_callback_query` 脫離高 CC（`>15`）榜單，且 Step 13 正常輸出 14 天 `fix` 率與熱點清單。
* [x] 完成 `.env` 與雲端 `archon_settings` 金鑰末 4 碼實證對帳回報（發現本機 `.env` `GEMINI_API_KEY` 為失效的 `...j0A5 (len=54)`，雲端 DB `GEMINI_API_KEY` 為有效的 `...Uj0A (len=53)`）。
