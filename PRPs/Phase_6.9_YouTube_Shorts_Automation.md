# Phase 6.9: Bob B2B 行銷短片升級與 YouTube Shorts 全自動上片閉環

> **狀態**：已完成管線開發與私人 Shorts 實測（`d82df91a` + `8aaa5e1b`，雲端 SQL 已更新 `BOB_PROMO_VIDEO_SCRIPT`；依實證 ROI 策略維持 `PROMO_VIDEO_ENABLED=False` / `YOUTUBE_UPLOAD_ENABLED=False` 預設凍結）  
> **核心原則**：**先探針實測再接線、不硬接無效憑證、嚴守 SSOT / DRY、不造輪子、有真實 ROI 與失敗留存**

---

## 1. Git Log 與歷史現況盤點（實查，無猜測）

### 1.1 歷史演進（`git log` 實證）
1. **`b5f1cd38`（2026-12-03，Phase 5.34）**：
   - 新增 [promo_video_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/promo_video_service.py)（345 行），使用 Playwright 渲染 4 張 HTML 圖卡 + Gemini TTS + `ffmpeg` 合成 MP4，並於 `Dockerfile.server` 補齊 `ffmpeg`。
   - 新增 `BOB_PROMO_VIDEO_SCRIPT`（[pm_prompts.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/prompts/pm_prompts.py#L161-L177)）與 Telegram `bg_vid` 按需按鈕。
2. **`eabeb3be`（2026-12-09，Phase 5.38）**：
   - 導入 Choice B 三卡分工後，於 [settings.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/settings.py#L95) 新增 `promo_video_enabled = False`，**將 15 秒短片按鈕預設凍結**。
3. **磁碟與雲端留存實查**：
   - 系統本機與 Supabase Storage（`archon_documents`）目前留存的 Bob 行銷短片為 **`0` 支**（現行程式只在 `TemporaryDirectory` 暫存合成後直傳 Telegram，未留存）。
   - 專案既有 `7` 支影片（`recontextualization/assets/` 6 支遊戲轉場/Hero `.mp4` ＋ `enduser-ui-fe/test-results/` 1 支 `.webm`）皆非行銷影片。

### 1.2 為什麼現行 15 秒短片「不適合直接丟上 YouTube」？
實查 [pm_prompts.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/prompts/pm_prompts.py#L161-L177) 與 [settings.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/settings.py#L108-L120)：
1. **內容過淺（像廣告標語而非 B2B 顧問內容）**：
   - 現行設定寫死 `15.0` 秒、口播上限 **`60–75` 字**、固定 4 幕（`3.25s / 4.75s / 4.75s / 3.00s`），每幕標題限 `<= 14` 字。
   - 75 字只夠念兩句口號，完全塞不下 Bob 在 `BLOG_DRAFT_SYSTEM_PROMPT` 建立的 **PAS（Problem → Agitation → Solution）＋ Advisory Trade-off（何時不該導入）** 深度，無法建立高客單價 B2B 顧問信任感。
2. **碼率規格釐清（1080p 低碼率，非 4K）**：
   - 現行 `1080×1920`（9:16 直式、`30 fps`、`H.264 + yuv420p + AAC 128k + +faststart`）符合 YouTube Shorts 格式；但 `promo_video_maxrate = "1200k"`（`1.2 Mbps`，`crf=24`）是為了遷就 **Vercel Telegram Proxy 4.5 MB 上限**。
   - 後端直接打 YouTube Data API v3 不經過 Vercel Proxy，應拆成雙軌規格：**Telegram 輕量預覽（1200k）** vs **YouTube 高清版（1080×1920、4500k、`crf=19`）**，避免高對比文字在 YouTube 二次轉碼後模糊。

---

## 2. 真實 ROI 與成本數據分析（Supabase 實測）

以下數據全部取自雲端 Supabase `token_usage` 與 `blog_posts` 實查：

| 指標項目 | 實測數據 | 來源與說明 |
| --- | --- | --- |
| **歷史 `promo_video_script` 單次實測** | `1,337 tokens` / **`US$0.001646`**（約 NT$0.053） | `token_usage`（`2026-12-09`，`gemini-3.5-flash-lite`，`771 in / 566 out`） |
| **近期 `Voice_Brief_Script` 平均** | `565 tokens` / **`US$0.00044`** | 過去 30 天 12 筆實測合計 `6,779 tokens` / `US$0.005275` |
| **近期 `Librarian_TTS` 平均** | `1,156 tokens` / **`US$0.00042`** | 過去 30 天 13 筆實測合計 `15,033 tokens` / `US$0.005451` |
| **近期 `blog_posts` 產出與核准率** | 最近 30 筆共 **`17` 篇**（`published: 14`、`draft: 2`、`changes_requested: 1`） | 核准率 **`82.4%`**（`14 / 17`） |
| **升級為 40 秒深度 Shorts 預估單支成本** | **`US$0.003–0.005`**（約 **NT$0.10–0.16 / 支**） | 腳本擴充至 160–220 字（約 2,500–3,000 tokens）＋ 40 秒 TTS；以每月 14 篇估算，月增 API 成本僅 **~NT$2.2** |
| **YouTube Data API v3 配額成本** | 每次 `videos.insert` 消耗 **`1,600 units`** | 預設免費每日配額 `10,000 units`（每日上限約 6 支），對每日 1 篇的頻率餘裕充足 |

> **ROI 止血邊界**：只允許在 **`bg_ok`（文章分數 >= 85 且人工核准發布）** 後才產片與上傳 YouTube，**嚴禁**對未核准或低分草稿自動產片，確保 100% 算力只花在已驗證的 B2B 題材上。

---

## 3. Google OAuth 現況實測盤點（已實際測試）

1. **已安裝的 Python 套件（`python/.venv` 實測皆為 `True`）**：
   - `google-api-python-client>=2.196.0`（`googleapiclient`，已被 [gdrive_tools.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/mcp_server/features/google_drive/gdrive_tools.py) 使用）
   - `google-auth>=2.49.2`（`google.oauth2.credentials`）
   - `google_auth_oauthlib`（可直接用於本機一次性取得 `refresh_token`）
2. **既有憑證實測結果**：
   - `GOOGLE_DRIVE_CLIENT_ID`（len 72）、`GOOGLE_DRIVE_CLIENT_SECRET`（len 35）、`GOOGLE_DRIVE_REFRESH_TOKEN`（len 103）雖存在，但 **實測 `Credentials.refresh(Request())` 直接失敗**：
     `RefreshError: ('invalid_grant: Bad Request')`（舊 token 已過期／撤銷，且不具 YouTube scope）。
   - `YOUTUBE_CLIENT_ID`、`YOUTUBE_CLIENT_SECRET`、`YOUTUBE_REFRESH_TOKEN`：**目前全部缺失（`present=False`）**。
3. **必須納入設計的 YouTube API 外部限制**：
   - **7 天 Token 失效風險**：GCP OAuth Consent Screen 若停留在 `Testing` 模式，Refresh Token **每 7 天強制過期**；必須將 OAuth App 發布為 **In Production**（只開自己測試帳號或內部使用亦需注意此限制）。
   - **未過 Audit 鎖定私人影片**：未通過 Google YouTube API 審核的專案，透過 API 上傳的影片會被 YouTube **強制鎖為 `private`**（即使傳 `public` 也會被鎖）。因此系統預設應設為 `private`（可配置），上傳後回傳 **YouTube Studio 直達連結** 到 Telegram 供一鍵公開，待通過審核後再改設定為 `unlisted` / `public`。

---

## 4. 階段實作計畫

### Stage 0：OAuth 憑證與真網探針（阻塞前置，未通不寫後續程式）
1. **使用者端操作（GCP Console）**：
   - 啟用 **YouTube Data API v3**。
   - 建立 OAuth 2.0 Desktop/Web Client，並將 OAuth Consent Screen 切為 **In Production**（避免 7 天斷線）。
   - 取得 `YOUTUBE_CLIENT_ID`、`YOUTUBE_CLIENT_SECRET`。
2. **交付一次性授權工具（`scripts/youtube_oauth_setup.py`）**：
   - 複用已安裝的 `google_auth_oauthlib.flow.InstalledAppFlow`，申請 scope `https://www.googleapis.com/auth/youtube.upload` 與 `https://www.googleapis.com/auth/youtube.readonly`，印出 `YOUTUBE_REFRESH_TOKEN`。
3. **探針驗收**：
   - 寫入 `archon_settings` / `.env` 後，以探針呼叫 `youtube.channels().list(part="snippet", mine=True)` 實測回傳 **HTTP 200 與頻道名稱**，才進入 Stage 1。

### Stage 1：B2B 深度短片內容與雙軌畫質升級（SSOT / DRY）
1. **[settings.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/settings.py)**（`NotificationConfig`）：
   - 調整預設規格為 B2B Shorts 深度節奏：`promo_video_duration_sec` 支援 `40.0` 秒、5 幕節奏（Hook → 產業痛點 → 不作為代價 → 外圍架構＋適用邊界 → CTA）、`promo_video_max_tts_chars = 210`。
   - 新增 YouTube 專屬 SSOT 欄位：`youtube_upload_enabled: bool = False`、`youtube_privacy_status: str = "private"`、`youtube_video_maxrate: str = "4500k"`、`youtube_video_crf: int = 19`。
2. **[pm_prompts.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/prompts/pm_prompts.py)** + `migration/` SQL：
   - 升級 `BOB_PROMO_VIDEO_SCRIPT_PROMPT`：從 75 字空泛口號升級為 **160–210 字有理有據的 B2B 顧問口播（含具體瓶頸、營運代價、不換系統外圍解法、何時不該導入的 Trade-off）**，並同步輸出 YouTube 標題、SEO 描述（含文章連結與來源）及 `#Shorts` 標籤。
3. **[promo_video_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/promo_video_service.py)**：
   - 支援動態幕數與時長計算（DRY 共用既有 `BRIEFING_THEME_PALETTES` 與 Playwright 轉檔），並支援產出 **YouTube 高清版（4500k）** 與 **Telegram 輕量預覽版（1200k）**。

### Stage 2：YouTube 上傳服務與失敗留存備援
1. **新增 `python/src/server/services/system/youtube_upload_service.py`**：
   - 直接複用 `google.oauth2.credentials.Credentials` 與 `googleapiclient.discovery.build("youtube", "v3", ...)` + `MediaInMemoryUpload`（`resumable=True`），於執行緒池執行同步上傳避免阻塞事件迴圈。
   - 缺少憑證或 Refresh 失敗時 **Fail-Fast** 明確回報錯誤，絕不靜默吞錯或回傳假連結。
2. **Supabase Storage 留存備援**：
   - 產出的高清 MP4 同步上傳備份至 Supabase Storage `archon_documents/promo_videos/<post_id>.mp4`（避免 YouTube API 失敗時影片蒸發）。

### Stage 3：Telegram 閉環整合與驗收門禁
1. **[telegram_blog_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_blog_handlers.py)**：
   - 於 `bg_ok` 核准並產出對外 PDF 後，若 `promo_video_enabled=True`，自動（或提供 `🎬 產片並上 YouTube` 按鈕）執行產片＋上傳。
   - 成功後於 Telegram 回傳：輕量 MP4 預覽 ＋ **YouTube Shorts 連結** ＋ **YouTube Studio 編輯直達連結**（`https://studio.youtube.com/video/<id>/edit`）。
2. **驗收門禁**：
   - `ruff check`、`mypy src/` 0 errors
   - `pytest`（涵蓋 `promo_video_service` 40s 5 幕腳本、雙軌編碼參數、`youtube_upload_service` 憑證缺失 Fail-Fast 與 `bg_ok` 閉環）
   - `scripts/phase_audit.py --offline` Exit 0（不新增 `<50L` 碎檔、不突破 `400L` Monolith 紅線）
   - **真網實測**：實際產出 1 支完整 B2B 40 秒 MP4 並成功上傳至測試頻道（驗證 `video_id` 與 Studio 連結可開）。
