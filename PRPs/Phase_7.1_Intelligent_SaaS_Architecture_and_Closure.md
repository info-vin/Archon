# Phase 7.1: Archon 智慧 SaaS 產品架構重整與全系統閉環規格書

> **狀態**：Wave 1–4 已實作並通過全量自動化門禁（分支 `feat/phase-7.1-wave1-state-machines`）  
> **建立日期**：2026-12-18  
> **基準分支**：`fix/phase-6.11-role-blog-truth`（commit `59719018`）  
> **核心原則**：**KISS / DRY / YAGNI / SSOT**、**Fix-Forward（無向後相容、立即刪除死碼）**、**Fail-Fast & Loud**、**單一業務狀態機**、**零硬編碼**、**不打補丁**、**不造輪子**、**不改 A 壞 B／不改 A 漏 B**、**檔案行數紅線（`<= 360L` 預警 / `<= 400L` Monolith / 禁 `<50L` 碎檔）**、**禁止虛假開發與驗證**

---

## 0. 產品定位與既定邊界（源自 Phase 6.1–6.10 與 `git log` 實查）

1. **產品定位**
   - 單一團隊／自用優先的 **B2B AI 營運與顧問中台**（Archon Advisory）。
   - **對外門面**：`/landing`、`/solutions`、`/blog`（日系極簡風，負責品牌專業度、獲客與信任背書）。
   - **對內協作**：4 位人類角色（`David`、`Charlie`、`Alice`、`Bob`）＋ 5 位 AI Agents（`MarketBot`、`Librarian`、`DevBot`、`POBot`、`Clockwork`）。
2. **雙通道分工（Telegram 主戰場 ＋ Web 極簡 4 頁）**
   - **Telegram（主執行與即時拍板通道）**：商業雷達、潛客行動卡、破冰信、深度背調、文章審核卡、40s YouTube Shorts、星環 Daily / Weekly 文字與雙語音簡報。
   - **Web（`enduser-ui-fe`，Port `5173`，極簡 4 頁回查與治理工作台）**：
     1. `/dashboard`：日常工作台與狀態回查
     2. `/approvals`：主管／管理員統一審核收件匣
     3. `/admin`：唯一控制中心（`Charlie` 進 `Manager Control Center`，`David` 進 `Admin Control Center`）
     4. `/settings`：個人帳號設定
   - 不恢復已移除的冗餘頁（`/marketing`、`/brand`、`/sales-cart`、`/nexus`、`/team`、`/stats`）。
3. **四角色權責邊界（Human-in-the-Loop）**

| 角色 | 帳號角色 (`profiles.role`) | AI 全自動範疇 | 人類拍板紅線 (HITL) |
| :--- | :--- | :--- | :--- |
| **Alice** | `sales` | 每日爬 104、官網背調、分級評分、產出破冰提案與商業雷達 | 標記已聯絡／略過、發動深度背調、對外寄送開發信、重啟或歸檔滯留潛客 |
| **Bob** | `marketing` | 產業取材、RAG 查證、產稿＋品牌封面圖、雙層品質審查（`>= BlogQualityConfig.blog_min_send_score`）、未達標自動重寫與有界遞補 | 核准公開發布文章／40s Shorts、退回修改並給出意見 |
| **Charlie** | `manager` | 彙整 Daily / Weekly / Monthly 經營簡報、監控團隊進度與成本 | `/approvals` 與 Telegram 終審拍板、團隊檢視與經營決策 |
| **David** | `system_admin` | 系統探針、日誌巡檢、跨實例鎖定、成本核算 | Prompt 與系統參數設定、RBAC 權限矩陣、高風險代碼變更（`proposed_changes`＋Poisson Gate） |

---

## 1. 全系統物理斷層清冊（實查證據，零猜測）

### A. 前端 ↔ 後端契約斷層（404 / 403 / 失效互動）

