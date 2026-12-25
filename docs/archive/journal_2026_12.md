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
*   **目前狀態**　2026-12-24，`dev/twins@40788bd1`。先讀 [Phase 7.3 PRP](PRPs/Phase_7.3_Four_Node_Workflow_and_Regression_Gates.md) 第 1、2、10、11 節，再依第三章 P0 清單執行。Gemini 實作，Codex 獨立審查。
*   **第一個目標**　Gemini 先自行審查本輪 G9–G12 的完整 diff，逐項對照第三章清單，補修、重測、回填證據後再交付。Codex 只做第二次獨立複查。付費模型未授權。Mac mini 是唯一正式採集主機。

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

### 2026-12-24　Phase 7.3 P0 修復與驗收清單

**Gemini 請依序處理 G9、G10、G11、G12。** 本清單負責派工。結案證據只回填 [Phase 7.3 PRP](PRPs/Phase_7.3_Four_Node_Workflow_and_Regression_Gates.md) 第 2 節，正式稽核及採集紀錄沿用第 10、11 節。先核對最新 diff 與實際部署，若後續版本已有修復，就驗證並記錄，不重做。

#### Gemini 交付前自檢（由實作者完成）

**Gemini，你負責把自己改過的功能驗到實際使用端。** 先看 `git status --short`、`git diff HEAD` 和未追蹤檔案，已提交的部分另比對基準與候選 SHA。逐項讀回清單，主動找能推翻自己結論的反例。發現缺口就修復並重跑受影響的正反例，直到可在本機完成的工作都已完成。不要把尚可自行執行的檢查留給 Codex、使用者或日後的 PR。

本輪請先核對以下缺口。行號以 2026-12-24 的工作區為準，後續請依函式定位。

- [ ] **G9**　變異後若只看到例外，查清楚是預期的契約斷言失敗，還是型別錯誤讓測試中斷。用正式的測試入口驗證錯誤原因。對合法 Markdown、重複角色、同角色不同數字、最新純文字附件各做正反對照。確認 YAML 實際執行與手動固定輸出驗證的證據分開。
- [ ] **G10**　`knowledgeService.ts` 的 GET 與 PUT 目前只檢查 source_id 有值。請以「請求 A、回傳 B」測試兩條路徑。確認不會跟著錯誤回執讀取 B 或污染 A 的快取。用真實回應驗證 KnowledgeItem 必要欄位、更新、重新載入與失敗回滾，補前端行為測試。
- [ ] **G11**　`projects/core.py` 仍接收任意字典，`document_service.py` 仍直接合併欄位。完成下方更新欄位限制。測試 GET 與 PUT 回讀錯誤文件 ID、空物件、非法欄位及越權，驗證拒絕寫入時整份 docs 未變。更新已成功而回讀失敗要另外對帳。
- [ ] **G12**　現有測試只看重複前綴及部分 OpenAPI 路徑。補驗每個必要 method/path 的註冊次數、實際 handler、靜態與動態路由及受影響別名。逐一撤回 G10、G11、G12 的關鍵修改，分開保存失敗與復原證據。

交付前逐項列出「驗收條件｜實際執行命令與環境｜預期與實際結果｜證據位置｜結論」。測試總數、型別通過或 HTTP 200 只能證明各自覆蓋範圍。缺少前端行為、實庫或變異證據時，明列部分完成。確實受授權、部署、日期或環境阻擋時，記下已嘗試的操作、阻塞原因與解除條件，繼續其餘可執行項目。不要為了驗收自行啟用付費模型、推送、部署或修改正式權限。

#### 每一項都要證明「改 A 沒漏 B」

- [ ] 列明變更 A、受影響 B、兩站實際呼叫點、動態路徑、授權角色、資料表與副作用。無呼叫者的站點附搜尋範圍及理由。先核對 migration、OpenAPI、Service 及前端真實回應，避免只改 mock。
- [ ] 用同一反例證明基準失敗、候選通過。再在拋棄式副本故意撤掉 B 的必要修正，測試應因指定原因失敗，復原後通過。另保留 B 的原有正例。環境未啟動、連線錯誤或測試未收集不算反例成立。
- [ ] 每項記錄基準與候選 SHA、dirty 狀態、環境與實際版本、角色、去識別 ID、命令、預期、實際、退出碼、通過／失敗／跳過數、報告或 CI 連結、清理及未驗範圍。不寫入密碼、權杖或個資。不得放寬門檻、加 skip、改正式權限或在正式環境注入故障。

