# Phase 6.3: Telegram 視覺層級與專業度升級（HTML 排版、空值隱藏、原地更新）

> **狀態**：規劃完成（**尚未動代碼，待核准後切新分支 `refactor/phase-6.3-telegram-ux` 執行**）
> **前置條件**：已完成 Phase 6.1（移除無效益 UI）與 Phase 6.2（拆開 Alice 業務雷達與 Bob 內容日報）
> **核心原則**：**不硬編碼、嚴守 SSOT / DRY、不造輪子、不改 A 壞 B、通過 `preflight_telegram.py --dry-run` HTML 子集驗證**

---

## 1. 升級範圍與已確認需求（4 大項目）

| 項目 | 目標檔案 | 具體改造內容（已對齊視覺對比） |
| :--- | :--- | :--- |
| **1. 潛客行動卡** | [telegram_lead_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_lead_handlers.py) | • 啟用 `parse_mode="HTML"`（搭配 `html.escape`），公司名與職稱用 `<b>`、分數／地點／軌道用 `<code>` 對齊。<br>• **空值自動隱藏**：`industry`、`employees`、`salary`、`contact_name` 為空或「未提供」時整段省略，不再印出雜訊。<br>• **保留指定按鈕**：保留 **`🌐 官網`**（有官網時顯示）與 **`📄 David 亮點`**（`ld_d`），並與 `🔗 104 職缺`、`✉️ Alice 提案`、`🕵️ 深度背調`、`✅ 已聯絡`、`🗑️ 略過` 整齊分排（`callback_data <= 64B`）。 |
| **2. 文章審核卡** | [telegram_blog_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_blog_handlers.py) | • 啟用 `parse_mode="HTML"`，核心論點（最多 3 點）改用 `<blockquote>` 縮排。<br>• **拿掉裸網址**：若成功建立 Telegraph `preview_url`，直接放在 `📖 閱讀全文` URL 按鈕；僅在 `preview_url` 為 `None` 時退回顯示 `📄 展開全文` callback 按鈕（避免重複入口）。 |
| **3. 商業雷達總覽** | [sales_radar_patrol.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/sales_radar_patrol.py) | • 改用 `parse_mode="HTML"`，精簡指引廢話與冗餘 Emoji，Top 3 名單與 ROI 成本數字用 `<code>` 對齊。 |
| **4. 原地更新（防洗版）** | [telegram_formatting.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_formatting.py)<br>& `telegram_*_handlers.py` | • 點擊 `✅ 核准發布`、`❌ 退回重寫`、`✅ 已聯絡`、`🗑️ 略過` 後，複用 `reply_callback_and_message` 原地更新原卡片狀態列並收起舊 Inline Keyboard，防止重複誤按。 |

---

## 2. SSOT / DRY 與防呆規範

1. **Telegram HTML 安全轉義（DRY）**：複用 `html.escape(..., quote=False)` 與 [telegram_formatting.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_formatting.py) 現有共用 helper，嚴禁各檔手寫重複 HTML 過濾邏輯。
2. **設定與常數 SSOT**：所有截斷長度 (`telegram_snippet_length`)、callback action (`TelegramLeadAction` / `TelegramBlogAction`) 全部從 `NotificationConfig` 與 StrEnum 讀取，不新增硬編碼常數。
3. **檔案行數紅線**：`telegram_lead_handlers.py`（目前 `343L`）與 `telegram_blog_handlers.py`（目前 `364L`）修改後不可膨脹超過 `360L` / `400L`（優先精簡冗餘文字組裝，必要時複用 `telegram_formatting.py`）。

---

## 3. 反向檢查與物理驗證門禁

1. **Telegram 專屬預演門禁（不可跳過）**：
   - `uv run --directory python python ../scripts/preflight_telegram.py --dry-run`（驗證所有 HTML 標籤符合 Telegram 子集、無未閉合標籤、`callback_data <= 64B`）。
2. **靜態與型別檢查**：
   - `uv run --directory python ruff check`
   - `uv run --directory python mypy src/`
3. **受影響單元測試全數實跑（含同步更新文字斷言）**：
   - `tests/services/test_blog_generator_keywords.py`
   - `tests/services/test_commercial_pipeline.py`
   - `tests/services/test_leads_outreach.py`
   - `tests/server/services/test_leads_patrol_and_triggers_batch4.py`
   - 所有 `tests/**/test_telegram*.py`
4. **系統稽核與 Code Review**：
   - `python/.venv/bin/python scripts/phase_audit.py --offline`（確認 0 monoliths、重複密度 `<= 4.5%`、0 測試弱化）。
   - 依 `.agents/skills/code-review/SKILL.md` 完成審查。
