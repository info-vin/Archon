# Phase 6.1: 移除低效益 Marketing UI（`/marketing`、`/brand`、`/sales-cart`）

> **狀態**：規劃與全層級盤點完成（**尚未動代碼，待切新分支後執行**）
> **執行順序定位**：Step 1（減債止血） → 後續接 Step 2（拆 Bob / Alice / Librarian）→ Step 3（Telegram 美感升級）
> **核心原則**：不改 A 壞 B、不改 A 漏 B、不硬編碼、不造輪子、無虛假開發與驗證；執行前先切新分支，完成後執行完整門禁與 `code-review`。

---

## 0. 已確認邊界（保留 vs. 移除）

- **確定移除（功能已由 Agents 與 Telegram 互動卡片完全接手）**：
  1. `/marketing`（[MarketingPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/MarketingPage.tsx)）
  2. `/brand`（[BrandPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/BrandPage.tsx)）與 `/brand/editor/:id`
  3. `/sales-cart`（[SalesCartPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/SalesCartPage.tsx) ＋ [salesCartMachine.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/manager/machines/salesCartMachine.ts)）——該頁原本即為 `/marketing` 右滑短名單之配套購物車（`EmptyState` 直接導向 `/marketing`），且其 Pitch 生成／Promote／內容草稿已全由 Telegram 潛客卡片與 Agents 接手。
- **明確保留（不可誤刪）**：
  - 對外公開頁：`/solutions`（[SolutionsPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/marketing/SolutionsPage.tsx) 系列）與 `/blog`（`BlogPage.tsx`、`BlogDetailPage.tsx`）。
  - 內部管理頁：`ApprovalsPage.tsx`、`ManagerNexus.tsx`、`DashboardPage.tsx`。

---

## 1. 全層級物理盤點（已實查，零猜測）

