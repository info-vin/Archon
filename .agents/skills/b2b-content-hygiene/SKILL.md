---
name: b2b-content-hygiene
description: Telegram 訊息、按鈕、附件、簡報排版、B2B 文案、提示詞與內容護欄變更的分層預演和驗收。
---

# 內容與投遞分層驗證

從實際改動找出產生器、GuardrailService、格式化、分段、附件、按鈕和收件端。檢查相同內容在 Telegram、簡報、銷售信或文章的所有相關輸出。沿用原案例 ID，分開記錄生成、渲染、傳送結果。

## 本機預演

```bash
(cd python && .venv/bin/python ../scripts/preflight_telegram.py --dry-run)
```

依腳本實際覆蓋檢查 HTML 標籤閉合、跳脫、Markdown 殘留、段長設定、callback_data 的 64 bytes 上限、重複通知及 PNG／PDF 內容。另查變更路徑的長文、多語字元、缺圖、空內容與部分失敗。缺 Playwright 時列明未驗。數字、百分比與商業承諾須有來源，不得用範例填補正式資料。

## 有外部副作用的驗證

- 提示詞或護欄改動需評估實際生成品質。已授權模型用量時，以上述命令換用 `--live-llm`，用單樣本核對 SalesPitchGenerator 和 GuardrailService.find_b2b_quality_issues。若改到其他產生器須另驗該路徑。單次樣本不能證明全部輸出。
- 僅在明確授權發送時使用 `--staging`。先核實 TELEGRAM_STAGING_CHAT_ID 是隔離收件端，缺值或指向正式端就停止。禁止硬編碼、回退正式群或在回報曝光 ID。逐項核對文字、圖片和文件回執，部分失敗不得盲目整批重送。
- 按 [audit-qa](../audit-qa/SKILL.md) 回填本次執行層級與未驗原因，限去敏證據。
