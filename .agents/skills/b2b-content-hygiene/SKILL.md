---
name: b2b-content-hygiene
description: Telegram 渲染預演與 B2B 內容品質門禁技能。在修改 `telegram_*_handlers.py`、`telegram_formatting.py`、`briefing_payloads.py`、`briefing_renderer.py`、`sales_pitch.py`、`blog_generator.py`、`guardrail_service.py` 或行銷 Prompt 後必須執行，確保不改 A 壞 B 且無虛假驗證。
---

# B2B Content Hygiene & Telegram Preflight Skill

## 何時觸發
- 修改任何 Telegram 訊息格式、Inline 按鈕、`sendPhoto` / `sendDocument` / `sendVideo`、`BriefingRenderer` 圖卡或 `SalesPitchGenerator` / `BlogGenerator` Prompt。

## 三層實證預演指令

### L1：決定性 Dry-Run（每次修改必跑，0 Token、0 正式發送）
```bash
cd python && .venv/bin/python ../scripts/preflight_telegram.py --dry-run
```
- 驗證項目：
  1. `html.parser` 檢查 Telegram HTML 合法標籤子集與閉合堆疊，且無殘留 `**` / `###` / `___`。
  2. 分段上限 `<= NotificationConfig().telegram_max_message_chars`（`4096`）與按鈕 `callback_data <= 64` bytes。
  3. `send_task_completion_notification` 去重閉環與真實 Playwright PNG (`\x89PNG`) / PDF (`%PDF-`) 生成。

### L2：單樣本實測 LLM + 決定性門禁（修改 Prompt 後執行）
```bash
cd python && .venv/bin/python ../scripts/preflight_telegram.py --live-llm
```
- 真實呼叫 1 次 `SalesPitchGenerator`，並由 `GuardrailService.find_b2b_quality_issues` 檢查紅旗詞、未佐證 `%` 與字數上限。

### L3：隔離 Staging 群組實機驗證（發送至 `TELEGRAM_STAGING_CHAT_ID`）
```bash
cd python && .venv/bin/python ../scripts/preflight_telegram.py --staging
```
- 嚴禁硬編碼正式 `chat_id`；未設定 `TELEGRAM_STAGING_CHAT_ID` 時必須 Fail-Fast 拒絕發送。