### A. Frontend (`enduser-ui-fe/`)
1. **共用元件先搬移（防改 A 壞 B）**：
   - `SolutionsPage.tsx`、`SmartManufacturing.tsx`、`TechSpecs.tsx`、`ContentRenderer.tsx`、`solutionsConfig.tsx` 目前位於 `src/features/marketing/`，供給保留的公開頁 `/solutions`。
   - [BlogDetailPage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/BlogDetailPage.tsx#L7) 引用 `src/features/marketing/components/RAGCitation.tsx`。
   - **處置**：先將上述公開頁與 `RAGCitation.tsx`（含 `RAGCitation.test.tsx`）移出 `features/marketing/`（移至 `src/features/solutions/` 與 `src/components/common/`）並更新 import。
2. **頁面與模組刪除**：
   - 刪除 `src/pages/MarketingPage.tsx`、`src/pages/BrandPage.tsx`、`src/pages/SalesCartPage.tsx`。
   - 刪除 `src/features/manager/machines/salesCartMachine.ts`。
   - 刪除 `src/features/marketing/` 剩餘僅供 `/marketing` 與 `/brand` 使用的元件、Hooks、Machines 與測試。
3. **路由、導覽與導向清理（防改 A 漏 B）**：
   - [App.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/App.tsx#L89-L117)：移除 `/marketing`、`/brand`、`/brand/editor/:id`、`/sales-cart` 路由與對應 import。
   - [routes.ts](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/lib/routes.ts#L10-L12)：移除 `MARKETING`、`BRAND`、`SALES_CART`。
   - [MainLayout.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/components/layout/MainLayout.tsx#L91-L228)：
     - 第 91 行 Logo 連結：`user?.role?.toLowerCase() === 'marketing' ? "/brand" : "/dashboard"` 統一改為 `"/dashboard"`。
     - 第 111–126 行桌面側邊欄移除 `Sales Intel` (`/marketing`) 與 `Brand Hub` (`/brand`)。
     - 第 187、206 行移除 `location.pathname === '/brand'` 特殊樣式分支。
     - 第 219、226 行手機版底部導覽移除 `/marketing` 與 `/sales-cart`。
4. **前端測試對齊**：
   - 移除專測 `/marketing`、`/brand` 的測試：`tests/e2e/ai-teammate-workflows.spec.tsx`、`tests/e2e/rbac-brand-manage.spec.tsx`、`tests/e2e/sales-nexus-closure.spec.tsx`、`tests/e2e/content-marketing.spec.skip.tsx`、`tests/e2e/sales-intelligence.spec.skip.tsx`、`tests/playwright/ImagePicker.mbt.spec.ts`、`tests/playwright/VoiceScheduling.spec.ts`、`tests/playwright/PersonaWorkflow.mbt.spec.ts`。
   - **保留不動**：`ApprovalsPage.mbt.spec.ts`、`DailyExecutiveSummary.mbt.spec.ts`、`DynamicAgentGovernance.spec.ts`、`MainLayout.test.tsx` 與 `opsApi.test.ts`（`ops.ts` API 方法留待 Phase 6.2 再一併修剪）。

### B. Backend (`python/src/`)
1. **Telegram 死連結修正（防改 A 漏 B）**：
   - [telegram_bot_gateway.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_bot_gateway.py#L165)：將 `edit_url` 改傳 `None`（移除 `/brand` URL 組裝），使 [telegram_blog_handlers.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/telegram_blog_handlers.py#L116-L117) 不再產生指向已刪除頁面的「📖 後台編輯 ↗」按鈕。
   - **保留** `build_blog_card_payload(..., edit_url: str | None = None)` 介面參數，確保既有測試 [test_blog_generator_keywords.py](file:///Users/vincenta/GoogleKwok022/Archon/python/tests/services/test_blog_generator_keywords.py#L200) 不受影響。
2. **API 路由保守原則（不改 A 壞 B）**：
   - `python/src/server/api_routes/marketing_api.py` 中的 `/api/marketing/approvals*`、`/api/marketing/blogs*`、`/api/marketing/leads*` 仍被 `ApprovalsPage`、`BlogPage`、`ManagerNexus` 及多支後端測試使用，**Phase 6.1 暫不動 `marketing_api.py`**，留待 Phase 6.2 拆完 Bob 後再評估修剪。

### C. YAML（數位雙生場景與巡檢）
1. [scripts/twin_scout.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/twin_scout.py#L579-L580)：移除內部頁面巡檢清單中的 `/marketing` 與 `/brand`（保留第 39–40 行 `/#/solutions` 與 `/#/blog` 公開頁煙霧驗證）。
2. `scripts/twin_scenarios/` 中 6 支指向已移除路由的 YAML：
   - `02_stateful_daily/bob_market_report.yaml`（`/#/brand`）
   - `02_stateful_daily/check_workbench_video.yaml`（`/#/brand`）
   - `02_stateful_daily/alice_auto_fetch.yaml`（`/#/marketing` ＋ `/#/sales-cart`）
   - `04_persona_workflows/alice_hunter_mode.yaml`（`/#/marketing`）
   - `04_persona_workflows/alice_visit_log.yaml`（`/#/marketing`）
   - `04_persona_workflows/bob_pitch_generation.yaml`（`/#/marketing`）
   - **處置**：移除上述依賴已刪除 Web UI 的 YAML，避免 `make twin-simulator` 跑到死路由。

### D. Docker / Vercel / CI / Supabase
| 層級 | 實體檢查結果 | Phase 6.1 處置 |
| :--- | :--- | :--- |
| **Docker** | [docker-compose.yml](file:///Users/vincenta/GoogleKwok022/Archon/docker-compose.yml#L252-L275) 建置 `enduser-ui-fe` 供公開頁與管理頁使用 | **無需修改** |
| **Vercel** | [vercel.json](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/vercel.json) 為 SPA rewrite；`enduser-ui-fe/api/telegram.js` 為 Telegram 代理 | **兩者皆保留不動** |
| **CI** | [ui-health-check.yml](file:///Users/vincenta/GoogleKwok022/Archon/.github/workflows/ui-health-check.yml) + [web_health_check.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/web_health_check.py) 只檢查根網址 `200`；`dev-twins-pr-checks.yml` 跑 `tsc` / `lint` / `test:unit` | **無需修改** |
| **Supabase** | `leads`、`blog_posts`、`visit_logs`、`archon_settings`、`archon_tasks` 全為 Telegram 與後端排程共用表 | **不動 DB Schema、無需 Migration** |

---

## 2. 實作步驟（核准後切新分支執行）

1. **Step 0**：`git checkout -b refactor/phase-6.1-remove-marketing-ui`
2. **Step 1**：搬移 `SolutionsPage` 系列與 `RAGCitation` 並更新 `App.tsx` / `BlogDetailPage.tsx` import。
3. **Step 2**：刪除 `MarketingPage.tsx`、`BrandPage.tsx`、`SalesCartPage.tsx`、`salesCartMachine.ts` 與 `features/marketing/` 剩餘無用檔案；更新 `App.tsx`、`routes.ts`、`MainLayout.tsx`。
4. **Step 3**：修正 `telegram_bot_gateway.py` 的 `/brand` `edit_url`，並更新 `twin_scout.py` 與 `scripts/twin_scenarios/*.yaml`。
5. **Step 4**：清理過時的前端測試檔與未使用的 mock。

---

## 3. 反向檢查與物理驗證門禁（禁止虛假驗證）

1. **殘留引用掃描**：
   - `git grep -n -E "MarketingPage|BrandPage|SalesCartPage|salesCartMachine|features/marketing|/brand|/sales-cart" enduser-ui-fe/src/ scripts/ python/src/` 應為 **0 筆**有效殘留。
   - `git grep -n '"/marketing"' enduser-ui-fe/src/ scripts/` 應為 **0 筆**。
2. **公開頁與共用頁健全性檢查**：
   - 確認 `App.tsx` 仍正確掛載 `/solutions`、`/blog`、`/blog/:id`、`/approvals`、`/dashboard`。
3. **確定性品質門禁（實跑、不跳過）**：
   - 前端：`cd enduser-ui-fe && pnpm tsc --noEmit && pnpm run lint && pnpm run test:unit`
   - 後端：`uv run --directory python ruff check && uv run --directory python mypy src/`
   - 稽核：`python/.venv/bin/python scripts/phase_audit.py --offline`（於專案根目錄執行，或 `make phase-audit`）
4. **Code Review**：
   - 依 `.agents/skills/code-review/SKILL.md` 審查整份 `git diff`，確認無死碼、無硬編碼、無改 A 壞 B。
