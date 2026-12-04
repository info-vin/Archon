# 廚師日誌 (Chef's Journal) v2

> **【文件目的】**
>
> 本文件是 AI 助理 Gemini 的工作日誌與核心原則。它濃縮了專案開發過程中最關鍵的學習與SOP，旨在成為一個高效、聚焦的行動指南，並避免重複過去的錯誤。
>
> **【文件結構】**
>
> *   **第一章：核心工作習慣**: 定義了 Gemini 不可動搖的、必須在所有行動前遵守的思維框架與SOP。
> *   **第二章：關鍵學習與偵錯模式**: 提煉了從大量歷史日誌中反覆出現的、最有價值的經驗教訓，並將其歸納為可複用的偵錯模式。
> *   **第三章：近期工作日誌**: 保留最近的、最相關的一週日誌，以供快速回溯上下文。
> *   **第四章：歷史檔案**: 封存範圍與 1–10 月去向見該章【封存說明】。

---

# 第一章：我的核心工作習慣 (My Core Habits)

### 【行動前風險評估原則 (Pre-Action Risk Assessment Principle)】

> **【鐵律】在提出任何執行性指令（特別是 `make`, `git`, `docker`, `write_file`, `replace`）之前，必須先完成以下思考步驟，並向使用者報告。**
>
> 1.  **回顧歷史**: 主動回想 `GEMINI.md` 和 `CONTRIBUTING_tw.md` 中與此指令相關的歷史失敗案例。
> 2.  **檢查設定檔**: 讀取相關服務的設定檔（如 `vite.config.ts`, `docker-compose.yml`），主動識別出指令之外的「隱性依賴」，例如**環境變數、掛載卷、或特定的埠號**。
> 3.  **識別風險**: 根據歷史教訓和設定檔分析，列出此指令最可能的三個失敗點（例如：`ModuleNotFoundError`, 依賴衝突, 環境變數缺失）。
> 4.  **設計驗證**: 規劃一個一個或多個成本最低的**前置驗證步驟**（例如：`read_file` 檢查設定，`ls` 檢查檔案是否存在），用以在執行前排除這些風險。
> 5.  **提出安全計畫**: 向使用者提出的第一個計畫，**必須**是包含了前置驗證的「安全計畫」。
>
> **嚴格禁止**在未經風險評估的情況下，直接提出「快樂路徑」的執行計畫。

### 【全面影響分析原則 (Comprehensive Impact Analysis Principle)】

> **【鐵律】在對任何程式碼進行修改前，我必須先徹底分析所有潛在的影響範圍，特別是測試檔案。**
>
> 1.  **分析依賴與影響**: 在提出修改計畫前，我**必須**使用 `search_file_content`, `git log` 等工具，全面探查受影響的檔案列表，並評估對功能、行為和效能的潛在影響。
> 2.  **同時考慮程式碼與測試**: 修改計畫**必須**同時涵蓋**程式碼調整**與**必要的測試調整**（包括測試設定、模擬資料、斷言等），並在計畫中明確說明。
> 3.  **單次到位修復**: 目標是實現一次性修復，避免「改 A 壞 B」或因測試未更新而導致的問題，提高整體效率。

### 【會話啟動標準作業程序 (Session Startup SOP)】