#### P0.1　G9 修正多代理誤判，保住 G1–G8

- [ ] **先加三個會失敗的測試。** 在 `python/tests/agents/test_workflow_multi_agent_contract.py` 對照 `scripts/twin_scout.py` 的 `reconcile_multi_agent_chat`。基準版下列三例都實測誤回 passed=True。固定同一 task_id，逐一改一個條件。

| 反例 | 修正位置與預期 |
|---|---|
| 舊附件有雙角色，最新 output 已是純文字 | 對齊 `python/src/server/services/projects/tasks/query_logic.py` 的最新輸出選取規則。不得回找舊聊天充當本次結果 |
| DB Supervisor content 為 null，DOM 仍有字 | 在字串轉換前檢查型別。拒絕 null、純空白、錯誤型別及非物件訊息，回傳明確失敗原因 |
| 同任務、同角色數，DOM 內容卻是舊文字 | 逐則核對順序、角色、內容和任務歸屬。用含 Markdown、換行、重複角色的正例驗證可見文字比對，保留數字與關鍵文字差異 |

- [ ] **G1–G5。** 先確認隔離 guard，再驗證本機 Supervisor 指派與未授權角色拒絕。核對 `marketing_chat.yaml` 提交動作，只捕獲本次精確 POST /api/tasks 的 task.id。加入延遲回應、同時出現其他任務、子路徑、缺 task.id 等反例。用該 ID 回查 archon_tasks.attachments，核對 API、DB、刷新後 DOM。驗證輸出晚於任務卡片到達時仍能正確等待或明確逾時。
- [ ] **G6–G8。** `enduser-ui-fe/src/components/task-modal/TaskAgentGroupChat.tsx` 同一元件切換等長訊息的任務 A/B，不能殘留舊文字或 ID。缺氣泡 ID、混入其他任務、缺 Supervisor 或 Worker、只有標題均應失敗。
- [ ] **分開驗收。** 在隔離 Supabase、Auth、API、UI 執行固定輸出的 marketing_chat、david_rbac_matrix、fanout_executive_summary、charlie_approval_guard。保存每支 YAML 原始退出碼與測資清理結果。手動插入固定輸出再查畫面只算該鏈路證據，不直接算 YAML 4/4。付費 Supervisor＋Worker 未授權，不呼叫，獨立列待驗。
- [ ] **部署後回歸。** 先核對 EXPECTED_FRONTEND_SHA、EXPECTED_API_SHA、Scout SHA 與實際部署，前後端分開確認。分別跑公開 smoke、scenario、正式五角色唯讀 audit。沿用 5000 ms 和連三輪 MANAGER、ADMIN、SALES、MARKETING、AGENT 全數成功要求。錯版、缺角色、空報告、單角色逾時、預期 3 卻顯示 13 必須攔截。合法零值、空態與預期拒絕應通過。不可沿用 45f5e6ef 的三輪報告簽核新版本。

#### P0.2　G10–G12 修復跨層契約