| # | 嚴重度 | 斷層描述 | 實體位置 |
| :---: | :---: | :--- | :--- |
| **F1** | P0 | **重設密碼保證 404**：前端打 `POST /api/admin/users/{id}/reset-password`，後端實際掛在 `/api/users/{user_id}/reset-password`（無 `/admin` 前綴）。 | [auth.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/services/api/auth.ts#L153) ↔ [settings_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/settings_api.py#L113) |
| **F2** | P1 | **打卡與 Prompt 核准保證 404**：前端保留 `/api/visit-logs/attendance/clock-in`、`clock-out` 與 `/api/stats/approve-prompt-change/{versionId}`，但後端 `visit_log_api.py` 與 `stats_api.py` 完全無此三條路由。 | [ops.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/services/api/ops.ts#L103-L110)、[tasks.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/services/api/tasks.ts#L110) |
| **F3** | P0 | **Charlie 進 `/admin` 健康頁吃 403**：`SystemHealthDashboard` 與 `AiResilienceWidget` 呼叫 `GET /api/system/logs/connectivity` 與 `GET /api/system/health/ai`，但後端鎖在 `MCP_MANAGE`（僅 `system_admin` 擁有，`manager` 無此權限）。 | [SystemHealthDashboard.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/SystemHealthDashboard.tsx#L45)、[AiResilienceWidget.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AiResilienceWidget.tsx#L9) ↔ [system_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/system_api.py#L67) / [L147](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/system_api.py#L147) |
| **F4** | P1 | **已拔除功能殘留元件**：`FallbackStatusBadge` 仍在輪詢 `GET /api/system/fallback/status`，但 HF/Ollama 備援已於 `a6d1be91` 移除。 | [FallbackStatusBadge.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/components/FallbackStatusBadge.tsx#L11) |
| **F5** | P1 | **`/approvals` Deep Link 永遠失效**：讀取 `window.location.search`，但全站採 `HashRouter`（`/#/approvals?id=...`），`window.location.search` 永遠為空。 | [useApprovalInbox.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/manager/hooks/useApprovalInbox.ts#L25) |

### B. 審核系統分裂為 3 座孤島

| # | 嚴重度 | 斷層描述 | 實體位置 |
| :---: | :---: | :--- | :--- |
| **F6** | P0 | **`agent_pending_approvals` 零前端／零 Telegram 入口**：後端與 `nexus_oracle_agent` 有讀寫，但 Web 與 Telegram 皆 0 處呼叫，Agent 進入 `WAITING_APPROVAL` 後永遠無人能核准。 | [approval_manager.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/agents/approval_manager.py#L47)、[agents_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/agents_api.py#L53) |
| **F7** | P1 | **Web `/approvals` 與 Telegram 審核狀態不同步**：`proposed_changes` 僅 Web 可見、Telegram 不推播；`blog_posts` 兩邊都能操作，但 Web 審完不會同步收起／標記 Telegram 原審核卡。 | [content_handler.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/content_handler.py#L85)、[propose_change_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/propose_change_service.py#L184) |

### C. 核心資料狀態機分裂與商業斷層

| # | 嚴重度 | 斷層描述 | 實體位置 |
| :---: | :---: | :--- | :--- |
| **F8** | P0 | **`leads.status` 四套詞彙互打＋靜默蒸發**：`LeadStatusEnum` 僅含 `new/qualified/contacted/shortlisted/converted/archived`，但 `sentinel_patrol` 靜默寫成 `"dormant"`（只寫 `archon_logs`，不推 Telegram），`lead_handler` 寫 `"LOST"`，`report_context` 只撈 `qualified` 導致潛客從日報蒸發。 | [shared_constants.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/shared_constants.py#L40-L46)、[sentinel_patrol.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/sentinel_patrol.py#L130-L175)、[lead_handler.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/lead_handler.py#L60) |
| **F9** | P0 | **`blog_posts` 狀態 Enum 殘缺且 5 檔各自寫狀態**：`StatusEnum` 混放 Blog 與爬蟲狀態且漏掉 `review` / `archived`，寫入分散於 `blog_service`、`blog_generator`、`blog_research_audit`、`content_handler`、`sentinel_patrol`。 | [shared_constants.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/shared_constants.py#L18-L26) |
| **F10** | P1 | **Blog 封面圖與品牌視覺系統斷裂**：目前用隨機 `picsum.photos`，未複用既有的 `briefing_renderer.py` Editorial 封面圖＋Supabase Storage。 | [blog_generator.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_generator.py#L348-L351) |

### D. 智慧閉環與規格文件斷層

| # | 嚴重度 | 斷層描述 | 實體位置 |
| :---: | :---: | :--- | :--- |
| **F11** | P1 | **Daily 只報不辦＋L5 回饋記憶未閉環＋規格文件腐化**：① Daily 列出滯留潛客與待處理文章卻無一鍵行動按鈕；② 退修意見（`review_notes`）與潛客略過決策未沉澱成下次生成／篩選規則；③ `RBAC_Collaboration_Matrix.md` 仍殘留 `Admin UI (3737)`、`/marketing`、`Gemini 2.0 Flash` 等過時架構。 | [report_context.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/report_context.py)、[RBAC_Collaboration_Matrix.md](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/ai_docs/RBAC_Collaboration_Matrix.md) |

---

## 2. Phase 7.1 目標架構與分波實作計畫

```mermaid
flowchart LR
    subgraph Channels["互動通道 (同一套狀態機)"]
        TG["Telegram 主通道<br/>行動卡 / 審核卡 / 可執行 Daily"]
        Web["Web 極簡 4 頁 (Port 5173)<br/>/dashboard /approvals /admin /settings"]
        Cron["Clockwork 排程<br/>auto_fetch / radar / sentinel / daily"]
    end

    subgraph Domain["單一業務狀態機 (Wave 1)"]
        BlogSM["BlogLifecycleService<br/>(BlogStatusEnum SSOT)"]
        LeadSM["LeadLifecycleService<br/>(LeadStatusEnum SSOT)"]
        AppSM["UnifiedApprovalService<br/>(Blog + Changes + Agent Approvals)"]
    end

    subgraph Intel["智慧閉環與記憶 (Wave 3)"]
        Mem["Feedback Memory<br/>(退修規則 + 負向 ICP 規則)"]
        Cover["Editorial Cover Pipeline<br/>(briefing_renderer -> Storage)"]
    end

    TG --> Domain
    Web --> Domain
    Cron --> Domain
    Domain --> Intel
    Intel --> Cron
```

### Wave 1｜單一業務狀態機與 SSOT 收斂（根除 F8、F9）
- **獨立 `BlogStatusEnum` 與完整 `LeadStatusEnum`**（[shared_constants.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/shared_constants.py)）：
  - `BlogStatusEnum`：`draft` / `review` / `changes_requested` / `published` / `archived`（與爬蟲狀態徹底分離）。
  - `LeadStatusEnum`：統一為 `new` / `qualified` / `contacted` / `shortlisted` / `converted` / `dormant` / `archived`（移除 `"LOST"`、`"won"` 等孤兒字串）。
- **建立單一狀態轉換入口（Domain Services）**：
  - `BlogLifecycleService`：封裝所有 `blog_posts` 狀態轉換（`submit_for_review`、`approve_and_publish`、`request_changes`、`archive`），強制校驗 `BlogQualityConfig.blog_min_send_score`、`image_url` 非空、`publish_date` SSOT；`blog_generator`、`content_handler`、`blog_research_audit`、`sentinel_patrol`、`blog_service` 一律改呼叫此層。
  - `LeadLifecycleService`：封裝 `qualified → contacted / dormant / converted / archived` 轉換與滯留天數判定（讀取 `SchedulerConfig.stale_lead_threshold_days`）；`sentinel_patrol` 不再靜默寫 `dormant` 了事，而是透過此層觸發滯留升級與通知。
- **靜態防退化門禁**：在 [audit_static_rules.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/audit_static_rules.py) 新增規則，禁止在 `BlogLifecycleService` / `LeadLifecycleService` 之外直接 `.table("blog_posts").update(...)` 或 `.table("leads").update({"status": ...})`。

### Wave 2｜FE ↔ BE 契約硬化與審核三島整併（根除 F1–F7）
- **修復 4 條保證 404 的前端 API**：
  - 對齊重設密碼路徑（`auth.ts` ↔ `settings_api.py` 或統一掛 `/api/admin/users/{user_id}/reset-password`）。
  - 刪除前端無後端對應的死方法（`clock-in`、`clock-out`、`approve-prompt-change`），並補上自動化 **FE ↔ BE 路由對帳測試**，確保未來任何改動只要 FE 打到不存在的 BE route 就在 CI 直接紅燈。
- **修復 Charlie `/admin` 403 與移除已拔除元件**：
  - `GET /api/system/health/ai` 與 `GET /api/system/logs/connectivity` 改為 `requires_permission(TASK_READ_TEAM)`（與 `stats_api.py` 一致，允許 `Charlie` 唯讀監控），寫入與診斷端點維持 `MCP_MANAGE`。
  - 移除過時的 `FallbackStatusBadge.tsx`（及對應無用輪詢）。
- **修復 `/approvals` HashRouter Deep Link**：
  - `useApprovalInbox.ts` 改用 React Router `useSearchParams()` 取代 `window.location.search`。
- **整併 3 座審核孤島（Web ↔ Telegram 雙向同步）**：
  - `/approvals` 統一呈現 `blog_posts (review)`、`proposed_changes (pending)` 與 `agent_pending_approvals (PENDING)`（若 `agent_pending_approvals` 當前無生產路徑使用，則明確決策接線或退場，不留死表）。
  - `blog_posts` 複用既有 `generation_metadata`（JSONB）儲存 Telegram 審核卡 `(chat_id, message_id)`（零新欄位、免 Schema 異動），無論從 Web `/approvals` 或 Telegram 核准／退修，兩端狀態同步更新並清除過時按鈕。

### Wave 3｜主動閉環與回饋學習（升級為「有智慧的 SaaS」，根除 F10、F11）
- **可執行星環 Daily（Actionable Executive Brief）**：
  - Daily 簡報不再只輸出文字警告；若偵測到 `Stalled Zombie Leads` 或卡關草稿，訊息底部直接附帶 Inline 按鈕（例如：`📌 重推滯留潛客行動卡`、`🔄 觸發退修文章重寫`，`callback_data <= 64B`），點一下即驅動對應業務狀態機。
- **L5 回饋記憶迴路（Feedback Loop，複用既有 Schema，不造新表）**：
  - 直接讀取 `blog_posts.review_notes`（近期退修意見）與 `leads.auto_archived_reason` / `leads.lost_reason`（近期略過／封存原因），動態彙整近期 Top N 負向規則，由 `BlogGenerator`（寫作前注入避坑清單）與 `LeadTriage`（篩選前過濾）自動讀取，真正做到越用越準。
- **品牌一致性 Blog 封面圖管線**：
  - 複用既有 `briefing_renderer.py` 產出 Editorial 風格封面圖並上傳至 Supabase Storage（`archon_documents/blog_covers/`），取代隨機 `picsum.photos`。

### Wave 4｜極簡 4 頁補齊 Telegram 回查盲區＋規格文件重生
- **在不新增頁面數的前提下，補齊 `/dashboard` 角色回查視圖**：
  - **Alice**：除任務看板外，上方提供極簡「商機狀態條」（滯留 `>= N` 天／進行中／本週新進），點擊即可推進狀態或重發提案。
  - **Bob**：上方提供極簡「文章管線條」（草稿／待審／退修中／已發布＋分數與退修原因），不再只能靠記憶翻 Telegram 歷史訊息。
- **單一真理規格書同步**：
  - 重寫 [RBAC_Collaboration_Matrix.md](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/ai_docs/RBAC_Collaboration_Matrix.md)，全面移除 `3737`、`/marketing`、`Gemini 2.0 Flash` 等過時資訊，100% 對齊 Phase 7.1 現況。

---

## 3. 物理 Schema 對帳、拓樸風險評估與全面影響分析（行動前鐵律）

### 3.1 物理 Schema 對帳（已實查 [02_schema_features.sql](file:///Users/vincenta/GoogleKwok022/Archon/migration/0.2.3/02_schema_features.sql)，零幻想欄位）
- **`public.blog_posts`**（`L59-L80`）：已具備 `publish_date`、`image_url`、`review_notes`、`generation_metadata (jsonb, GIN indexed)`、`status`、`ai_score`。
  - Telegram 審核卡 `(chat_id, message_id)` 與重寫次數一律存於既有 `generation_metadata`，**無需新增資料表或欄位**。
- **`public.leads`**（`L99-L130`）：已具備 `status`、`last_contacted_at`、`next_followup_date`、`auto_archived_reason`、`lost_reason`、`lost_competitor`、`enrichment_score`。
  - L5 負向回饋直接複用 `auto_archived_reason` / `lost_reason`，**無需新增資料表**。
- **雲端資料庫邊界（Cloud-Native Awareness）**：若 Wave 1 需將現存歷史 `leads.status IN ('LOST', 'won')` 一次性歸一化至 `LeadStatusEnum`，**一律產出 `migration/202612xx_phase_7_1_*.sql` 由人類於雲端 Supabase 執行**，嚴禁 `docker exec` 強修。

### 3.2 行動前風險評估與基礎設施拓樸對帳（`docker-compose.yml`）
- **服役容器拓樸**：`Dockerfile.server`、`Dockerfile.mcp`、`Dockerfile.agents`（共 3 支）＋ Vercel `enduser-ui-fe/api/telegram.js`（4.5 MB payload 限制）。
- **最高風險 3 個失敗點與低成本前置驗證**：
  1. **跨容器依賴滲漏（`ModuleNotFoundError: apscheduler`）**：新增 `BlogLifecycleService` / `LeadLifecycleService` 若反向匯入 `scheduler/`，會導致 `archon-agents` 容器啟動崩潰。
     - **前置驗證**：修改前先確認 `shared_constants.py` 零外部依賴，實作後必跑 `scripts/preflight_cross_container.py`。
  2. **Service 回傳型別變更導致測試 Mock 斷層（`too many values to unpack`）**：收斂 5 檔 `blog_posts` 寫入點至 `BlogLifecycleService` 時，既有單元測試若仍 mock 舊 `execute_query` 呼叫順序會假過或炸裂。
     - **前置驗證**：改動前先 `git grep` 鎖定所有依賴 `BlogGenerator` / `ApprovalManager` / `sentinel_patrol` 的測試檔，單次同步更新。
  3. **行數膨脹（`>360L`）或過度碎片化（`<50L`）**：抽 Domain Service 若切得太碎觸發 `<50L` 警告，或把邏輯塞回既有大檔觸發 `>360L` / `>400L`。
     - **前置驗證**：每個新模組控制在 `120L–280L`，每波結束必跑 `scripts/phase_audit.py --offline` 驗證 `0 monoliths` 與 `0 新增 <50L 碎檔`。

### 3.3 全面影響分析矩陣（程式碼 ＋ 測試 ＋ 數位雙生）

| 波次 | 受影響產品檔案 | 必須同步更新的測試與稽核檔 |
| :--- | :--- | :--- |
| **Wave 1** | `shared_constants.py`、新增 `blog_lifecycle_service.py` / `lead_lifecycle_service.py`、`blog_generator.py`、`blog_research_audit.py`、`content_handler.py`、`blog_service.py`、`sentinel_patrol.py`、`lead_handler.py`、`report_context.py` | `test_phase_6_11_contracts.py`、`test_commercial_pipeline.py`、`test_blog_quality_gate.py`、`test_report_service.py`、`scripts/audit_static_rules.py` |
| **Wave 2** | `enduser-ui-fe/src/services/api/{auth,ops,tasks,index}.ts`、`system_api.py`、`settings_api.py`、`FallbackStatusBadge.tsx`（刪）、`useApprovalInbox.ts`、`ApprovalsPage.tsx`、`telegram_blog_handlers.py` | `opsApi.test.ts`、`auth.test.ts`、`apiServices.test.ts`、新增 `FE ↔ BE Route Parity` 測試、`ApprovalsPage` 測試、`scripts/preflight_telegram.py` |
| **Wave 3** | `report_service.py`、`telegram_command_handlers.py`、`telegram_lead_handlers.py`、`blog_generator.py`、`lead_triage.py`、`briefing_renderer.py` | `test_report_service.py`、`test_leads_outreach.py`、`test_briefing_renderer.py`、`scripts/preflight_telegram.py --dry-run` |
| **Wave 4** | `DashboardPage.tsx`、`useDashboardLogic.ts`、`PRPs/ai_docs/RBAC_Collaboration_Matrix.md` | `Phase611Contracts.test.tsx`、`scripts/twin_scout.py`、`scripts/twin_scenarios/*.yaml` |

### 3.4 UI 開發鐵律合規聲明（`PRPs/ai_docs/UI_STANDARDS.md`）
Wave 2 與 Wave 4 凡涉及 `enduser-ui-fe`（**Port 永遠為 `5173`，絕非 `3737`**）之元件修改，強制遵守以下規範：
1. **Tailwind v4 靜態類別與語意色票**：全面使用靜態 class 與 `dark:` 雙主題變體，嚴禁動態拼湊 class 字串（如 `bg-${color}-500`）。
2. **無障礙與互動規範**：所有按鈕、篩選器、審核操作與圖示按鈕補齊 `aria-label` / 鍵盤可操作性；優先複用既有 Radix UI Primitives。
3. **零無限載入與 Render-Nothing RBAC**：資料為空陣列 `[]` 時強制呈現 `EmptyState`（禁止掛在 Loading）；無權限元件一律透過 `hasPermission()` 不渲染 DOM（Render Nothing），嚴禁只設 `disabled`；巢狀 Flex 佈局禁止在子層寫死 `min-h-screen` 鎖死捲動。

---

## 4. 非形式化驗收標準（禁止只跑單元測試交差）

每一波完成後，**必須同時通過**以下三層驗收才算完成：

1. **自動化契約與靜態門禁（防止改 A 漏 B）**
   - `FE ↔ BE Route Parity Test`：掃描 `enduser-ui-fe/src/services/api/*.ts` 所有 `/api/...` 路徑，驗證 100% 存在於 FastAPI OpenAPI schema，0 條 404。
   - `Role Permission Matrix Test`：以 4 種真實角色（`system_admin`、`manager`、`sales`、`marketing`）實測每個前端頁面對應的所有 API，0 筆非預期 403。
   - `State Machine Static Rule` + `make audit-qa` + `scripts/preflight_telegram.py --dry-run` + `scripts/preflight_cross_container.py` 全數 Exit 0。
2. **跨通道狀態閉環實測（真實流程，不看 Mock）**
   - **Blog 閉環**：產稿（含品牌封面圖）→ 達標送審 → 退修寫入 `review_notes` → 自動重寫並吸收退修意見 → 核准發布（Web 核准同步更新 Telegram 卡片）→ 公開 `/blog` 正確顯示日期、封面圖與全文。
   - **Lead 閉環**：潛客滯留達門檻 → Daily 顯示滯留清單＋行動按鈕 → 點擊重推／聯絡／歸檔 → 隔日 Daily 數字即時歸零。
3. **四角色端到端體驗驗收（本機 `localhost:5173` + `localhost:8181`，真實 Supabase Session）**
   - 依序以 `Alice`、`Bob`、`Charlie`、`David` 登入，實際走完各自核心任務流，確認 0 Console Error、0 403/404、0 死按鈕、0 畫面殘留過時功能。
