# Phase 6.8: Telegram 零洗頻互動與語音體驗優化（SSOT / DRY）

> **狀態**：已完成並上線（`d366884f` + `8aaa5e1b`；`telegram_blog_handlers.py` 已瘦身至 `345L`）
> **核心原則**：**依 30 天實測 ROI 排優先序、嚴守 SSOT / DRY、不造輪子、不改 A 壞 B**

---

## 1. 真實 ROI 數據分析（Supabase 30 天實測 ＋ 代碼盤點）

- **30 天實際任務量（`2026-11-16` ~ `2026-12-16`）**：總計 **`167`** 筆（扣除 Phase 5.42 已停用之舊工程稽核後，核心業務任務為 **`79`** 筆／月）：
  - `[Daily]` 日報：`31` 次（含文字＋中英雙語音 ＝ 約 **`93` 則**推播，其中語音 **`62` 則**）
  - `[Weekly]` 週報：`9` 次
  - `[Sales Follow-up]` 商業雷達：`14` 次（對應 30 天 **`106`** 筆新潛客互動卡）
  - `Daily Market Intelligence` / `blog_posts`：`14` 次任務／**`11`** 篇文章審核卡
  - `[Telegram]` 手動指令／深度背調：`11` 次
- **代碼接觸面實測**：
  - `reply_callback_and_message` 全系統共 **`5`** 處呼叫點（[telegram_lead_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_lead_handlers.py) `3` 處、[telegram_blog_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_blog_handlers.py) `1` 處、[telegram_bot_gateway.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_bot_gateway.py) `1` 處）。
  - 熱點檔案行數：`telegram_blog_handlers.py`（`366L`）與 `telegram_lead_handlers.py`（`364L`）皆略高於 `360L` 預警線；[telegram_formatting.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_formatting.py) 為 `239L`。

| 候選項目 | 實作成本 | 30 天實測 ROI 效益 | 決策 |
| :--- | :--- | :--- | :--- |
| **1. 語音 `duration`/`title` ＋ 1 行摘要** | 極低（0 新增 Token，改 `send_audio` 與 `report_enrichment_service.py`） | 修正每月 **`62` 則**語音顯示 `00:00` 缺陷，佔比最高。 | ✅ **納入 Phase 6.8** |
| **2. 原地狀態印記（Edit-in-Place）** | 低（集中改 `telegram_formatting.py`，統一 5 處呼叫點） | 覆蓋每月 `106` 筆潛客與 `11` 篇文章審批互動（`-50%` 互動洗頻）。 | ✅ **納入 Phase 6.8** |
| **4. 共用格式化收斂（`< 360L`）** | 極低（搬移共用邏輯進 `telegram_formatting.py`） | 讓 `telegram_blog_handlers.py` 與 `telegram_lead_handlers.py` 脫離 `>360L` 預警榜。 | ✅ **納入 Phase 6.8** |
| **`setMessageReaction`（指令點 👀）** | 極低（1 支 fail-open helper） | 收到 `/task` 或指令時零洗頻確認，省掉過渡文字訊息。 | ✅ **納入 Phase 6.8** |
| **`Forum Topics` 分主題** | 高（需 `@BotFather` 手動設定＋多組 `thread_id` 設定＋Proxy 相容） | 扣除已停用稽核後，核心推播日均約 **`4.5` 則**；分 4 個頻道反而容易漏看每月僅 `11` 篇的待審文章（**ROI 負向**，待日均破 `30` 則再啟用）。 | ❌ **暫不納入（YAGNI）** |

---

## 2. 實作項目明細（核准後執行）
1. **語音速報真實中繼資料＋1 行摘要**：
   - 計算音檔實際秒數（WAV/MP3/OGG header 或位元率安全推算）傳入 `TelegramService.send_audio(..., duration=..., title=..., performer="Archon")`，並於 caption 附上 **1 行** `<blockquote>` 核心結論（由報告首段擷取）。
2. **原地狀態印記 + 共用收斂（[telegram_formatting.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_formatting.py)）**：
   - 新增 `stamp_callback_message(...)` 共用 helper（先 `answerCallbackQuery`，再用 `editMessageCaption` / `editMessageText` 在原卡底部加上狀態印記並清空按鈕，失敗時安全退回既有訊息）。
   - 將 `telegram_blog_handlers.py`（`366L`）與 `telegram_lead_handlers.py`（`364L`）的重複邏輯收斂至 `telegram_formatting.py`，兩檔皆壓低至 `<= 350L`。
3. **`setMessageReaction` 零洗頻確認**：
   - 於 `telegram_command_handlers.py` 收到有效指令時，以 fail-open 方式呼叫 `setMessageReaction` 點上 `👀`（若環境不支援則靜默略過，不影響主流程）。

---

## 3. 驗證門禁
1. `uv run --directory python ruff check src/ tests/ && uv run --directory python mypy src/`
2. `uv run --directory python python ../scripts/tia_tests.py --run`
3. `uv run --directory python python ../scripts/preflight_telegram.py --dry-run`
4. `make phase-audit` Exit 0（確認無 `>360L` 新增熱點、`0` 硬編碼）。
