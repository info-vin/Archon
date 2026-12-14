# Phase 5.38: Executive Briefing Architecture (Internal BMC, External SCQA & Industry Note) + ROI Radar

**Status**: Completed (2026-12-09)  
**Scope**: Choice B 三卡定位落地、商業雷達 Token 數量與成本 ROI、深度背調時程、15s 行銷短片 SSOT 凍結

---

## 1. 背景與核心決策（Choice B）

針對既有簡報圖卡「對內不夠決策導向、對外不夠專業、Swiss 欄位解析錯位、雷達缺乏 ROI 指標」問題，確立三卡明確分工：

1. **商業雷達總覽（Telegram 每日推播）**：底部附帶實測篩選漏斗、Token 數量、USD/NT\$ 成本與單家獲客成本（CPL）。
2. **內部商業模式圖（`BriefingTheme.BMC` 九宮格）**：用於 Bob 每日文章送審（`【Bob 每日文章待審核】`）之內部決策配圖，協助主管於 10 秒內對齊目標客群（CS）、價值主張（VP）、交付活動/資源（KA/KR/KP）、實測成本（Cost）與變現路徑（Revenue）。
3. **對外雜誌產業快報（`BriefingTheme.EDITORIAL`）**：用於文章核准後（`bg_ok`）產出外部可轉發之 PDF / LinkedIn 封面；移除內部編輯字樣，改採「趨勢金句 + 01 產業訊號 + 02 解法架構 + 決策者建議」。
4. **對外 1-on-1 顧問簡報卡（`BriefingTheme.SWISS`）**：用於 `Alice 顧問結論` / `David As-To-Be`；採用深藍 Hero Action Title + SCQA（S 現況 / C 紅標衝突）+ MECE 三欄（不作為代價 → 14–30 天導入時程 → 20 分鐘對焦提問）+ 右下 CTA 按鈕，並修復語意分段解析。
5. **深度背調時程**：`🕵️ 深度背調` 與 `📄 David 求職亮點` 工單強制包含分階段時程與驗收指標。
6. **15s 行銷短片凍結**：於 `NotificationConfig` 新增 `promo_video_enabled`（預設 `False`），核准後僅寄出對外產業快報 PDF，不附帶短片生成按鈕。

---

## 2. SSOT 與 DRY 設計原則

* **Zero Hardcoding**：匯率（`usd_to_twd_rate=32.0`）、PoC/MVP 時程標籤（`poc_days_label="14 天"`、`mvp_days_label="30 天"`）與短片開關（`promo_video_enabled=False`）全部集中於 `python/src/server/schemas/settings.py`（`NotificationConfig`）。
* **Backward-Compatible TypedDict**：`BriefingDeckPayload` 新增欄位皆標註 `NotRequired`，確保既有單元測試與呼叫端無痛相容。
* **Real Verification**：須通過 `ruff`、`mypy`、`pytest`（含真實 Playwright PNG/PDF 渲染）與 `scripts/preflight_telegram.py --dry-run`。
