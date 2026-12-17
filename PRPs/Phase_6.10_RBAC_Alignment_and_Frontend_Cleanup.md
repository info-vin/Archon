# Phase 6.10: RBAC 三方對齊、前端死碼清理與日系極簡化

> **狀態**：規劃中（待審核確認後實作；分支 `feat/phase-6.10-rbac-cleanup`）  
> **核心原則**：**不改 A 漏 B、不改 A 壞 B、不造輪子、不打補丁、嚴守 SSOT / DRY 與真實全量驗證**

---

## 1. 角色、帳號與權限三方實查對帳（無猜測）

實查雲端 Supabase `profiles`（10 筆）、`archon_roles_permissions`（7 筆）、前端 [usePermission.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/auth/hooks/usePermission.ts)、[App.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/App.tsx)、[MainLayout.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/components/layout/MainLayout.tsx) 與 [twin_scout.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scout.py)：

| 角色組 | 雲端真實帳號（`profiles`） | 目前發現的斷層（必須一起修） |
| --- | --- | --- |
| **系統管理員**（`system_admin`） | `David Howard`（`admin@archon.com`）、`Archon DevBot`（`archondevbot@archon.ai`） | `twin_scout.py:581` 誤寫 `dev.bot@archon.com`；`App.tsx` / `MainLayout.tsx` 混用 `role === 'system_admin'` 與 `hasPermission()` |
| **主管**（`manager`） | `Charlie Brown`（`charlie@archon.com`） | DB 與前端 `manager` 皆缺 `stats:view:own`，導致側邊欄隱藏 `/stats`，而 `StatsPage.tsx:23` 又自寫 `isManager` 打架 |
| **前線員工**（`sales` / `marketing`） | `Alice Johnson`（`alice@archon.com`）、`Bob Williams`（`bob@archon.com`） | DB `marketing` 含 `content:publish`（前端無）；**`/approvals` 與主管路由必須守 `user:manage:team`，不可誤用 `content:publish`** |
| **AI Bot**（`ai_agent`） | `Supervisor`、`Clockwork`、`Archon MarketBot`、`Archon Librarian`、`Archon POBot` | `Archon POBot` 在 `profiles` 的 `role` 為 `'agent'`，但 DB 與前端權限表僅定義 `'ai_agent'` |

---

## 2. 執行波次（嚴格依序、不改 A 漏 B）

### Wave 1｜帳號與權限 SSOT 三方對齊
1. **產出雲端 SQL `migration/20261217_phase_6_10_rbac_alignment.sql`**：
   - 將 `pobot@archon.ai` 的 `role` 由 `'agent'` 對齊為 `'ai_agent'`；
   - 為 `archon_roles_permissions` 的 `manager` 補入 `'stats:view:own'`；
   - 盤點並清理確定無任何前後端使用的死權限字串（需先全域 `grep` 後端 `rbac_service.py` / API 路由確認）。
