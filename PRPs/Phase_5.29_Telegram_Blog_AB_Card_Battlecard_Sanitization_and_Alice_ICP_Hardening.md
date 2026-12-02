# Phase 5.29: Telegram Blog A+B 混合審批卡、商業雷達去污與 Alice 地區/ICP 硬化

> **狀態**：已完成（本機品質門禁與雲端 Supabase SQL／Telegraph 實測皆已通過）
> **目標分支**：`dev/twins`
> **核心原則**：嚴守 SSOT、DRY、不造輪子、不硬編碼、不改 A 漏 B、拒絕虛假開發與驗證。

---

## 背景與實測問題摘要（全數源自 2026-12-02 雲端 Supabase、HF Space 日誌、`git log` 與網路實查）

1. **Blog 審批卡片無法決策＋內部詞幻覺＋受眾錯置**：
   - 2026-12-02 `blog_posts`（`bc96084c`）透過 `telegram_lead_handlers.build_blog_card_payload` 送進 Telegram 時，僅顯示標題＋180 字摘要＋`✅ 核准發布` / `❌ 退回修改` 2 顆按鈕，缺乏文章全文、核心論點、預覽連結、`ai_score` 與來源資訊，審核者無從判斷。
   - 正文內容出現嚴重幻覺，將系統後端 `gemini-decision-1` 標籤寫成「*以『省權實業』及『怡和國際能源』為首…急需像 **Decisions API** 這類強大的決策系統*」；同時雲端 `archon_prompts.LEADS_PATROL_PROMPT` 明文指示產出「求職建議（Career Advice）／DM 履歷」，導致受眾與 B2B 商業立場完全錯置。
2. **商業雷達戰鬥簡報污染＋硬編碼模板**：
   - `job_board_service.py` 第 275 行將 `[A類 | 信心 XX%] Decisions API (...)` 內部評分標籤直接拼入 `leads.identified_need`。
   - 雲端 `archon_prompts.ALICE_INFER_NEED` 未鎖定 B2B 顧問視角，輸出混入「*你好！我是你的銷售助理…幫助你在應徵時／面試加分撇步*」。
   - `leads_patrol.py` 的 `generate_lead_outreach_draft` 又以硬編碼範本直接擷取 `identified_need[:120]`，使今日 `archon_tasks`（`a6f6cce3`）產出的破冰信完全無法推給客戶。
3. **Alice 地區與 ICP C 類漏網**：
   - `git log` `fdc90ddb` 已在 `CrawlerJobConfig` 為 David 定義 `DAVID_ALLOWED_REGIONS`（台北市／臺北市，排除內湖）與遠端規則，但 `lead_evaluator.py` 的 `classify_dual_track` 漏套於 `alice_eligible`（僅判斷 `category in ("A", "B")`），且 `job104_client.py` 搜尋參數未帶 104 `area` 地區代碼，導致彰化線西（省權實業，`55166d78`）、高雄新興（怡和國際能源，`17cf6e98`）、新北新莊（優達科技，`c77c420f`）全進 Alice 軌並推入 Telegram。
   - `ALICE_LEAD_ICP_CRITERIA`（`8cfbea68`）亦未明文排除：內部 MIS / IT Helpdesk / 既有 ERP（鼎新）維運與資安稽核職缺、基層行銷美工／電商 N8N／ComfyUI 圖文操作員職缺、以及自身已有強研發團隊之高階硬體／網通大廠。

---

## 實作拆解 (Track A–C)