- [ ] **G10 知識庫回應。** 查 `python/src/server/api_routes/knowledge/items.py`、`python/src/server/services/knowledge/knowledge_item_service.py`、`archon-ui-main/src/features/knowledge/services/knowledgeService.ts`。GET 回傳 {item}，PUT 回傳 {message, source_id}，前端卻都宣告 KnowledgeItem。為每條路由定義單一明確型別，核對 source_id、title、metadata 及必要欄位來源。若 PUT 只回執，前端須依回執刷新詳情與清單。禁止以型別斷言或空預設值掩蓋缺欄位。
- [ ] **G10 驗收。** 用同一筆隔離資料從實際 UI 更新 title、tags，驗證 request、回應、archon_sources、TanStack Query 詳情與列表、重新載入。驗證不存在來源、缺欄位、無權限、更新失敗後樂觀更新回滾。拒絕寫入須比對 DB 前後一致。
- [ ] **G11 文件更新。** 核對 `python/src/server/api_routes/projects/core.py`、`python/src/server/services/projects/document_service.py` 及現有 `schemas/projects.py` 的 UpdateDocumentRequest。依真實呼叫者明列可改欄位，拒絕覆寫 id、所屬專案、伺服器管理欄位和未知欄位。分清未傳與明確清空，測試字串與結構化 content 的實際支援範圍。部分更新須保留其他欄位及同專案其他文件。
- [ ] **G11 讀寫一致。** PUT 目前忽略 get_document 的成功旗標，禁止回傳 success=true 且 document=null。區分不存在、無權限、DB 故障、已寫入但回讀失敗，最後一種先對帳不盲重送。GET 詳情直接回 DocumentItemResponse，但 `archon-ui-main/src/features/projects/documents/services/documentService.ts` 取 response.document。修正這個落差並用真實前端讀回。實跑建立 → 修改 → 重新載入 → 刪除 → GET 404，補跨部門拒絕及 DB 零差異。
- [ ] **G12 路由註冊。** 盤點 `python/src/server/api_routes/knowledge/__init__.py` 的兩次 items_router 註冊及 `items.py` 內各路徑。先追查 /available-sources、/sources/{source_id} 及前綴變體的消費者，避免誤刪必要入口。以 FastAPI 實際路由和 OpenAPI 雙重驗證，每個標準 method/path 唯一，/api/knowledge-items/knowledge-items/* 不可達。測試 sources 靜態路徑不被動態 source_id 吃掉，保住列表、詳情、chunks、刪除、搜尋、爬取及權限。
- [ ] **兩站任務回歸。** 對照 `archon-ui-main/src/features/projects/tasks/services/taskService.ts`、`enduser-ui-fe/src/services/api/tasks.ts`、`enduser-ui-fe/src/mocks/handlers.ts` 與後端 CreateTaskResponse、UpdateTaskResponse。核對 POST、PUT、PATCH 的 {message, task}，避免 mock 回裸 task 讓錯誤通過。保住 projectService 的 PATCH。從兩站實際操作追同一 ID 至 DB 和刷新後 UI，錯方法 405、缺必要欄位 422、越權 403 均不得改動 DB。
- [ ] **CI。** 擴充原有 test_phase_7_1_route_parity.py、test_phase_6_11_contracts.py 和兩站測試。檢查 `.github/workflows/dev-twins-pr-checks.yml` 的工作目錄、收集數量與實際涵蓋的前端。授權範圍內以目標 dev/twins 的 pull_request 驗證候選 SHA，保存 run URL、結論與跳過項。HF push 部署成功不算 PR gate 通過。

#### P0.3　採集保全與三日觀察

- [ ] **維持單機。** mini 的 vin 登入工作階段執行 local.archon.harvester，台北 07:21，Pi cron 保持停用。核對 trial-a0b23cc0 與對應 Git 程式內容、launchd 指向及 HF 實際版本。確認 HF 查重服務故障回 503，不能將查重未知當新職缺。
- [ ] **隔離故障演練。** 驗證斷網、程序中斷後重啟、狀態目錄不可用、重複啟動、合法空頁、列表／詳情被拒、落庫後遺失回應。保留未完成頁、錯誤與唯一 URL，逐筆核對待處理、在途、完成、明確失敗。不寫入錯誤卷，不跳過未知頁，P2.1 持久回執完成前不自動重送未明 POST。
- [ ] **逐日對帳。** 12/23 手動補採不計。12/24 已見 launchd 一次、退出 0、採集 20、收到 20、入庫 0、檢查 14、封存 0。補查首日與 12/25、12/26 各日的實際關鍵字覆蓋、唯一 URL、SQLite、HF 批次、失敗和漏報、SalesBot 429、下游次數。某日缺證據就標待驗，按連續三日條件補觀察。不得提前簽核或自行升量。
- [ ] **另查 saved=0。** 12/23、12/24 兩輪各收到 20 筆、入庫 0。從既有去重、排除、業務評分、模型錯誤及 DB 紀錄對帳，區分正常淘汰與系統失敗。證據不足列未知，不降低評分門檻或重送付費任務。只有在有新增名單時才驗證該批的下游觸發。

#### P0.4 與交付

- [x] P0.4 唯讀盤點已結案。保留私人清單，不搬動或刪除來源。
- [ ] 每批回報修復檔案、影響面、紅燈／綠燈／變異／復原、兩站測試與型別、Ruff、Mypy、跨容器預檢、PR CI、版本及未驗項。更新 PRP 首頁過時狀態並保留歷史證據。分開列出程式修復、隔離通過、正式驗收和待授權。Gemini 完成上述自檢並附證據後，再交 Codex 獨立複查。

從儲存庫根目錄執行下列離線回歸。2026-12-23 在 15dc8fbd 實跑 159 passed、6 warnings、退出碼 0。劇本、實庫、部署與排程另行取證。

```bash
(cd python && .venv/bin/python -m pytest -q \
  tests/server/test_twin_scout_verdict.py tests/server/test_twin_scenarios_contracts.py \
  tests/agents/test_workflow_multi_agent_contract.py tests/server/test_phase_7_1_route_parity.py \
  tests/server/test_phase_6_11_contracts.py tests/server/test_harvest_journal.py \
  tests/server/test_pi_runner_storage.py tests/server/test_phase_5_23_leads_ingest.py \
  tests/server/services/test_job_board_service.py)
```

### 2026-12-22：Phase 7.2 穩定化／Readiness Gate 與 Non-Compensatory Lead Rubric 收斂（`0cce6d21` → `b22457dd`）
1.  **Pi 4 Wi-Fi 診斷與 SSOT 動態排程（`0cce6d21` / `ac3381f1` / `7bd11025`）**：移除 `bootfs/user-data` 異常 `bootcmd`、`pi4` 啟用 `CHT15681_5G1`（100）+ `netplan-wlan0-CHT15681`（10）雙向 `autoconnect` 與 `*/5` 守門 cron，並永久關閉 Wi-Fi 省電（`power save disabled`）；`dmesg` 實證仍有 `Undervoltage detected!` 待換足瓦 5V/3A 電源。移除 `pi4 .env` 3 行重複覆寫，於 `grok_vm_lead_harvester.py` 新增 `/health` `wait_for_api_ready()` 退避輪詢，並由 `rpi_run_harvester.sh` 解析 `hf-restart.yml` 自動對齊 `crontab`（`21 7 * * *`）。今日 `09:34–10:05` 實跑 `150` 筆 `15/15 200 OK`、零 `429`、downstream 觸發成功。
2.  **統計檢定與 Non-Compensatory Rubric（`da945f6c` / `89581f0a` / `b22457dd`，已收斂至 `Phase_7.2` 第 8 節）**：實測 `PSI=0.6522`（`KS D=0.3461, p=0.00255`）與 `qualified` vs `telegram_skipped` `AUC=0.330`（`emp` / 公開薪資反向），對照台灣市場基準落地 Layer 1.5（`LEAD_MIN_EMPLOYEES=50`、`LEAD_MIN_MONTHLY_SALARY_CAP=80000`、`LEAD_MIN_OPEN_SALARY_FLOOR=60000`）與 `LeadRoleLevel` / `LeadTechDepth` `StrEnum` 非補償式 Veto（`job_board_service.py` 攔截 `effective_veto_reason`）。雲端 SQL 已生效、HF 已部署 `b22457dd`；已封存 6 筆不符名單（剩餘 `qualified=2`：`士盟`、`衛利`）。
3.  **品質門禁實測**：`ruff`、`mypy`（316 檔 0 錯）、`phase_audit.py --offline`（Exit 0）、`test_decisions_api_fallback.py`（4 passed）、`test_phase_5_14/job_board/commercial/leads_ingest`（63 passed）。

### 2026-12-21：Phase 7.2 下游觸發、`502` 重試、`round-robin` 去重與防呆（`8d85c5df` + 本次提交）
1.  **HF / CI 防抖與下游觸發（`8d85c5df`）**：`internal_leads_api.py` 新增 `POST /internal/leads/trigger-downstream`（重用 `scheduler_service.trigger_lead_downstream_events()`；scheduler 未啟動回 `503`）；`grok_vm_lead_harvester.py` 補 `502/503/504` 退避重試（`15,30,45s`）與 `finally` 補觸發；`deploy-hf.yml` 補 `paths-ignore`（`migration/**`、`PRPs/**`、`**/*.md`）。
2.  **`pi4` 關鍵字對齊與去重**：移除硬編碼 `DEFAULT_MAX_TOTAL_JOBS`，改由 `len(keywords) * limit * max_pages` 推導；`harvest_jobs()` 改 `page` 外層 `round-robin` + 單頁例外隔離（不因 `not jobs` 提前排除關鍵字）；新增 `POST /internal/leads/existing-urls` 供 `Job104Crawler(..., skip_urls_fn=...)` 跳過已知 URL。
3.  **實證防呆與狀態**：`phase_audit.py` 補 repo 根目錄 fail-fast 防呆（錯 cwd 直接 `exit 1`，根目錄實測 Step 8/12/14 通過）；雲端 `archon_prompts` 確認 `BLOG_DRAFT`、`LEADS_PATROL_PROMPT` 已同步；`ruff`、`mypy`、`pytest` 全過（`45 passed`）。

### 2026-12-19：Wave A–C 落地、HF 部署與 `whitelist_crawler_patrol` 實測（`e8474704`）
1.  **Wave A（RAG SSOT／爬蟲 Fail-Fast）**：`RagConfig` 新增 `KNOWLEDGE_ALLOWED_CATEGORIES`、`KNOWLEDGE_TTL_DAYS`、`KNOWLEDGE_AUTO_ARCHIVE_MIN_SCORE`；`business_archiver.py` 補 `_generate_valid_embedding`（禁 `None`／全零向量）與寫入前清空舊 chunk；`blog_lifecycle_service.py` 抽共用 `schedule_verified_case_archive`（Web/Telegram/Sentinel 共用）；`orchestrator.py` 新增 `raise_on_error=True`（0-chunk 檢查移至 `complete()` 前）。
2.  **Wave B（Sales `visit_logs`）**：`visit_log_api.py` 改以 `has_permission(..., USER_MANAGE_TEAM)` 區分團隊／個人；`ops.ts` 與 `handlers.ts` 去尾斜線；`RolePipelineBar.tsx` 補拜訪計數、「記錄拜訪」按鈕與錯誤提示。
3.  **Wave C（MCP／Agents）**：`docker-compose.yml` 與 `deploy_to_hf.sh` 預設 `MCP_DISABLED_MODULES=notebooklm,google_drive,design,infra,feature`（保留 8052 `archon-agents` 與 `ALICE_HYDE_BASELINE`）；刪除 0 生產呼叫死碼 `python/src/agents/execution_engine.py`。
4.  **實測與待辦**：`ruff`、`mypy`（313 檔 0 錯）、`pytest`（含 TIA 586 測項）、`tsc`、`vitest`（26 檔 84 過）、`phase_audit.py --offline` 全過。HF `whitelist_crawler_patrol` 寫入 4 個有效官方站（`aiec.org.tw` 8、`smebiz.org.tw` 11、`genai.owasp.org` 3、`airc.nist.gov` 1 chunks，0 空向量）；待雲端刪除 `fsc.gov.tw` / `677b354ddc3bc770`（3 字）並由 Alice 寫入首筆 `visit_logs`。

### 2026-12-16：Phase 6.9 B2B 40s YouTube Shorts 自動化、Storage 備份與 OAuth 實測打通
1.  **移除未接通假備援（`a6d1be91`）**：實測確認 HF 舊端點失效／402、本機 Ollama 缺 `gemma3`、OpenAI 餘額不足後，自 `gemini_client.py` 拔除未實測接通的 HF/Ollama 429 備援，回歸 Gemini 雙 Key 輪替與真實報錯。
2.  **Phase 6.9 YouTube Shorts 自動化**：
    *   `settings.py`（`NotificationConfig` / `NetworkConfig`）與 `pm_prompts.py`（`BOB_PROMO_VIDEO_SCRIPT`）升級為 **40 秒 5 幕**（Hook → Problem → Solution → Trade-off → CTA，160–210 字）及雙軌輸出（Telegram `1200k` 預覽 vs YouTube `4500k` / `crf=19`），並補上 `migration/20261216_phase_6_9_youtube_shorts_prompt.sql`。
    *   `promo_video_service.py`（362L）支援動態 N 幕與 `include_youtube_hd=True` 單次產出雙軌 MP4；新增 `youtube_upload_service.py`（134L）複用 `googleapiclient` 與 `Credentials` 上傳 Shorts 並備份至 `archon_documents/promo_videos/`；`telegram_blog_handlers.py`（389L）串接回傳 Studio 連結。
3.  **實測與門禁**：`ruff`、`mypy`（314 檔 0 錯）、`pytest tests/test_promo_video_service.py`（11 過）、`phase_audit.py --offline`（Exit 0，重複密度 `3.48%`）全過；端到端實測產出預覽 `3.21 MB`／高清 `6.51 MB`（TTS `35.93s`），成功上傳私人 Shorts `RNAPvyVtxAg` 至頻道 `vincent`（`PT41S` HD）。

### 2026-12-15：Phase 6.1–6.4 移除 Marketing UI、分拆 Bob 職責、Telegram HTML 升級與孤島 API 清理
1.  **Phase 6.1（`a8bed1bc`）**：移除 `/marketing`、`/brand`、`/sales-cart` 與 Telegram `/brand` 死連結；搬移保留 `/solutions`（`features/solutions/`）與 `RAGCitation`（`components/common/`）；清理 6 支過時 YAML 與 `twin_scout.py` 對應檢查。
2.  **Phase 6.2（`39a1f301`）**：自 `leads_patrol.py` 拆出 `sales_radar_patrol.py`（`alice_sales_radar`），於 `scheduler_service.py` 並行觸發；自 `blog_generator.py`（`359L → 316L`）抽離 `blog_research_audit.py`；保留 Facade 相容既有測試。
3.  **Phase 6.3（`f7d2c238`）**：`telegram_lead_handlers.py`、`telegram_blog_handlers.py`、`sales_radar_patrol.py` 升級 `HTML` 排版、`<blockquote>` 與空值隱藏；保留 `🌐 公司官網` 與 `📄 David 求職亮點`；`telegram_formatting.py` 補入 `editMessageReplyMarkup` 清除過時按鈕。
4.  **Phase 6.4（`0f2bffdf`）**：移除 10 支無 UI 呼叫前端 API（`ops.ts` / `stats.ts` / `index.ts`）與 5 支後端純 UI 端點（`marketing_api.py`）。
5.  **門禁實測**：`tsc --noEmit` 0 錯、`vitest` 33 檔 100 過、`ruff`/`mypy` 313 檔 0 錯、`preflight_cross_container` 與 `preflight_telegram --dry-run` 通過、`docker compose config -q` 通過、`make phase-audit` Exit 0（`chiawei6/myrmidon` RUNNING、重複密度 `3.52%`、14 天 fix ratio `18.6%`）。

### 2026-12-11：AST TIA 門禁、`SchedulerConfig` 抽離與 SSOT/DRY 收斂
1.  **TIA 與測試弱化門禁（`scripts/tia_tests.py` / `scripts/phase_audit.py` / `Makefile`）**：
    *   抽離 SSOT 常數 `DEFAULT_MAX_HOPS`（`TIA_MAX_HOPS=2`）與 `MAX_NET_ASSERTION_DROP`（`TIA_MAX_ASSERTION_DROP=2`）。
    *   `check_test_weakening` 支援 `fallback_prev_if_clean=True`（乾淨工作區自動比對 `HEAD~1..HEAD`）；`Makefile` `test-be-tia` 啟用 `--strict`。
2.  **Schema 拆檔與 DRY 收斂（`python/src/server/schemas/scheduler_settings.py`）**：
    *   自 `settings.py` 抽離 `SchedulerConfig`（`settings.py` 降至 `274L`），並新增 `_dynamic_schedule_time` helper 消除 4 處重複 `strptime - timedelta` 與 1 筆冗餘別名。
3.  **品質門禁實測**：`ruff check` 通過、`mypy src/` 316 檔 0 錯誤、`phase_audit.py --offline` exit 0（重複密度 `3.46%`、14 天 `fix ratio` `18.9%`）、`pytest` 21 passed。

### 2026-12-10：Phase 5.39 Git 行為鑑識回測、熱點拆解、金鑰對帳與 14 天門禁
1.  **熱點拆解（`telegram_lead_handlers.py` 381L → 341L）**：將 `handle_lead_callback_query` 拆出 `_handle_pitch_generation_action`、`_handle_mark_contacted_action`、`_handle_skip_archive_action` 三個模組內 helper，脫離 `>360` 預警線與高 CC 榜單，重複密度降至 `3.45%`。
2.  **`Phase_5.13` 401 金鑰實證對帳**：實測 `.env` `GEMINI_API_KEY`（`...j0A5`, len=54）回傳 401 而雲端 DB（`...Uj0A`, len=53）有效，已由使用者同步更換。
3.  **14 天 Git 行為健康門禁（Step 13）**：透過 `[T-90..T-30] → [T-30..T0]` 時序回測證偽 90 天長視窗對新模組的盲區後，於 `scripts/phase_audit.py` 新增 14 天 `fix` 率與 Change Bursts 熱點稽核。

### 2026-12-09：Phase 5.38 Choice B 簡報三卡架構、SCQA One-Pager 與 ROI 雷達
1.  **Choice B 三卡分工與高對比重構（SSOT / DRY）**：
    *   於 `settings.py`（`NotificationConfig`）新增 `poc_days_label`、`mvp_days_label`、`usd_to_twd_rate`、`promo_video_enabled=False`（凍結 15s 短片按鈕）。
    *   `briefing_renderer.py` / `briefing_payloads.py` 落地三卡定位：**① 內部 BMC 九宮格**（`BriefingTheme.BMC`，於 `telegram_blog_handlers.py` 送審時搭配實測 ROI 產出）、**② 對外雜誌產業快報**（`BriefingTheme.EDITORIAL`，移除內部編輯字眼，於 `bg_ok` 核准後附帶分段論點輸出 PDF）、**③ 對外高對比 Swiss Executive One-Pager**（`BriefingTheme.SWISS`，深藍 Hero Action Title + SCQA 衝突帶 + 語意分段 `_split_pitch_sections` 修復圖文不符）。
2.  **商業雷達 ROI ＋ 深度背調時程 ＋ Live 測試修復**：
    *   `leads_patrol.py` 新增公開 `build_daily_roi_summary`，於商業雷達底部附帶「篩選數 / Token 數量 / USD+NT$ 成本 / 單家獲客成本」（並於 `telegram_blog_handlers.py` 對齊 `SchedulerConfig.market_report_fallback_hours`）。
    *   `telegram_lead_handlers.py` 深度背調與 David 求職亮點工單補入分階段時程與驗收指標；`test_audio_semantic_loop.py` 補齊 `GOOGLE_API_KEY` fallback 與 `401`/`UNAUTHENTICATED` 跳過條件。
    *   全量門禁（`ruff`、`mypy` 313 檔 0 錯誤、`phase_audit.py --offline` 0 monoliths / 重複密度 `3.47%`、`preflight_cross_container.py`、`preflight_telegram.py --dry-run` 與 `pytest` 26 passed）全數通過。

### 2026-12-05：工程經驗沉澱為可執行 Skills、Telegram 預演與雲端資料清理
1.  **新增兩套可執行 Skills 與預演腳本（Progressive Disclosure）**：
    *   `.agents/skills/cross-container-preflight/` ＋ `scripts/preflight_cross_container.py`：以 AST 遞迴檢查 `python/src/agents/` 與 `agent_registry.py` 不得依賴 `apscheduler` 等 server-only 套件，並掃描重複 `create_task` + `run_agent_task` 入隊（即時抓出並移除 `leads_patrol.py` 與 `scheduler/utils.py` 兩處重複派工）。
    *   `.agents/skills/b2b-content-hygiene/` ＋ `scripts/preflight_telegram.py`：提供 L1 `--dry-run`（`html.parser` Telegram HTML 子集／閉合檢查、`callback_data <= 64B`、通知去重、真實 PNG/PDF 生成）、L2 `--live-llm` 與 L3 `--staging`（`TELEGRAM_STAGING_CHAT_ID`），抓出並修復 `_format_completion_body` `"summary"` 鍵解包與 `TelegramService.send_photo/send_document` `config` 傳遞。
2.  **雲端 Supabase 封存清理**：封存 6 筆陳年 `archon_tasks`（`todo`）與 6 筆低價值／重複 `leads`（`qualified` 收斂至 16 筆）。

### 2026-12-04：Phase 5.35、David 質化防呆與星環 Daily 流程修復
1.  **Phase 5.35（`b2052f68`）**：完成 Telegram 通知去重、`___`/`---` 清除、Blog 展開全文轉 HTML、官網實證 `_fetch_company_website_snippet`、決定性品質門禁 `GuardrailService.find_b2b_quality_issues` 及 20 分鐘會議結構對齊（雲端已執行 Wave 1 + Wave 2 SQL）。
2.  **David 求職質化防呆（`bf8b71df`）**：新增 `DAVID_EXCLUDE_CONTENT_KEYWORDS`（`tiktok`）、負向封存公司不再重推（`_fetch_excluded_companies`）與小規模／低薪 Title 通膨警示（`detect_title_inflation_warning`）。
3.  **星環 Daily Fallback 根治（`bbe42c03`）**：將 `normalize_agent_identity` 從 `scheduler/utils.py` 下沉至 `shared_constants.py` 斷開 `archon-agents` 對 `apscheduler` 依賴，移除 `report_service.py` 重複入隊並透傳真實錯誤（`_format_fallback_header`）。
4.  **Gemini 費用對帳與 SSOT/DRY 收斂（`f16ad5a3` / `956f606d`）**：抽共用 Layer 1.5 零誤殺前置與 `load_settings_model`，確認日花費主要為雙北 `C` 類決策語意篩選。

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
    *   擴充 `GuardrailService.find_red_flags` 讀取 SSOT `NotificationConfig.blog_forbidden_terms`，產出含「B2B 受眾、AI 評分、字數、紅旗警示、3 條核心論點、引用來源」與 Telegraph Instant View 審批卡；已寫入雲端 `TELEGRAPH_ACCESS_TOKEN`。
2.  **商業雷達與 `leads.identified_need` 去污 ＋ Alice 雙北硬化**：
    *   移除 `Decisions API` 內部前綴、刪除 `leads_patrol.py` 硬編碼範本（改復用 `SalesPitchGenerator`），並落實 `CRAWLER_104_AREA_CODES`、`ALICE_ALLOWED_REGIONS` 與 `ALICE_LEAD_ICP_CRITERIA` 硬化。

---

# 第四章：歷史檔案：原則的考古學 (Historical Archive: The Archaeology of Principles)

> **【封存說明】**
> `2026年1月～10月` 已轉為 5 篇公開技術部落格（`55ff0517` 自本檔刪除 497 行，種子見 `migration/20261125_seed_ch4_engineering_blogs.sql` 與 `public.blog_posts`），原始紀錄由 Git 歷史追溯。本章保留 2026年11月濃縮主題（含 Phase 5.13–5.27 與 `stats/`、`PRPs/`、`Decisions API`、`Telegram A2A` 收斂）。

### 2026年11月：資安防護加固、Phase 5.13–5.27、A2A/Telegram 雙向審批與模組瘦身
十一月份完成了前端 `service_role` 外洩鑑識、Phase 5.13 雙金鑰輪替與關閉開放註冊、`.agents/rules/` 遷移、HF 部署同步門禁（Step 5.5）、Decisions API 整合與 Phase 5.14 A/B/C/X 校準、Phase 5.15–5.17 Bot UUID SSOT／A2A Handoff／Telegram 雙向審批／`stats/` 整併，以及 Monolith 拆解與 PR #672 合併，詳細脈絡均保留於 Git 歷史。