2. **修正 `scripts/twin_scout.py:581`**：將 `dev.bot@archon.com` 改為 `archondevbot@archon.ai`。
3. **統一前端權限門禁與消除硬寫分叉**：
   - [usePermission.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/auth/hooks/usePermission.ts) 的 `manager` 補齊 `'stats:view:own'`；
   - [IdentityEditUserModal.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/admin/components/IdentityEditUserModal.tsx#L8-L12) 同步對齊（移除自建硬寫或共用 `PERMISSION_SETS` SSOT，杜絕第三份權限表）；
   - [App.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/App.tsx) 的 `/admin` 改由 `ControlCenterRoute`（`hasPermission('user:manage') || hasPermission('user:manage:team')`）保護，確保 `Charlie`（`manager`）能進入 `AdminPage` 的 `isOnlyManager` 模式而不被 `AdminRoute` 擋掉；`/approvals` 守 `hasPermission('user:manage:team')`；
   - [MainLayout.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/components/layout/MainLayout.tsx) 側邊欄全面單一走 `hasPermission()`（移除混寫 `role === ...`）。

### Wave 2｜安全除草與重複元件收斂（減 ~550 行、0 破壞）
1. **刪除 0 引用死檔案**（已實查連測試與 `twin_scout.py` 皆 0 引用）：
   - `enduser-ui-fe/src/features/manager/components/ContentReviewPanel.tsx`（`170L`）
   - `enduser-ui-fe/src/features/manager/components/DevOpsProposalList.tsx`（`80L`）
   - `enduser-ui-fe/src/features/manager/components/PerformancePulseChart.tsx`（`57L`）
   - `enduser-ui-fe/src/components/SourceBadge.tsx`（`33L`）
2. **刪除重複 AuthContext**：
   - 刪除舊 `enduser-ui-fe/src/features/auth/contexts/AuthContext.tsx`（`80L`）與 `AuthContext.test.tsx`（`80L`），全站統一使用 `@/hooks/useAuth`。
3. **合併雙胞胎 `TokenUsageTable.tsx`（DRY）**：
   - 保留單一 `components/TokenUsageTable.tsx`（或 `features/admin/components/TokenUsageTable.tsx`），讓 `TeamManagementPage`、`AdminCostDashboard`、`SystemHealthDashboard` 共用同一支元件。

### Wave 3｜內部 7 頁整併為 4 頁（根除 `6,217` 行重複碼）＋ 對外日系極簡化
1. **內部頁面真正整併（7 頁 → 4 頁，不打補丁、不留疊床）**：
   - 實查確認 [AdminPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/AdminPage.tsx) 原生已內建 `isOnlyManager` 雙模式（`Manager Control Center` vs `Admin Control Center`），且已包含 `SystemHealthDashboard`、`AdminCostDashboard`、`IdentityMatrix`、`PromptManagement`。
   - **因此 `/nexus`（`217L`＋`nexus/` 整組）與 `/team`（`194L`＋`features/team/`）與 `/stats`（`146L`）屬於完全重複造輪子**：
     - **保留 4 頁**：
       1. **`/dashboard`**：日常任務看板（併入原 `/stats` 的個人完成數摘要，移除獨立 `/stats` 頁）；
       2. **`/approvals`**：主管與管理員的 Web 備援審核收件匣（維持 `features/manager/` 中僅存的審核 hooks/components）；
       3. **`/admin`**：唯一系統與團隊控制中心（`Charlie` 以 `isOnlyManager` 進來看團隊/健康/成本，`David` 看全部設定；需要時可將 `EthicsAuditPanel` 收斂進 `/admin` 分頁）；
       4. **`/settings`**：個人帳號設定。
     - **移除並重導向**：刪除 `ManagerNexus.tsx`（含 `features/manager/components/nexus/` 與 `ManagerNexus.test.tsx`）、`TeamManagementPage.tsx`（含 `features/team/`）、`StatsPage.tsx`，並於 `App.tsx` 將 `/nexus`、`/team`、`/stats` 統一 `<Navigate to="/admin" />` / `<Navigate to="/dashboard" />`；
     - **強制同步 `twin_scout.py`、`twin_scenarios` 與測試**：將 `scripts/twin_scout.py:579` 與 `scripts/twin_scenarios/04_persona_workflows/charlie_approval_guard.yaml:22` 的 `/nexus` 同步改為 `/admin`，並同步清理 `ManageMemberModal.test.tsx` / `NexusFooter.test.tsx` / `ManagerNexus.test.tsx` 等已移除頁面的測試與無用 `stats.ts` 端點。
2. **對外門面（`PublicLayout` ＋ `/landing`、`/solutions`、`/blog`）**：
   - 統一為繁體中文導覽（移除 `Home / Solutions / Blog` 與中文混搭）；
   - 套用 **Sansan（不對稱留白 *Ma*）＋ Bakuraku（3 秒痛點聚焦與「Not-To-Do List」）** 重構首屏與方案頁，對內 4 頁統一套用 **SmartHR / freee Vibes** 細線高對比樣式。

---

## 3. 驗收門禁（零虛假驗證）
1. **TypeScript 與建置**：`cd enduser-ui-fe && npx tsc --noEmit && npm run build`（0 錯誤）
2. **前端全量測試**：`cd enduser-ui-fe && npx vitest run`（全數通過，不得新增 skip）
3. **全域稽核**：`make phase-audit` Exit 0
4. **權限實測**：以 `David`（`system_admin`）、`Charlie`（`manager`）、`Alice/Bob`（`sales/marketing`）四種角色驗證路由與側邊欄顯示 100% 符合預期。