### Track A：Blog 審批卡片（A+B 混合版）＋ 紅旗檢查複用 `GuardrailService`
- **不造輪子，直接複用現有元件與 SSOT**：
  1. **複用 `GuardrailService` 進行紅旗衛生檢查**：擴充既有的 `GuardrailService`（`python/src/server/services/guardrail_service.py`）新增紅旗詞檢查 helper，讀取 SSOT `NotificationConfig.blog_forbidden_terms`（預設 `"Decisions API,A類,B類,C類,信心,求職,應徵,面試,履歷"`），不再另造新衛生檢查服務。
  2. **複用 `NetworkConfig.frontend_url` 與 `telegram_service.split_message_chunks`**：
     - `[📖 後台編輯 ↗]` 按鈕連結讀取 SSOT `NetworkConfig.frontend_url`（`FRONTEND_URL`）組合 `{frontend_url}/brand`（零硬編碼 URL）。
     - `[📄 展開全文 (TG內)]` 新增 `TelegramBlogAction.EXPAND = "bg_exp"` callback，由 `blog_posts` 讀取正文並複用 `telegram_service.split_message_chunks` 分頁補發。
  3. **Telegraph Instant View 預覽與安全邊界**：
     - 於 `NotificationConfig`（`python/src/server/schemas/settings.py`）集中定義 `telegraph_api_url` 與 `telegraph_access_token`（SSOT）。
     - 僅在紅旗檢查為 **0 項**時呼叫 Telegraph 建立預覽頁（`disable_web_page_preview=False` 觸發 Telegram Instant View）；若 Telegraph 連線失敗或逾時則自動降級送出卡片，保留「TG 內展開全文」與「後台編輯」雙保險，絕不阻塞審批。
     - 於 `enduser-ui-fe/api/telegram.js` 補齊轉發 `disable_web_page_preview`，避免 Vercel Proxy 過濾該欄位影響 Instant View 展開。
  4. **Prompt 同步（防改 A 漏 B）**：同步更新 `python/src/server/prompts/__init__.py` 與 SQL migration 中的 `LEADS_PATROL_PROMPT`、`BLOG_DRAFT`，鎖定 **B2B 企業決策者／技術主管**受眾、禁用求職／履歷建議語氣，並要求 JSON 結構化輸出 `key_points`（3 條核心論點）與 `used_references`。
- **卡片呈現結構（A+B 混合版）**：
  - 顯示：標題、受眾、`ai_score`、字數、紅旗檢查結果、3 條核心論點、引用來源、Telegraph Instant View 預覽連結。
  - 按鈕列：`[📄 展開全文 (TG內)]` | `[📖 後台編輯 ↗]`，下方為 `[✅ 核准發布]` | `[❌ 退回重寫]`。
- **修改檔案**：
  - `python/src/server/schemas/settings.py`
  - `python/src/server/prompts/__init__.py`
  - `python/src/server/services/guardrail_service.py`
  - `python/src/server/services/marketing/blog_generator.py`
  - `python/src/server/services/system/telegram_lead_handlers.py`
  - `python/src/server/services/system/telegram_bot_gateway.py`
  - `enduser-ui-fe/api/telegram.js`
  - `migration/2026_02_settings_consolidated.sql`
  - `migration/20261202_align_lead_icp_and_blog_prompts.sql`

---

### Track B：商業雷達去污與複用 `SalesPitchGenerator`（拔除硬編碼模板）
- **根源去污（非正則補丁）**：
  1. 更新 `ALICE_INFER_NEED`（Python SSOT + SQL migration）：鎖定 **B2B 顧問提案視角**，禁止「你好！我是你的銷售助理／應徵／面試加分」語氣，精煉輸出「企業業務背景／核心技術棧／系統整合外包痛點」。
  2. 修正 `python/src/server/services/job_board_service.py` 第 274–276 行：不再將 `[A類 | 信心 XX%] Decisions API (...)` 內部除錯前綴拼入 `leads.identified_need`（分類結果與理由維持完整寫入 `archon_logs` G1/G4 與 `enrichment_score`）。
- **DRY 複用（拔除硬編碼模板）**：
  - 刪除 `python/src/server/services/scheduler/jobs/leads_patrol.py` 中硬編碼範本 `generate_lead_outreach_draft`，直接複用既有的 `SalesPitchGenerator.generate_pitch()`（走 SSOT `SALES_PITCH` / `DUAL_TRACK_PITCH`），確保戰鬥簡報與破冰信對齊企業真實業務與職缺脈絡。
- **修改檔案**：
  - `python/src/server/prompts/__init__.py`
  - `python/src/server/services/job_board_service.py`
  - `python/src/server/services/scheduler/jobs/leads_patrol.py`
  - `migration/20261202_align_lead_icp_and_blog_prompts.sql`

---

