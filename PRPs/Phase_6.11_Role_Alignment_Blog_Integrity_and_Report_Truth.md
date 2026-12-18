# Phase 6.11: 四角色權限真對齊、公開 Blog 門禁閉環與星環日報事實校正

> **狀態**：規劃完成（待審核確認後才切分支實作；**目前未改動任何業務代碼**）  
> **核心原則**：**零硬編碼、嚴守 SSOT / DRY、不造輪子、不打補丁、不改 A 壞 B、不改 A 漏 B、禁止虛假驗證**

---

## 1. 跨層級物理對帳（FE / BE / DB / Telegram / Twin Scout，零猜測）

### 1.1 四角色現況與實體破洞
| 角色（帳號） | 實查破洞 | 物理證據（檔案／行號／DB） |
| :--- | :--- | :--- |
| **Alice**（`sales`） | Phase 6.1（`a8bed1bc`）移除 `/marketing`、`/sales-cart` 後，Web 端只剩 `/dashboard`；但後端 `GET /api/tasks` 硬寫角色判斷，忽略 `task:read:team`，強制鎖死 `assignee_id = 自己` 且 `include_unassigned = False`。DB 中指派給 Alice 的任務 = **0 筆**（未指派 525 筆），登入為空白看板。 | [projects/ops.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/projects/ops.py#L162-L174)、[usePermission.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/auth/hooks/usePermission.ts#L18-L21) |
| **Bob**（`marketing`） | Phase 6.1 移除 `/marketing`、`/brand`；`Blog Management` 被關在 `/admin` 且鎖 `!isOnlyManager`；後端任務查詢同樣鎖死 `assignee_id = 自己`，DB 指派給 Bob 的任務 = **0 筆**，登入為空白看板。 | [AdminPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/AdminPage.tsx#L45)、[projects/ops.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/projects/ops.py#L162-L174) |
| **Charlie**（`manager`） | ① 進 `/admin` 預設開 `users` 分頁（[IdentityMatrix.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/IdentityMatrix.tsx#L22-L26)），呼叫 `GET /api/auth/permissions`，但後端鎖 **`verify_admin_role`**（直接回 403）；② [AdminPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/AdminPage.tsx#L38-L47) 將 `System Prompts`、`System Settings`、`Data Extraction` 全暴露給 `isOnlyManager`（後端鎖 `USER_MANAGE`），導致 403 與無止盡轉圈。 | [useAdminPageLogic.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/hooks/useAdminPageLogic.ts#L7-L10)、[auth_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/auth_api.py#L96)、[prompts_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/prompts_api.py#L16)、[settings_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/settings_api.py#L31) |
| **David**（`system_admin`） | 進 `/admin` → `System Settings` 同時掛載已過時的 [AdminFallbackConfig.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminFallbackConfig.tsx)（HF/Ollama 備援已於 `a6d1be91` 拔除）與 [AdminSystemConfig.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminSystemConfig.tsx)，重複併發請求 `api_keys`、`rag_strategy`，觸發 [apiClient.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/services/api/apiClient.ts#L103-L104) 無原因 60s `abort()` 報錯。另 `profiles` 中 3 支 Bot（`DevBot`、`MarketBot`、`Librarian`）仍掛人類角色。 | [AdminPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/AdminPage.tsx#L59-L64)、[apiClient.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/services/api/apiClient.ts#L103-L104) |

### 1.2 公開 Blog（`/blog`）3 篇無圖 + `1970/1/1` 破洞
- **現行門禁實跑結果（全數不及格，門檻 `BlogQualityConfig.blog_min_send_score = 85`）**：
  - `bc96084c`（`🔥 傳統產業全面暴衝！...`）：**20 分**（踩 5 禁用詞、3 無佐證百分比、缺系統與負向邊界）
  - `00f7c7ee`（`製造與金融業數位轉型盲點...`）：**50 分**（暴露 `(Problem)/(Agitation)/(Solution)/(CTA)` 樣板詞、缺負向邊界）
  - `74af9f4b`（`台灣企業 AI 落地潮...`）：**63 分**（技術架構邊界偏薄、缺負向邊界）
- **根因鏈**：
  1. [blog_generator.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_generator.py#L256-L259) 新增每日文章時未寫入 `image_url`（12/02 後 6 篇全為 `None`）。
  2. [sentinel_patrol.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/sentinel_patrol.py#L195-L201) 24h 自動發布硬寫舊門檻 `score >= 80`、無發布前檢查清單，且寫錯欄位 `publish_at`（而非 SSOT 欄位 `publish_date`）。
  3. [content_handler.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/content_handler.py#L79-L85) 手動核准未寫入 `publish_date`。
  4. [BlogPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/BlogPage.tsx#L10-L13) `new Date(null)` 靜默轉成 `1970/1/1`。

### 1.3 Telegram 星環 Daily 事實誤判
- [report_context.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/report_context.py#L169-L182) 僅送最新 4 篇（`blogs[:4]`）且未區分 `review` 與 `changes_requested`，導致 LLM 把已被退回修改的 `2ec434fa`（聲活數位，`ai_score = 100`、`status = changes_requested`）誤寫為「Bob 須進行排程發布」。

### 1.4 虛假驗證根因（`twin_scout.py` 盲區）
- [twin_scout.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scout.py#L578-L582) 未涵蓋 `alice@archon.com` 與 `bob@archon.com`，對 `charlie@archon.com` 僅檢查 `h1, h2`（即使內容區 403／轉圈也會誤判通過），也未檢查 `/blog` 的 `1970/1/1` 與 Console/Network 403/500。

---

## 2. 分波次架構收斂計畫（SSOT / DRY，不打補丁）

### Wave 1｜公開 Blog 品質門禁閉環與歷史垃圾清理
1. **雲端 SQL `migration/20261218_phase_6_11_blog_and_rbac_cleanup.sql`**（由使用者於雲端 Supabase 執行）：
   - 將 3 篇現行門禁不及格舊稿（`bc96084c`、`00f7c7ee`、`74af9f4b`）下架（`status = 'archived'`），立即從公開 `/blog` 移除。
   - 同步校正 `profiles` 中仍掛人類角色的 AI Bot（視後端指派相容性確認後寫入）。
2. **單一發布前門禁（複用 `GuardrailService.score_b2b_article` + `BlogQualityConfig`，不造新輪子）**：
   - [sentinel_patrol.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/scheduler/jobs/sentinel_patrol.py#L183-L215)：移除硬寫的 `score >= 80` 與錯欄位 `publish_at`。自動發布前透過 `cfg = load_settings_model(BlogQualityConfig, supabase)` 動態讀取 [BlogQualityConfig.blog_min_send_score](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/blog_quality_settings.py#L9)（**嚴禁硬編碼 `85` 或 `80`**），強制驗證：① `GuardrailService.score_b2b_article(..., config=cfg) >= cfg.blog_min_send_score`；② `image_url` 非空；③ 通過時寫入 `publish_date`（SSOT）；不通過則記錄 `WARNING` log 並維持 `review`/`draft`，絕不放行上線。
   - [blog_generator.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_generator.py#L256-L259)：寫入 `blog_posts` 時補齊 `image_url`（複用既有封面生成／決定性 seed，不留 `None`）。
   - [content_handler.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/content_handler.py#L79-L85)：`approve` 時同步寫入 `publish_date = datetime.now(UTC).isoformat()`。
   - [BlogPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/BlogPage.tsx#L10-L13) 與 [BlogDetailPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/BlogDetailPage.tsx#L114)：`safeFormatBlogDate` 在 `null`/`undefined`/`""` 時回傳空字串或 fallback 至 `created_at`，杜絕 `1970/1/1`。

### Wave 2｜四角色（David / Charlie / Alice / Bob）前後端權限真對齊
1. **Charlie（`manager`）Control Center 權限邊界收斂**：
   - [auth_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/auth_api.py#L96)：`GET /api/auth/permissions` 改用既有 `verify_manager_role`（與 `admin_api.py:219` `GET /rbac/matrix` 對齊，唯讀權限清單），消除 `IdentityMatrix` 403。
   - [AdminPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/AdminPage.tsx#L38-L74)：依 `isOnlyManager` 隱藏 Admin 專屬分頁（`System Prompts`、`System Settings`、`Data Extraction`、`Blog Management`、`Document Versions`），只顯示主管具完整讀寫權限的 `User Management`、`System Health`、`Cost & Usage`、`Cognitive Analytics`。
2. **David（`system_admin`）移除過時 HF/Ollama 設定與重複併發**：
   - 移除 [AdminFallbackConfig.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminFallbackConfig.tsx)（HF/Ollama 備援已於 `a6d1be91` 移除），[AdminPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/AdminPage.tsx#L59-L64) 僅保留單一 [AdminSystemConfig.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminSystemConfig.tsx)，消除重複併發請求 `api_keys`。
   - [apiClient.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/services/api/apiClient.ts#L103-L104)：改為 `controller.abort(new Error('Request timeout (60s)'))`，避免無意義的 `signal is aborted without reason`。
3. **Alice（`sales`）& Bob（`marketing`）任務看板對齊 RBAC SSOT**：
   - [projects/ops.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/projects/ops.py#L162-L174)：不再硬寫角色名單，改查 `RBACService` 是否具 `task:read:team` 權限；具 `task:read:team` 時允許檢視團隊與未指派任務，與 [usePermission.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/auth/hooks/usePermission.ts#L18-L26) 一致。

### Wave 3｜Telegram 星環 Daily 事實校正
- [report_context.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/report_context.py#L169-L182)：依 `status` 明確標註可發布狀態——`review` 標為「待審核」、`changes_requested` 標為「已退回修改（不可排程發布）」、`draft` 標為 `未達 {blog_cfg.blog_min_send_score} 分草稿`（複用已載入的 `blog_cfg.blog_min_send_score`，不硬編碼數字），並避免截斷誤導總數。

### Wave 4｜測試與 Twin Scout 真實端到端門禁（零虛假驗證）
1. **同步更新既有單元測試**（不跳過、不降斷言）：
   - 後端：`tests/services/test_blog_generator_keywords.py`、`tests/server/services/test_wbr_report_context.py`、`tests/services/test_commercial_pipeline.py`、新增 `sentinel_patrol` 發布前門禁與 `projects/ops.py` `task:read:team` 斷言。
   - 前端：`BlogPage`（`null` 日期不顯示 `1970/1/1`）、`AdminPage`（`isOnlyManager` 分頁邊界）。
2. **強化 [twin_scout.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scout.py#L578-L582)**：
   - 納入四角色（`admin@archon.com`、`charlie@archon.com`、`alice@archon.com`、`bob@archon.com`），監聽網路 403/500 與 Console error，確認無卡死轉圈、無空殼看板、公開 `/blog` 無 `1970/1/1`。

### Wave 5｜永久防反彈物理門禁（把記憶寫進 `exit 1`，不靠人或 AI 記性）
為根絕「今天修好、明天又改壞；今天記得、明天又忘記」，將本次所有教訓固化為 **CI 與 `phase_audit.py` 必跑的確定性門禁**：
1. **FE↔BE 四角色 RBAC 契約測試（`python/tests/test_rbac_role_page_contract.py`）**：
   - 使用 FastAPI `TestClient` 實測 `system_admin`（David）、`manager`（Charlie）、`sales`（Alice）、`marketing`（Bob）四角色對應頁面會呼叫的每一支 API：
     - Charlie 進 `/admin` 呼叫 `/api/admin/users`、`/api/admin/rbac/matrix`、`/api/auth/permissions` 必為 `200`；越權寫入 Admin 專屬端點必為 `403`。
     - Alice / Bob 進 `/dashboard` 呼叫 `/api/tasks` 必依 `task:read:team` 正常回傳團隊任務，不得被角色硬編碼鎖死。
2. **Blog Schema SSOT 與發布門禁契約（`scripts/phase_audit.py` + `pytest`）**：
   - 於 `scripts/phase_audit.py` 加入靜態規則：禁止對 `blog_posts` 寫入分叉欄位 `publish_at`（強制唯一欄位 `publish_date`），違規直接 `exit 1`。
   - 契約測試斷言：`blog_generator` 產文必含非空 `image_url`、`content_handler` 核准與 `sentinel_patrol` 自動發布必寫 `publish_date`，且門檻動態讀取 `load_settings_model(BlogQualityConfig, supabase).blog_min_send_score`（測試須驗證修改 `BLOG_MIN_SEND_SCORE` 時門檻同步生效，杜絕任何硬編碼數字）。
3. **星環 Daily 上下文契約測試（`tests/server/services/test_wbr_report_context.py`）**：
   - 斷言 `changes_requested` 狀態在 `fetch_leads_context` 輸出中必定標註「已退回／不可排程發布」，杜絕再度誤判。
4. **補齊 GitHub Actions PR 門禁（[.github/workflows/dev-twins-pr-checks.yml](file:///Users/vincenta/GoogleKwok022/Archon/.github/workflows/dev-twins-pr-checks.yml)）**：
   - 現況 CI 只跑單測、沒跑專案稽核；補入 `scripts/phase_audit.py --offline`、`scripts/preflight_cross_container.py`、`scripts/preflight_telegram.py --dry-run`，任何 PR 未過直接擋下，不再靠 AI 自律。

---

## 3. 物理驗收門禁（全部實跑並檢附實證輸出）
1. **靜態與型別**：`uv run --directory python ruff check && uv run --directory python mypy src/`、`cd enduser-ui-fe && npx tsc --noEmit && npm run build`
2. **單元測試**：`uv run --directory python pytest`（受影響套件全綠）＋ `cd enduser-ui-fe && npx vitest run`
3. **跨容器與 Telegram 預演**：`scripts/preflight_cross_container.py`、`scripts/preflight_telegram.py --dry-run`、`make phase-audit`
4. **四角色端到端實測**：以 David / Charlie / Alice / Bob 真實帳號逐頁驗證，確認 0 個 403/500、0 個無止盡轉圈、`/blog` 無 `1970/1/1` 與無圖文章。
