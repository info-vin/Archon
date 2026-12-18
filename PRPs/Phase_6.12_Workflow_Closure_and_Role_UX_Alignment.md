# Phase 6.12: 四角色真實操作動線閉環、職責分流與後台壞按鈕根除

> **狀態**：實作與端到端驗證中（分支 `fix/phase-6.11-role-blog-truth`）  
> **核心原則**：**零硬編碼、複用既有 SSOT（`normalize_agent_identity` / `ProfileService` / `WBRBenchmarkConfig`）、不造輪子、不改 A 壞 B、真實角色操作驗證**

---

## 1. 四角色操作動線斷點（由雲端實查與前端互動追蹤確認）

1. **Alice（`sales`）/ Bob（`marketing`）看板混亂與 UUID 亂碼**：
   - `archon_tasks` 現有 47 筆任務中 46 筆為歷史 `done`、且業務／行銷／主管日報混在一起；`query_logic.py` 直接回傳 DB 的 UUID 字串（`a11ce000-...` / `f0f00000-...`），導致非主管角色（`userMap = {}`）在 [ListView.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/dashboard/components/ListView.tsx#L86) 看到整排亂碼 UUID。
2. **Bob 退回改稿（`changes_requested`）無任務閉環**：
   - 文章退回後（如 `2ec434fa` 聲活數位）只改 `blog_posts.status = 'changes_requested'`，未建立待辦改稿工單，導致無人接手。
3. **已歸檔文章（`status = 'archived'`）仍計入星環 Daily 報告**：
   - 雲端已將 3 篇舊稿標為 `archived`，但 [report_context.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/report_context.py#L115) 未排除 `archived`。
4. **Charlie / David 後台壞按鈕與 `1970/1/1`**：
   - [IdentityMatrixRow.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/IdentityMatrixRow.tsx#L55-L61) 對 Charlie 未隱藏 `Edit`；且前端 [auth.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/services/api/auth.ts#L131) 呼叫 `PATCH /api/admin/users/{id}`，後端 [admin_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/admin_api.py#L188) 缺對應 `PATCH` 端點（David 點儲存亦 404/405）。
   - [AdminContentManager.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminContentManager.tsx#L23-L45) 的 `NEW POST` 導向不存在的 `/admin/editor/new`（404），且它與 [AdminCorrectionAnalytics.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminCorrectionAnalytics.tsx#L8-L11) 對 `null` 日期仍渲染 `1970/1/1`。

---

## 2. 收斂實作項目（SSOT / DRY）

1. **消除任務負責人 UUID 亂碼（複用 `shared_constants.normalize_agent_identity`）**：
   - 於 [query_logic.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/projects/tasks/query_logic.py#L101) 以 `normalize_agent_identity` 將 Agent UUID 正規化為易讀名稱（如 `MarketBot (Sales)`、`Supervisor (Group Chat)`），非 Agent 名稱維持原值。
2. **看板職責分流改走資料層 `TaskFeatureEnum` SSOT（零前端標題 Regex 猜測）**：
   - 於 [shared_constants.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/shared_constants.py#L56-L63) 擴充 `TaskFeatureEnum.SALES_FOLLOWUP` 與 `TaskFeatureEnum.CONTENT_MARKETING`，並在 `sales_radar_patrol.py`、`leads_patrol.py`、`telegram_command_handlers.py`、`telegram_executive_card.py` 建單源頭直接寫入 `feature`（歷史資料附 [20261218_phase_6_12_task_feature_ssot.sql](file:///Users/vincenta/GoogleKwok022/Archon/migration/20261218_phase_6_12_task_feature_ssot.sql) 回補）。
   - [useDashboardLogic.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/dashboard/hooks/useDashboardLogic.ts) 僅比對正規 `task.feature` 與 `task.assignee_id`（移除標題 Regex 補丁）。
3. **退回改稿真實重寫引擎閉環與排除 `archived` 污染**：
   - [blog_research_audit.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/blog_research_audit.py#L143-L220) 新增 `revise_rejected_blog_post`（由 [content_handler.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/content_handler.py#L90-L110) 退回時觸發）：直接依 `review_notes` 重寫原 `post_id`、經 `BlogQualityConfig` 雙層門禁評分後更新回 `review` 並重推 Telegram 審核卡（未達標則降為 `draft` 並推播失敗摘要，絕不建無執行器的假工單）。
   - [report_context.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/report_context.py#L115)：查詢 `blog_posts` 時加上 `.neq("status", "archived")`。
4. **修復 Admin / Manager 人員編輯與日期／404 死連結**：
   - [IdentityMatrixRow.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/IdentityMatrixRow.tsx) & [IdentityMatrix.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/IdentityMatrix.tsx)：`isReadOnly` 時隱藏列尾 `Edit`。
   - [admin_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/admin_api.py)：補齊 `PATCH /users/{user_id}`（`verify_admin_role`），複用 `ProfileService().update_profile` 並回傳 `{"profile": ...}` 對齊前端 `auth.ts`。
   - [AdminContentManager.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminContentManager.tsx) & [AdminCorrectionAnalytics.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/AdminCorrectionAnalytics.tsx)：移除 `/admin/editor/new` 404 按鈕，防禦 `null` 日期不再出現 `1970/1/1`。

---

## 3. 驗收標準
- 後端 `ruff`、`mypy`、`tia_tests.py --run`、`phase_audit.py --offline` 全過。
- 前端 `tsc --noEmit`、`vitest run`、`npm run build` 全過。
- 真實無頭瀏覽器／端到端驗證四角色畫面：無 UUID 亂碼、無 `1970/1/1`、無 404 死按鈕、Alice/Bob 預設聚焦各自職責、David `PATCH /api/admin/users/{id}` 真實可通。