### Track C：Alice 地區紅線 ＋ C 類排除 ＋ 104 `area` SSOT ＋ 潛客卡片資訊補齊
- **SSOT 與 DRY（雙入口統一覆蓋定時爬蟲與 `/internal/leads/ingest`）**：
  1. 於 `CrawlerJobConfig`（`python/src/server/schemas/settings.py`）新增：
     - `crawler_104_area_codes`（alias `CRAWLER_104_AREA_CODES`，對應 104 地區代碼，防止全台掃描耗盡配額）
     - `alice_allowed_regions`（alias `ALICE_ALLOWED_REGIONS`）
     - `alice_excluded_regions`（alias `ALICE_EXCLUDED_REGIONS`）
  2. 於 `python/src/server/services/crawling/clients/job104_client.py` 讀取 `crawler_104_area_codes` 並帶入 `params["area"]`。
  3. 於 `python/src/server/services/crawling/lead_evaluator.py` 抽取單一共用地區檢核 helper `_is_region_eligible(location, is_remote, allowed, excluded)`，同時服務 David 與 Alice（遠端職缺兩軌放行；非服務區且非遠端直接判 `rejected`）。透過 `JobBoardService.identify_leads_and_save` 同步覆蓋定時爬蟲與 `/internal/leads/ingest`。
- **ICP C 類排除收斂**：
  - 更新 `ALICE_LEAD_ICP_CRITERIA` 與 `ALICE_LEAD_JUDGE`（Python SSOT + SQL migration），在 C 類明文排除：
    1. 內部 MIS / IT Helpdesk / 既有 ERP（如鼎新）維運與資安稽核職缺
    2. 基層行銷美工／電商 N8N／ComfyUI 圖文操作員職缺
    3. 自身已有強研發團隊之高階硬體／網通大廠
- **潛客互動卡片升級**：
  - `build_lead_card_payload`（`telegram_lead_handlers.py`）補上 `enrichment_score`（AI 評分）與一句話顧問切入點摘要，避免卡片資訊過少。
- **修改檔案**：
  - `python/src/server/schemas/settings.py`
  - `python/src/server/services/crawling/clients/job104_client.py`
  - `python/src/server/services/crawling/lead_evaluator.py`
  - `python/src/server/prompts/__init__.py`
  - `python/src/server/services/system/telegram_lead_handlers.py`
  - `migration/2026_02_settings_consolidated.sql`
  - `migration/20261202_align_lead_icp_and_blog_prompts.sql`

---

## 已確認決策（2026-12-02 Vincent 核准）
- `alice_allowed_regions` 預設為雙北（`台北市,臺北市,新北市`），`alice_excluded_regions` 預設為空字串；對應 `crawler_104_area_codes` 預設為 `6001001000,6001002000`（台北市、新北市）。

---

## 品質門禁與驗證清單（實作完成後執行，拒絕虛假開發與驗證）
- [x] `cd python && .venv/bin/ruff check src/ tests/`（0 errors）
- [x] `cd python && .venv/bin/mypy src`（0 errors）
- [x] `python3 scripts/phase_audit.py --offline`（0 monoliths）
- [x] `pytest` 覆蓋並通過（91 passed, 0 skipped）：
  - `test_job_board_service.py`（Alice 地區拒絕彰化／高雄、雙北放行、遠端放行、C 類排除、`identified_need` 不含內部前綴、104 `area` 參數帶入）
  - `test_blog_generator_keywords.py`（紅旗檢查複用 `GuardrailService`、A+B 混合審批卡、`bg_exp` 展開全文、Telegraph 失敗降級）
  - `test_leads_outreach.py` & `test_leads_patrol_and_triggers_batch4.py`（複用 `SalesPitchGenerator`、無硬編碼破冰信模板）
- [x] 雲端執行 `migration/2026_02_settings_consolidated.sql` 與 `migration/20261202_align_lead_icp_and_blog_prompts.sql` 並完成實體對帳（2026-12-02 實查：`schema_migrations`、6 項新 settings、`TELEGRAPH_ACCESS_TOKEN` + Instant View 預覽頁與 4 支新版 `archon_prompts` 全數生效）