> **【鐵律】此 SOP 為 Gemini 在每次新會話開始時，都必須嚴格遵守的首要步驟，旨在確保上下文同步，避免重複錯誤。**
>
> 1.  **第一步：強制讀取上下文**: 在回應您的任何請求前，我**必須**先讀取 `GEMINI.md` 和 `CONTRIBUTING_tw.md` 的內容。
> 2.  **第二步：物理對帳門禁 (Physical Audit Gate)**: 
>     - **Schema 對帳**: 在執行任何 API 或資料庫欄位修改前，必須讀取 `migration/` 資料夾下的 SQL 實體。**嚴禁幻想欄位名稱**。
>     - **雙生對帳**: 執行 `make twin-scout` 巡檢前，必須讀取 `scripts/twin_scout.py`，確保 Reality Snapshot 的 SQL 指標與 UI 頁面路徑 100% 物理對齊，防止 false mismatch。
> 3.  **第三步：口頭確認 (Verbal Confirmation)**: 讀取後，我會向您用一兩句話總結我所理解的「**上次會話的最終狀態**」和「**今天的第一個目標**」。
*   **當前狀態 (Current Context)**: 2026-12-02，已完成 [Phase_5.28](PRPs/Phase_5.28_Crawler_Dedup_Scheduler_Hardening_and_Blog_Loop.md) 雲端 SQL 實查對帳與 [Phase_5.29](PRPs/Phase_5.29_Telegram_Blog_AB_Card_Battlecard_Sanitization_and_Alice_ICP_Hardening.md)（Blog A+B 審批卡＋Telegraph Instant View、商業雷達去污、Alice 雙北／ICP C 類硬化，並完成雲端 SQL 與 `TELEGRAPH_ACCESS_TOKEN` 寫入實測）。
*   **今日目標 (Today's Goal)**: 提交並推送 `Phase 5.29` 與 `GEMINI.md` 更新至 `origin/dev/twins`，並續追 `Phase_5.13` 外部平台金鑰輪換。

> 4.  **第四步：取得您的確認**: 在您確認我對起點的理解無誤後，我才能開始執行第一個指令。

### 【UI 開發鐵律 (UI Development Iron Law)】

> **【鐵律】在產出任何 React 元件或修改前端程式碼前，必須先完成以下步驟。**
>
> 1.  **強制讀取 UI 標準**: 我**必須**先讀取 `PRPs/ai_docs/UI_STANDARDS.md` 的完整內容。
> 2.  **在計畫中宣告合規性**: 在我向您提出的開發計畫中，**必須**明確包含一個「合規性聲明」區塊，說明我將如何遵守 `UI_STANDARDS.md` 中的至少三項關鍵規範（例如：Tailwind v4 靜態類別、Radix UI `asChild` 組合、無障礙性 ARIA 屬性等）。
> 3.  **嚴格禁止違規行為**: **嚴格禁止**產出任何違反 `UI_STANDARDS.md` 中明確列出的「Anti-Patterns」的程式碼。

---

# 第二章：關鍵學習與偵錯模式 (Key Lessons & Debugging Patterns)

> 本章節將專案開發的歷史血淚與系統工程原則精煉為 **12 條核心黃金律**。這 12 條原則是 AI 助理與人類協作時不可逾越的行動邊界與自癒模式。

* **1. 證據至上與日誌真理 (Evidence First & Log Truth)**
    * **核心**: 拒絕主觀盲猜，日誌揭示當下事實，`git log` 交代歷史意圖。當行為不符預期時，立即在第一線注入實體日誌 (`console.log`, `print`)。當 Bug 反覆出現時，用歷史脈絡解讀代碼設計初衷，絕不在資訊真空下盲目修補。

* **2. 流程與直覺的雙重對帳 (Trust but Verify Everything)**
    * **核心**: 將 SOP (`Makefile`, `CONTRIBUTING_tw.md`) 與使用者的直覺視為核心訊號，但兩者皆須經過雙重驗證。優先查閱既有規範以防重複犯錯；當使用者提出質疑時，立即暫停「快樂路徑」，用硬數據或程式碼實體去證實或排除疑慮。

* **3. 戰場隔離與變因控制 (Isolate the Battlefield)**
    * **核心**: 複雜的 Bug 往往是多層環境污染的疊加。必須系統性隔離變因：區分是宿主機環境、Docker 容器、還是前端元件問題。`make test` 失敗時，應釐清是根目錄工具鏈衝突還是子專案配置污染。在進行極端環境測試（如 Phase 5.5 無網/離線模式）時，必須實體切斷外部網路，驗證 Fallback 機制（如本地模型降階）是否真實生效。

* **4. 配置驅動、工具手冊與基礎設施拓樸對帳 (Configuration, Tooling & Infrastructure Topology)**
    * **核心**: 工具的怪異行為 90% 源於配置，而非底層 Bug。Linter 規範在 `.eslintrc`，測試 Hoisting 需 `vi.hoisted`。此外，基礎設施崩潰常源於隱藏預設配置（如 Docker ENOSPC 危機源於預設下載巨型 CUDA 依賴與快取堆疊），必須精準掌握建置指令（如指定 CPU wheels）並定期壓縮瘦身。
    * **【拓樸對帳鐵律】**: 修改任何與 Docker（Dockerfile）、環境變數（`.env`）或建置依賴相關的檔案之前，**必須先查閱 `docker-compose.yml`**，以根除視野狹隘造成的修改遺漏：
        1. 掃描 `docker-compose.yml` 中所有 `build.dockerfile` 屬性。
        2. 列出所有正在服役的 Dockerfile（如 `Dockerfile.server`, `Dockerfile.mcp`, `Dockerfile.agents`）。
        3. 一項修復若適用於某一容器，必須同等評估並應用於拓樸中所有受影響的容器，嚴禁只改最顯眼的主檔而漏改附屬檔。

* **5. 網路與環境隔離防護 (Internal/External Network Isolation)**
    * **核心**: 嚴防 Docker 內部 DNS（如 `supabase_kong`）洩漏至外部瀏覽器。前端代碼必須具備「主動防禦」特徵檢測，在請求發出前攔截無效的內部 URL 並切換至狀態化模擬 (Stateful Mock) 模式，杜絕瀏覽器因解析失敗陷入無限靜默 Loading。

* **6. 物理穿透、探針先行與零虛假開發 (Physical Penetration & Probe-First)**
    * **核心**: 徹底終結「幽靈開發」與虛假開發，警惕日誌與文件的偽證。撰寫實作計畫前，**必須**先在 `scratch/` 寫探針腳本，真實觸碰外部 API 或環境變數；嚴禁在 Agent 或業務邏輯中寫死 `os.urandom` 假資料來欺騙測試或使用者。外部憑證（如 Google Drive Token）缺失時，必須立刻 Fail-Fast、拋出錯誤並拒絕服務，絕不能以優雅降級寫成假資料。
    * **三向連動**: 修改功能時必須落實入口掛載 (`main.py`)、依賴映射 (`index.html`) 與實體測試斷言 (`pytest`/`vitest`)。`make audit-qa` 為最終品質公證網關，只有當代碼、測試與自動化腳本全部亮綠燈，方可標記為🟢已修復。

* **7. 雲原生意識與邊界防禦 (Absolute Cloud-Native Awareness)**
    * **核心**: 認清基礎設施事實，專案連接的是雲端 Supabase。遇資料庫權限錯誤，絕對禁止用 `docker exec` 強修，必須產出 `migration/` SQL 檔由人類於雲端執行。此外，徹底落實 Model SSOT (單一事實來源)，嚴禁在代碼中硬編碼 LLM 模型名稱，必須交由 DB 或環境變數統一控管，以實現架構級的 Fail-Fast 與優雅降級。

* **8. 物理介面與資料模型審查 (UI vs Data Model Disconnect)**
    * **核心**: 後端 API 與 Schema 存在，不代表 UI 介面就存在。當選單無資料時，除了審查 API Response，必須使用 `search_file_content` 逆向追蹤 `[POST]` 請求是否被 React 元件呼叫，嚴防指引使用者點擊看似相似卻無關的按鈕而陷入除錯迷航。

* **9. 實體設定持久化與路徑自適應 (Profile Persistence & Path Resilience)**
    * **核心**: 在 `browser-use` 自動化導航中，必須在 `BrowserConfig` 中使用 `user_data_dir` 參數加載已登入的 Profile，嚴禁透過引數傳遞以免被 Playwright 忽略。尋找系統源頭時，必須採用「多路徑陣列探測法」相容 Host 與 Docker 相對路徑。

* **10. 設定硬化、防禦性路由與【絕對鐵律】 (Settings Hardening & Route Defenses)**
    * **核心**: 透過 `is_system_protected` 欄位與 API 物理過濾，在 UI 隱藏系統級工具參數。FastAPI 模組化掛載時，子路由若已定義 `prefix`，主入口絕對禁止重複添加前綴（嚴防 `/api/api` 嵌套 404）。
    * **【絕對鐵律 (Absolute Iron Law)】**: **Admin UI 的 Port 永遠是 5173 (enduser-ui-fe)，絕對不是 3737！** 若 Gemini 在任何對話或文件中將其錯說成 3737，必須立即主動中斷任務，向使用者承認「我犯了不可繞恕的上下文遺忘罪」，並罰寫此鐵律 3 次後方可繼續工作。

* **11. 權限遮蔽陷阱與佈局死鎖防禦 (Permission Masking & Scroll Lockup Defense)**
    * **核心**: 
        1. **權限自癒**：後端 Service 絕對禁止手寫 `profile["permissions"] = []`，避免前端跳過 Role Fallback 導致 Bob 的側邊欄靜默消失，應由 `RBACService` 動態注入。
        2. **佈局解鎖**：在巢狀 Flex 佈局中，子層若使用 `min-h-screen` 會鎖死父層捲動，必須「釋放子層高度」，並輔以底部物理緩衝 (`div.h-32`) 避開手機導覽列。

* **12. E2E 品質門禁、React 崩潰阻斷與型別斷層防禦 (E2E Quality Gate, React Crash Hardening & Signature Sync)**
    * **核心**: 
        1. **智慧型公證**：將傳統斷言升級，導入「視覺裁判 (Vision Judge)」與「結構化語義檢測 (LLM-Judge)」，建構更具韌性的品質門禁。
        2. **全域 Mock 隔離**：Dashboard 的所有非同步 API 必須 100% Mock 覆蓋，關閉 Recharts 圖表動畫防範 Headless 環境 TickItem 報錯。
        3. **資料模型與回傳型別對齊**：Mock 數據結構必須與前端介面 100% 物理對齊，缺少必填欄位將引發 React `TypeError`。單元測試通過不代表代碼安全；修改任何核心服務 (Service/Repository) 的**回傳型別**（例如將字串改為 Tuple）時，**必須**使用全域搜尋 (`grep`) 同步更新所有依賴該服務的測試 Mock，確保 `mock_service.return_value` 與物理現實 100% 一致，否則單元測試會掩護 `too many values to unpack` 或寫入亂碼。
        4. **空值與日誌穿透**：後端嚴禁使用 `.single()` 獲取資料，改用安全陣列查詢防禦 HTTP 500。Playwright 必須穿透捕捉瀏覽器 `error`，杜絕盲人摸象。

---

# 第三章：近期工作日誌 (Recent Activity Logs)

### 2026-12-04：Gemini 費用對帳、Layer 1.5 零誤殺前置與 3 日反向 Code Review（SSOT / DRY / 瘦身）
1.  **Gemini 每日費用對帳與 Layer 1.5 零誤殺前置**：
    *   比對 `git log` 與雲端 `token_usage` / `archon_logs`，確認 `11/30` 綠線（`llm_client_call` `$0.187`）源於重構前 `Auto-Repair` 僵屍重試，而 `12/02–12/03` 藍線（`LEAD_DECISION` `$0.111 / $0.118`）主因雙北 `C` 類語意篩選（保留「內湖/汐止」給 Alice、`gemini-decision-1` 日花費僅 ~NT\$3.7）。
    *   於 `lead_evaluator.py` 抽取共用 `_evaluate_hard_filters_and_regions` / `check_pre_llm_hard_filters` 供 `job_board_service.py`（Layer 1.5 `layer1_5_hard_filter`）與 `classify_dual_track` 複用，僅前置「實習／時薪／明確非遠端純外縣市」三項零誤殺條件。
2.  **SSOT 斷鏈修補、按鈕防呆、DRY 合併與瘦身**：
    *   **SSOT 補齊**：`patrol.py` 補傳 `supabase` 至 `load_scheduler_config(supabase)`；`telegram_blog_handlers.py`、`telegram_lead_handlers.py` 與 `telegram_bot_gateway.py` 改用 DB 載入之 `config`；`promo_video_service.py` 轉場、最大加速比與預設 CTA 文案收斂至 `NotificationConfig`。
    *   **防呆與 DRY**：`telegram_blog_handlers.py` 於 PDF 渲染異常時仍透過 fallback 訊息保留 `🎬 產出 15s 行銷短片` 按鈕；於 `settings_service.py` 新增共用 `load_settings_model`、於 `briefing_renderer.py` 抽取 `render_html_pages_to_pngs`、於 `lead_triage.py` 抽取 `build_triage_rejection_log`，並將 `BOB_PROMO_VIDEO_SCRIPT_PROMPT` 下沉至 `pm_prompts.py` 使 `prompts/__init__.py` 退出 `>360` 行預警。
3.  **全量公證**：`ruff`、`mypy`（312 檔 0 錯誤）、`pytest -q` 全量（`1170 passed, 9 skipped, 4 xfailed`）與 `phase_audit.py --offline`（0 monoliths、重複密度降至 `3.49%`）全數通過。

### 2026-12-03：Phase 5.34 Bob 15 秒行銷短片（Hook + As-Is → To-Be + CTA）與 Telegram 按鈕閉環
1.  **SSOT 與 15s 短片管線（路線 B：Playwright + Gemini TTS + FFmpeg）**：
    *   於 `settings.py`（`NotificationConfig`）新增 `promo_video_*` 全組規格 SSOT（`1080x1920`、`15s`、`75` 字上限、`crf=24` / `1200k` 控制體積 `< 2.5 MB` 以相容 Vercel Proxy `4.5 MB` 上限）；於 `prompts/__init__.py` 新增 `BOB_PROMO_VIDEO_SCRIPT`。
    *   新增 `promo_video_service.py`：複用 `BRIEFING_THEME_PALETTES`、`TextToSpeechService.generate_audio`、`TokenUsageService` 與 Playwright 渲染 4 幕 9:16 分鏡，經 `ffmpeg` 合成 MP4；`Dockerfile.server` 補入 `ffmpeg`。
2.  **Telegram `sendVideo` 雙通道與按需按鈕**：
    *   `telegram_service.py` 新增 `send_video`、`enduser-ui-fe/api/telegram.js` 補齊 `video_base64`（`sendVideo`）轉發；`telegram_blog_handlers.py` 於核准發布（`bg_ok`）寄出 PDF 時附上 `🎬 產出 15s 行銷短片`（`bg_vid`）按鈕，並以 `_handle_promo_video_callback` 含錯誤回報送出 MP4。
3.  **雲端 SQL 與全量測試公證**：
    *   雲端已執行 `migration/20261203_phase_5_34_promo_video_prompt.sql`（`schema_migrations` 與 `BOB_PROMO_VIDEO_SCRIPT` 實查生效）。
    *   同步對齊兩筆舊測預期（`test_phase49_clockwork_patrol.py` 注入 `AUTO_REPAIR_DISPATCH_ENABLED=True`、`test_daily_market_report_strategy.py` 對齊 `"review"`）；`ruff`、`mypy`（312 檔 0 錯誤）、`pytest -q` 全量（`1166 passed, 9 skipped, 4 xfailed`）與 `phase_audit.py --offline`（0 monoliths、重複密度 `3.50%`）全數通過。

### 2026-12-03：Phase 5.33 Bob PAS 行銷重寫、根除 `Test Corp`、教育 X 類封存與背調 JSON 轉 HTML
1.  **PAS 行銷 Prompt 重寫 ＋ 根除 `Test Corp` ＋ 教育 X 類**：
    *   於 `prompts/__init__.py` 刪除 `Test Corp` 殘留範例，將 `BLOG_DRAFT_SYSTEM_PROMPT`（`BLOG_DRAFT`）與 `LEADS_PATROL_PROMPT` 升級為 **PAS（Problem → Agitation → Solution + CTA）** 架構（禁止空泛口號與編造數據），並將教育／補教／學校納入 `ALICE_LEAD_ICP_CRITERIA["X"]`。
    *   於 `settings.py`（`NotificationConfig.blog_forbidden_terms`）補入 `Test Corp`。
2.  **圖卡指標去蕪存菁 ＋ 深度背調可讀性修復**：
    *   `briefing_payloads.py` 移除雜誌圖卡右側無意義字數（`1082`）與自評分數，改為「拆解企業與來源數（`N 家`）」與「核心痛點與解法（`N 項`）」。
    *   `telegram_command_handlers.py`（`send_task_completion_notification`）新增 `_format_completion_body()` 解開 Agent JSON 輸出並複用 `markdown_report_to_telegram_html` + `split_message_chunks` 送出乾淨 Telegram HTML。
3.  **雲端 SQL 同步與全門禁公證**：
    *   雲端已執行 `migration/20261203_phase_5_33_pas_prompts_and_archive_cleanup.sql`（`BLOG_DRAFT`、`ALICE_LEAD_JUDGE`、`LEADS_PATROL_PROMPT`、`BLOG_FORBIDDEN_TERMS` 已生效，台萬／騏宏等歷史外縣市與教育業已封存，雲端 `qualified` 潛客收斂至 24 家）。
    *   `ruff`、`mypy`（311 檔 0 錯誤）、`pytest`（6 支套件 `56 passed, 0 skipped`）與 `phase_audit.py --offline`（0 monoliths、重複密度 `3.51%`）全數通過。

### 2026-12-03：Phase 5.32 ROI 活化（Alice 案例庫／手動深度背調／Auto-Repair 止血）＋ 核心服務安全減重
1.  **Wave 1（`Auto-Repair` SSOT 止血 ＋ 3 支主檔減重）**：
    *   於 `settings.py`（`SchedulerConfig`）新增 `auto_repair_dispatch_enabled`（預設 `False`，alias `AUTO_REPAIR_DISPATCH_ENABLED`），於 `patrol.py` 預設僅告警不自動派單進 `agentic_workflow`。
    *   安全減重 3 支 `>360` 服務主檔（均保留 Facade 相容性、無新碎檔）：`scheduler_service.py`（`368 → 296` 行，下沉至 `scheduler/utils.py` `280` 行）、`report_service.py`（`372 → 256` 行，抽至 `report_context.py` `154` 行，不碰 `348` 行 `report_enrichment_service.py`）、`job_board_service.py`（`373 → 323` 行，抽至 `crawling/helpers/lead_triage.py` `78` 行）。
2.  **Wave 2（3 項高 ROI 活化，零新輪子）**：
    *   `sales_pitch.py`（`157` 行）新增 `_fetch_rag_case_evidence` 復用 `RAGService().perform_rag_query()` 與 `NotificationConfig().telegram_snippet_length` 注入案例佐證；確認 `crawler_patrol.py` → `knowledge/` → `blog_generator.py` 研報管線已串通。
    *   `telegram_lead_handlers.py`（`332` 行 `<360`）新增 `DEEP_RESEARCH`（`ld_r`，`🕵️ 深度背調` / `📄 David 求職亮點`），復用 `normalize_agent_identity`、`create_inbound_task`、`dispatch_inbound_task`，僅手動點擊時才喚醒 `WorkflowEngine`。
3.  **全門禁與回歸測試公證**：
    *   補齊 `test_credentials_and_patrol_batch7_9.py` 與 `test_telegram_lead_closed_loop.py` 測試；`ruff`、`mypy`（311 檔 0 錯誤）、`pytest`（9 支套件 `86 passed, 0 failed, 0 skipped`）與 `phase_audit.py --offline`（0 monoliths、後端 `>360` 預警降至 6 支、重複密度 `3.51%`）全數通過。

### 2026-12-03：David 求職雙北放寬（排汐止／內湖）與 Alice C 類解耦
1.  **雙北求職地區與 C 類解耦（SSOT / DRY）**：
    *   於 `settings.py`（`CrawlerJobConfig`）更新 `DAVID_ALLOWED_REGIONS="台北市,臺北市,新北市"`、`DAVID_EXCLUDED_REGIONS="內湖,汐止"`，並新增 `DAVID_EXCLUDE_REASON_KEYWORDS="SI,系統整合,派遣,獵頭"` SSOT；同步產出 `migration/20261203_update_david_dual_taipei_regions.sql`。
    *   調整 `job_board_service.py` 與 `lead_evaluator.py`（`classify_dual_track`）：僅於 `category == "X"` 時直接捨棄，非 SI/派遣/獵頭之 `C` 類產品／軟體廠商不再被 Alice ICP 一刀切殺掉，而是放行進入 `track = "david"`；`alice`／`both` 仍嚴格維持 `A/B` 類與雙北非外縣市條件。
    *   補齊 `test_job_board_service.py` 回歸測試，`ruff`、`mypy`（309 檔 0 錯誤）、`pytest`（36 passed, 0 skipped）與 `phase_audit.py --offline`（0 monoliths）全數通過。

### 2026-12-03：Phase 5.31 Alice/Bob 圖卡與 PDF 雙出簡報（方案 C 鬆耦合）＋ 邊界收斂
1.  **共用渲染核心與 Theme SSOT（蘋黑體 `PingFang TC`）**：
    *   新增 `briefing_renderer.py`（226 行）與 `briefing_payloads.py`（126 行），於 `settings.py`（`NotificationConfig`）新增 `briefing_font_family`、`briefing_viewport_width/height`、`briefing_device_scale` SSOT；以單一 Playwright 無頭瀏覽器管線透過 `BriefingTheme`（`swiss` 瑞士極簡白底／`editorial` 雜誌社論）同步產出 `@2x` PNG 預覽與向量 PDF，零新增 Docker/pip 依賴（複用 `Dockerfile.server` 既有 Chromium 與 `fonts-noto-cjk`）。
2.  **方案 C 鬆耦合共享 ＋ Telegram PNG 審批 / PDF 下載閉環**：
    *   擴充 `telegram_service.send_document()` 與 `enduser-ui-fe/api/telegram.js`（`sendDocument` 轉發）；`telegram_blog_handlers.py`（257 行）送出 Bob 雜誌風 PNG 審批卡並在核准後附寄 PDF；`telegram_lead_handlers.py`（298 行）抽取共用 `_render_lead_swiss_assets`，於諮詢草稿階段唯讀引用最新 `published` Bob 研報送出 Alice 瑞士白底 PNG 預覽，並於 `MARK_CONTACTED` 後附寄 PDF（超過 1024 字元自動補發完整文字防截斷）。
3.  **模組邊界與全門禁公證**：
    *   將 `poll_missed_updates_flow` 下沉至既有 `telegram_command_handlers.py`（195 行），使 `telegram_bot_gateway.py` 自 384 行降至 355 行（退出 `>360` 預警、零 `<50L` 新碎檔）。
    *   `ruff`、`mypy`（309 檔 0 錯誤）、`pytest`（31 passed, 0 skipped，含真實 PNG/PDF 與正路徑測試）與 `phase_audit.py --offline`（0 monoliths，重複密度 `3.52%`）全數通過。

### 2026-12-03：Phase 5.30 排程去重、Telegram HTML UX、Alice 情資串接與 Prompt SSOT 清理
1.  **排程週報去重與時間窗修復**：
    *   修復排程重複產出與時間窗對齊問題（`scheduler_service.py`、`report_service.py`、`leads_patrol.py`）。
2.  **Telegram HTML UX 與模組 SSOT/DRY 收斂**：
    *   升級 `telegram_formatting.py` HTML 格式化，自 `telegram_bot_gateway.py` 拆出 `telegram_blog_handlers.py`（183 行），並將 `telegram_blog_handlers.py`、`telegram_lead_handlers.py`、`telegram_bot_gateway.py` 殘留硬編碼（Telegraph timeout/author、preview/reply 字數、snippet 長度、通用窗口標籤）全數收斂至 `settings.py`（`NotificationConfig` / `CrawlerJobConfig`）SSOT。
3.  **Alice 情資鏈路與業務開發閉環**：
    *   更新 `sales_pitch.py`、`ai_operations.py`、`nexus_oracle_agent.py`、`agent_registry.py`、`source_management_logic.py`，強化潛客情資串接與決策者缺口警示。
4.  **Prompt SSOT 清理與門禁公證**：
    *   雲端已執行 `migration/20261203_cleanup_orphan_prompts_and_ssot.sql`，清除 8 個孤兒／退役 key（`ALL_PROMPTS: 60`、`Only in Python: 0`、`Remaining orphans: []`）。
    *   本機 `ruff`、`mypy`（307 檔 0 錯誤）、`pytest`（55 passed, 0 skipped）與 `phase_audit.py --offline`（0 monoliths）全數通過。

### 2026-12-02：Phase 5.29 Telegram Blog A+B 審批卡、商業雷達去污與 Alice 雙北/ICP 硬化
1.  **Blog A+B 混合審批卡＋紅旗檢查（復用 `GuardrailService`）**：
    *   擴充 `GuardrailService.find_red_flags` 讀取 SSOT `NotificationConfig.blog_forbidden_terms`，於 `telegram_bot_gateway.py` / `telegram_lead_handlers.py` / `blog_generator.py` 產出含「B2B 受眾、AI 評分、字數、紅旗警示、3 條核心論點、引用來源」之審批卡；僅於紅旗 0 項時建立 Telegraph Instant View（失敗自動降級），並補上 `bg_exp`（Telegram 內展開全文，復用 `split_message_chunks`）與 `NetworkConfig.frontend_url` `/brand` 編輯連結；同步於 `enduser-ui-fe/api/telegram.js` 補齊 `disable_web_page_preview` 轉發。
    *   已申請 `ArchonBob` Telegraph Token 寫入雲端 `archon_settings.TELEGRAPH_ACCESS_TOKEN`（`is_system_protected=True`）並實測產出 Instant View 預覽頁。
2.  **商業雷達與 `leads.identified_need` 根源去污（DRY）**：
    *   移除 `job_board_service.py` 拼入 `leads.identified_need` 的 `[A類 | 信心 XX%] Decisions API (...)` 內部前綴；刪除 `leads_patrol.py` 硬編碼 `generate_lead_outreach_draft` 範本，改由 `build_lead_outreach_draft` 複用 `SalesPitchGenerator.generate_pitch()`。
3.  **Alice 雙北地區紅線 ＋ ICP C 類排除 ＋ 104 `area` SSOT**：
    *   於 `CrawlerJobConfig` 新增 `CRAWLER_104_AREA_CODES`（`6001001000,6001002000`）、`ALICE_ALLOWED_REGIONS`（`台北市,臺北市,新北市`）、`ALICE_EXCLUDED_REGIONS`；於 `job104_client.py` 帶入 `params["area"]`、於 `lead_evaluator.py` 抽取共用 `_is_region_eligible` 雙軌套用，並更新 `ALICE_LEAD_ICP_CRITERIA` 排除內部 MIS/Helpdesk/ERP 維運、行銷圖文 N8N 小編與高階硬體大廠；升級 `build_lead_card_payload` 顯示評分與切入點摘要。
4.  **雲端對帳與本機品質門禁**：
    *   雲端已執行 `migration/2026_02_settings_consolidated.sql` 與 `migration/20261202_align_lead_icp_and_blog_prompts.sql`，實查 `schema_migrations`、`archon_settings`、`archon_prompts` 與 `Auto-Repair` `todo`（0 筆）皆生效，並以今日雲端舊資料完成唯讀 Dry-Run（省權／優達／怡和 3/3 全數退回 `rejected`）。本機 `ruff`、`mypy`（306 檔 0 錯誤）、`pytest`（91 passed, 0 skipped）與 `phase_audit.py --offline`（0 monoliths）全過。

### 2026-11-29：Phase 5.17 `stats/` SSOT & DRY 全量收斂與 `PRPs/` 整理
1.  **Phase 5.17 `stats/` SSOT & DRY 收斂（`312d54bc`）**：
    *   新增 `python/src/server/services/stats/_helpers.py`（61 行）集中 `parse_iso_datetime`、`calc_duration_hours`（消除 4 檔 7 處重複時間解析）、`DAYS_PER_MONTH_TO_WEEKS`、`AI_SCORE_RULES` 與排程/可用性常數；於 `shared_constants.py` 補齊 `LeadStatusEnum`。
    *   收斂 `__init__.py`、`consolidated_service.py`、`performance.py`（348 行 <360）及 `domains/` 4 檔；`agent_metrics.py` 復用 `AI_AGENT_ROLES.keys()`，`__init__.py` 補齊連字號相容比對（`dev-bot` / `devbot`）；補齊 5 支測試套件（21 passed）、`ruff`、`mypy` 與 `phase_audit.py`（0 monoliths, Step 7–11 全過）。
2.  **`PRPs/` 目錄整理（方案 B）**：
    *   將 `Phase_4.6`、`5.7`–`5.12`、`code_review_5_10_3.md`、`neon_tycoon_ui_mockup.jpg` 移入 `PRPs/archive/phase_4.6/`–`phase_5.12/`；根目錄僅保留 `Phase_5.13`–`5.17` 與 `ai_docs/`、`archive/`、`templates/`，通過 `phase_audit.py`。

### 2026-11-28：PR #672 合併、Dashboard 效能調優與 Phase 5.16 Manager Nexus 去重對齊
1.  **合併 `3cac7612`**: 2026-11-28 09:12（+0800）將 `fix/671-followups-auth-hardening` 併入 `dev/twins`。GitHub Actions `deploy-to-hf`（run `46091902391`）結論為 success。審查範圍見 2026-11-26 第 3 點；`77e4533a`、`31500615`、`f0a73e0d` 不另立條目。
2.  **認證守門、Dashboard 效能與 `telegram_voice` 拆解（`d5094266`～`cd667c52`）**：補齊 `AdminAuthGate` 與 `404`、`dependencies.py` 30s Auth 快取、`consolidated_service.py` 120s TTL 快取 + 背景 Oracle 刷新 + DB fallback、拆分 `telegram_voice.py` 消除 monolith，並於 `enduser-ui-fe` 啟用 `exclude_large_fields=true` 與 `TaskModal` 延遲載入。
3.  **Phase 5.16 Manager Nexus 10→6 卡片收斂與線上驗證（`bd59d3d7`, `5383535d`, `119a55ed`, `732804ac`）**：移除 `consolidated_service.py` `85/65` 與 `system_metrics.py` `100.0` 硬編碼（改接 `BudgetConfig` SSOT 與真實 token 數）；前端收斂為 6 張無重複卡片並修復 `EthicsAuditPanel` `pending_versions` 空值崩潰，通過線上無頭 Playwright 實測截圖（`charlie_nexus_v5.png`，0 個 `4xx/5xx`）。

### 2026-11-26：Decisions API 整合、Phase 5.14 校準收尾、Monolith 拆解與 PR #672 審查
1.  **Decisions API 整合與 104 爬蟲修復（`a4d72e1c`～`9ebf8ccf`）**:
    *   整合 `gemini-decision-1` 並以 SSOT/DRY Fallback 接通潛在客戶篩選（`CrawlerJobConfig.qualify_score_threshold` 預設 50）與 Supervisor 路由；修正 `NetworkConfig.google_base_url` OpenAI 後綴截斷與 `hf-restart.yml` 無效 `secrets` 條件。
    *   修正 104 爬蟲 Cloudflare CORS/`Sec-Fetch` 標頭、Referer 非 ASCII 編碼與 HTTP 403 阻斷偵測，並依 39 筆樣本人工校準收斂 `ALICE_LEAD_ICP_CRITERIA` 完成 Phase 5.14。
    *   **測試隔離（`74791588`）**：`test_job_board_service` 以 `DecisionsUnavailableError` 隔離 Decisions API，並覆蓋直接判 C 的拒絕路徑。
2.  **Monolith 大型檔案拆解與門禁歸零（`5b03df10`）**:
    *   **前端 P0**：`archon-ui-main/src/features/rag-settings/index.tsx`（427 → 324 行）拆出 `RagCheckboxes.tsx`、`OllamaConfigPanel.tsx`、`AdvancedSettingsAccordion.tsx`、`RagModalsContainer.tsx`；通過 `biome check`、`tsc --noEmit`、`vite build` 與 `vitest`（17 檔 / 144 passed）。
    *   **後端 P1**：`python/src/server/services/system/telegram_bot_gateway.py`（399 → 194 行）拆出 `telegram_proxy_client.py`（116 行）與 `telegram_command_handlers.py`（189 行），拔除硬編碼 `_MENTION_AGENT_MAP` 改由 `AI_AGENT_ROLES` SSOT 動態推導，並保留 Facade 委派與 `http_client_cls` 注入；通過 `ruff`、`mypy`、`pytest`（7/7）與 `phase_audit.py`（`Found 0 monoliths (>400 lines)`）。
    *   **Code Review 修正**：將 `ModelConfigForm.tsx` 既有動態 Tailwind 字串插值（`bg-${...}`）改為靜態類別查表 `OLLAMA_STATUS_CARD_STYLES`，完全對齊 `UI_STANDARDS.md`。
    *   **型別與主題 SSOT（`059f26b2`）**：將 rag-settings 型別與選取主題樣式收斂至 `types.ts`、`constants/index.ts` 與各 section。
3.  **PR #672（`fix/671-followups-auth-hardening`）審查**:
    *   確認補齊 `useAuth.tsx` `TOKEN_REFRESHED` / `SIGNED_OUT` 清快取、`POST /api/tasks/{id}/agent-status` 與 `agent-output` 驗證（納入 internal token 放行清單）、`GET /api/mcp-logs` 限 `get_current_admin`、以及錯誤訊息隱藏 `assignee`。
    *   合併與 HF 部署見 2026-11-28 第 1 點。該分支基於較舊的 `3ead4318`，PR 描述提及的 `user_metadata.role` 提權已於 `dev/twins`（Phase 5.13）先修完，且 `useAuth.test.tsx` 多 mock 了已移除的 `register`（不影響執行）。

### 2026-11-25：Phase 5.15 Stage 1 (P1) Bot SSOT 收斂與 Stage 2 (P2) A2A 直接 Handoff + Telegram 雙向審批
1.  **P0 雲端唯讀探針與 Phase 5.14 補錄（`4b59ffa6`）**:
    *   補錄 2026-11-24 `4b59ffa6` 已完成 [Phase_5.14_Lead_Scoring_ABCX_and_G1_G3_G4_Hardening.md](PRPs/Phase_5.14_Lead_Scoring_ABCX_and_G1_G3_G4_Hardening.md)（A/B/C/X 評分、G1/G3/G4 結構化日誌、A:B=60:40 配額），且 `migration/20261118_revoke_truncate_and_test_rpcs.sql` 與 `migration/20261124_update_alice_lead_judge_abcx.sql` 皆已於雲端執行。
    *   確認 104 職缺抓取（`alice_auto_fetch`）維持只在本機執行，HF Space 跳過屬預期行為。
2.  **Bot SSOT/DRY 收斂與死碼退場 (Stage 1 / P1, `d98e43a3`)**:
    *   **UUID 對齊**：依雲端歷史工單真實分布（Supervisor `f0f00000` 106 筆），統一 Supervisor 為 `f0f00000-...`、將非法非十六進位 UUID `p0b00000-...` 全面修正為合法 `c0a00000-...`（POBot 歷史工單 0 筆）、補齊 Clockwork 至 `archon_agents`，已於雲端執行 `migration/20261125_align_bot_ssot_uuids.sql` 並經 P0 探針確認雙表 100% 一致。
    *   **死碼清理與營運成本精簡**：移除零使用死碼（`summary_agent.py`、`jules_compaction.py`、`workflow_engine.py` 與對應舊路由別名），並依營運成本考量整組退場 0 筆歷史工單之 `PresentationBot / PresentationAgent`。
    *   **Model SSOT & DRY**：`engine_beta_graph.py` 移除硬編碼模型名改讀 `model_ssot.py`；`agent_registry.py` 消除重複 `fallback_name_map`。
3.  **類 Grok Bot A2A 協作與 Telegram 雙向指令/審批 (Stage 2 / P2)**:
    *   **統一 Agent Card & A2A 直接 Handoff**：新增 `python/src/agents/workflow/a2a_handoff.py` 並接入 `nodes.py`，Worker 支援 `[HANDOFF: <target> | <reason>]` 白名單直接交棒（防自迴圈 + `max_steps` 熔斷），略過多餘的 `SupervisorNode` 轉發以節省 `gemini-3.6-flash` Free Tier RPD。
    *   **Checkpoint 斷點續跑**：將既有 `AgentCheckpointManager` 接入 `WorkflowEngine`（新增 `resume_from_checkpoint`），支援從 Supabase `agent_checkpoints` 還原 `SharedState` 並從斷點續跑。
    *   **Telegram 雙向指令與審批**：新增 `TelegramBotGateway`（`telegram_bot_gateway.py`）與 `POST /api/telegram/webhook`（`telegram_webhook_api.py`），實作 Fail-Closed `X-Telegram-Bot-Api-Secret-Token` 驗證、`chat_id` 白名單、`update_id` 冪等去重、`/task` / `@agent` / `/status`、Inline 審批按鈕喚醒 Checkpoint 續跑與 HF Space 休眠補拉 `poll_missed_updates()`。
4.  **Stage 2.5 閉環與反向驗證抓漏（`4f8fa9dc`, `ce66b78f`, `441f0bcf`）**:
    *   **線上真實探針揪出並修復 4 個關鍵樂觀路徑缺陷**：
        1. HF Space 防火牆擋直連 `api.telegram.org`（卡 32.35s）→ 全面改走 `TELEGRAM_PROXY_URL` 並回傳 `reply_sent`（降至 4.20s）。
        2. 實查 `enduser-ui-fe/api/telegram.js` 發現會剝離 `reply_markup` 且不支援 `answerCallbackQuery`/`getUpdates` → 升級 Vercel Proxy 白名單轉發並實測 `has_reply_markup_in_result=True`。
        3. 實查 `task_dispatcher.py` 只派發 `is_recurring=True` 工單 → 於 `TelegramBotGateway` 建單後立即非同步呼叫 `agent_service.run_agent_task`，並接通 `routes/workflow.py` 傳入 `AgentCheckpointManager()`、雲端執行 `migration/20261125_enable_a2a_handoff_prompts.sql`，實測 `/task` 轉 `done` 且 `agent_checkpoints` 寫入 checkpoint ID `e7d1d7ab`（`COMPLETED`）。
        4. **反向驗證**送出不存在審批 ID callback 抓出線上有未捕獲 `ValueError` 炸 HTTP 500 → 改為優雅回應 `not_found`（防 Telegram 無限重試）；並清理 2 筆探針殘留 `todo` 工單，同步推送 `origin/dev/twins` 與 `origin/feat/twins`。
    *   **已知邊界（誠實註記）**：`telegram_bot_gateway.py` 接近 400 行上限，後續擴充須拆子模組（11/26 已由 `5b03df10` 拆分解消）；完整真機「高風險工具暫停 → 手機點按鈕 → Checkpoint 續跑」待真實寫入型 HITL 場景再做一次端對端確認。

### 2026-11-24：Phase 5.13 資安防提權、金鑰零中斷輪換、白名單排程與 Vercel 舊部署清理
完成 [Phase_5.13_Security_Key_Rotation_and_Crawler_Hardening.md](PRPs/Phase_5.13_Security_Key_Rotation_and_Crawler_Hardening.md)（Track A/B/C），並完成雲端 Supabase、Hugging Face Space 與 Vercel 基礎設施的零中斷金鑰輪換與舊部署清理。

**核心主題歸類**:
1.  **資安防提權與關閉開放註冊 (Track B)**:
    *   **後端修補**: 移除 `python/src/server/auth/dependencies.py`（`get_current_user`）與 `python/src/server/middleware/budget_guard.py` 對用戶可控 `user_metadata.role` 的信任；查無 `profiles` 時一律降級為 `"employee"`，並於 `test_x3_no_unverified_jwt_fallback.py` 新增 `test_user_metadata_role_cannot_escalate_to_admin` 回歸測試。
    *   **前端清理與後台關閉**: 移除 `enduser-ui-fe`（`AuthPage.tsx`、`useAuth.tsx`、`auth.ts`、`index.ts`、`AuthPage.test.tsx`）已失效的註冊切換 UI 與死端點呼叫，並於 Supabase Dashboard 關閉 Allow new users to sign up。
2.  **金鑰解耦與零中斷輪換 (Track A)**:
    *   **雙金鑰架構**: 於 `config.py`、`crypto_utils.py`、`manager.py` 引入獨立 `CREDENTIAL_ENCRYPTION_KEY` 與 `PREVIOUS_SUPABASE_SERVICE_KEY` 雙金鑰解密 fallback，且解密失敗時正確退回環境變數。
    *   **資料庫換鎖與升級**: 新增 `scripts/reencrypt_credentials.py` 將 `archon_settings` 內 4 把加密金鑰（`HF_TOKEN`, `OPENAI_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_API_KEY`）重加密至獨立金鑰；同步升級本機 `.venv` 至 `supabase==2.18.0`；將後端換為 `sb_secret_...`、Vercel `archon-enduser` 切換為 `sb_publishable_...`，並於 Supabase 停用舊版 JWT-based API keys 與舊 `default` secret key。HF Space `/health` 維持 200 Healthy（`ready: true`, `credentials_loaded: true`）。
3.  **白名單定期爬蟲排程與資料清理 (Track C & Ops)**:
    *   **白名單排程**: 新增 `python/src/server/services/scheduler/jobs/crawler_patrol.py` 並掛載至 `scheduler_service.py` 與 `SchedulerConfig`（`whitelist_crawler_patrol_hour=10`, `minute=15`），依 `is_active=True` 與 `update_frequency != 'manual'` 條件自動略過農民曆，僅定期抓取到期之 Google Gemini 2 頁官方文件。
    *   **資料與舊部署清理**: 清空雲端 Supabase `leads` 207 筆舊資料（`Remaining leads: 0`）待排程重抓；透過 Vercel CLI 批次刪除 160 筆歷史舊部署（`archon-enduser` 刪 78/78、`archon` 刪 82/82），各僅保留最新 1 筆線上 Production。
4.  **全門禁與測試公證**:
    *   `ruff check` 通過、`mypy src/` 397 檔 0 錯誤、`scripts/phase_audit.py` Step 5.5/7/8/9/10/11 全數通過、`enduser-ui-fe` `tsc --noEmit` 與 `AuthPage.test.tsx`（3/3）通過、`test_supabase_client_construction.py`（2/2）與後端單元測試（807 passed）通過，並完成提交推送 `ffb257ce` 至 `dev/twins`。

---

# 第四章：歷史檔案：原則的考古學 (Historical Archive: The Archaeology of Principles)

> **【封存說明】**
> `2026年1月～10月` 已轉為 5 篇公開技術部落格（`55ff0517` 自本檔刪除 497 行，種子見 `migration/20261125_seed_ch4_engineering_blogs.sql` 與 `public.blog_posts`），原始紀錄由 Git 歷史追溯。本章保留 2026年11月濃縮主題。

### 2026年11月：資安防護加固、規則通用遷移、HF 部署門禁與四大角色排程收斂
十一月份完成了前端 `service_role` 外洩鑑識與 `supabase` 套件升級驗證、`.jules/` 規則全量平移至 `.agents/rules/`、HF 部署漏檔門禁（Step 5.5）與 3 天停機復原，並透過雲端探針根除四大角色週期作業 7 大斷層與校準週預算閾值。

**核心主題歸類**:
1.  **資安外洩鑑識、#670 升級驗證與金鑰輪替前置準備 (Ref: 11-18, 11-19)**:
    *   **`service_role` 外洩修復**: 鑑識 `docker-compose.yml:256` fallback 在未設 `SUPABASE_ANON_KEY` 時將 `service_role` 注入前端建置；PR #668 合併修復並強制要求 `SUPABASE_ANON_KEY`，同時於雲端執行 `migration/20261118_revoke_truncate_and_test_rpcs.sql`。
    *   **#670 升級與前置風險解除**: 合入 PR #670（`supabase` `2.15.1 → 2.18.0`），781 passed / 8 failed 與基準一致；MCP 認證 / `auth/utils.py` 不驗簽 fallback 於 PR #671 修復，設定加密與 `Dockerfile.twin` pin 於後續 Phase 5.13 全數解除。
2.  **104 商業漏斗、ICP 配額與 HyDE / LLM 分類校準 (Ref: 11-18, 11-19)**:
    *   **ICP 與配額決策**: 確立 C 類排除同業/SI/派遣/獵頭/自動化設備商（研究機構與醫院算 A）、A:B = 60:40 配額制、開放資料替代商工登記 API、保留 `curl_cffi` 指紋偽裝並註記 104 風險。
    *   **評分校準**: 實測現行 HyDE 基準 46 筆樣本 AUC 0.50（p≈0.98），改用第二層 LLM 結構化 A/B/C/X 分類並待 ≥30 筆人工標記驗證；G1/G3/G4 合成 PR 推進至 Phase 5.14。
3.  **Telegram 失聯鑑識、HF 部署同步門禁 (Step 5.5) 與 CI/CD 復原 (Ref: 11-04)**:
    *   **構建死鎖破案**: 穿透日誌確認 `11/02` 提交新增 `COPY GEMINI.md` 卻漏改 `deploy_to_hf.sh`，導致 HF 陷入 `BUILD_ERROR` 停擺 3 天。
    *   **Step 5.5 同步稽核與復原**: 於 `scripts/phase_audit.py` 新增 `docker_deploy_sync_audit` 正則比對 `Dockerfile.server` 與打包清單、Step 5 非 RUNNING 強制亮紅燈，並經 GitHub Actions `deploy-hf.yml` 復原 `/health` `200 Healthy`。
4.  **規則庫通用遷移與 `agent_rules_compaction` 重構 (Ref: 11-03)**:
    *   **`.agents/rules/` 平移**: 因應 Jules 服務關閉，將 6 份規則遷移至 `.agents/rules/` 並同步 `docker-compose.yml`、`Dockerfile.server`、`deploy_to_hf.sh`，壓縮 PR #666 超限規則回 `<= 5` 條；補齊 `NetworkConfig.huggingface_endpoint` 回退。
5.  **四大角色週期作業 7 大斷層根除與 Token 週預算校準 (Ref: 11-02)**:
    *   **PR 驗收與分支清理**: 驗收 #658/#659/#661/#663，外科提取 `admin_service` / `ethics_service` 並刪除 5 條廢棄分支。
    *   **DRY 與 7 大斷層修復**: 收斂 `scheduler/utils.py`、修復 UUID/名稱雙模對齊與 `{"content": null}` 假完成（3 輪 Tool + `tool_choice="none"`）、修正 `LAST_RUN_BOB_MARKET_REPORT` 水位線與 `report_service.py` Lock 競態。
    *   **週預算校準**: 實測雲端 `token_usage` 7 日消耗 `238,807 tokens / $0.1332 USD`（30 日 `$0.2325 USD`），將 `WEEKLY_BUDGET_THRESHOLD` 自 `$0.05` 調升至 `$0.25 USD`，全門禁 839 passed 通過。
