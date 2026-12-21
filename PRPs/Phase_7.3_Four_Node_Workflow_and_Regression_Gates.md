# Phase 7.3　Archon 四機工作流與跨層回歸驗收 PRP

**狀態**　P0.1 本機提交 8f7bd66e，指定隔離回歸通過。478a3334 記錄正式稽核 0/5 通過、退出 1；根因待分流。其餘項目未結案。
**日期**　2026-12-21　**基準**　dev/twins @ 02a99fdd
**前置**　[Phase 7.2](Phase_7.2_Raspberry_Pi_104_Edge_Harvester.md) 的三日觀察仍獨立待驗。下列代碼為工作項目，並非已建立的 GitHub PR。

## 1. 實作順序與結案條件

按表列順序拆成可單獨審查的變更。P0.4 只做資料盤點，可並行。每項勾選前要有第 2 節的證據。優先級和執行順序分開，P2 必須先有 P1 的隔離環境及 P0.3 的本地持久資料。

| 待辦 | 實作位置與邊界 | A 必須達成 | B 必須保留或拒絕 |
|---|---|---|---|
| [ ] P0.1 驗收判定 | scripts/twin_scout.py 的角色結果、彙總、診斷與 CLI 出口；Makefile 對應入口 | 必要角色齊全且全部明確成功才回 0。缺資料、錯誤和未執行須可區分並阻擋通過 | 分別跑 audit、scenario、smoke；單角色逾時、空報告、預期 3 卻顯示 13 均不得誤放。合法 0、空態及預期拒絕仍能通過 |
| [ ] P0.2 跨層契約 | 擴充 test_phase_7_1_route_parity.py、test_phase_6_11_contracts.py 和 dev-twins-pr-checks.yml。沿用 OpenAPI 與既有 RBAC 來源 | 同一記錄從 UI 動作到 HTTP method、schema、權限、Service、隔離 DB 回讀，再刷新 UI | 兩個前端各列實際呼叫者。錯 method、缺欄位、無權限、標題存在但內容失敗必須被抓到；拒絕寫入的 DB 差異為零 |
| [ ] P0.3 Pi 保全 | 見第 7 節；先固定版本、分辨空頁及失敗、持久化，再啟用後續補送 | 斷網重啟後能列出所有已提交項、未完成頁及錯誤 | SSD 缺席不得退寫 SD；不得重複執行採集或跳過未知頁。此階段不自動重送結果不明的 POST |
| [ ] P0.4 mini 唯讀 | 見第 4 節；另存私人清單 | 可重現逐位元組相同比對和失敗清單 | 重疊共享、硬連結、未讀取項不得算成已確認節省；不刪檔 |
| [ ] P1.1 開發隔離 | 見第 6 節；先配置正式環境，再改 lifespan、Compose、Makefile | dev-core 僅 API、MCP，重載兩次無背景消費 | 隔離環境模擬正式模式啟動一次排程及 Worker；停用時 trigger-downstream 保留既有 503 |
| [ ] P1.2 成本 | 沿用 token_usage_service.py、下方查詢及試算表 | 同一期間分開核對 Codex、業務模型與電費 | 缺費率、缺事件或未知單價標待查；快取及訂閱內用量不可重複收費 |
| [ ] P2.1 防重與補送 | 見第 8 節；先部署服務端回執，再啟用 Pi 補送 | 同 ID 同內容重送只出現一份業務結果，重回原回執；同 ID 異內容拒絕 | 模擬落庫後丟回應、併發與部分成功。對帳 DB、下游次數與模型用量；未知外部扣費須列待查 |
| [ ] P3.1 OCR 去留 | 第 5 節的圖片試行，僅 01:00–06:30 | 先舉出 DOM 漏掉的實際 PNG 問題，才比較辨識與人工成本 | 無成對資料或無增益即記錄停做，不以模擬圖宣告線上有效 |

## 2. 如何證明改 A 有覆蓋 B

沒有一組測試可以保證所有未知行為。每個提交只對已列出的呼叫者、環境及案例作結論。Gemini、Codex 和人工修改共用本表，證據回填同一工作項，勿另建第二套規則。

1. **先定範圍**。從 PR 的 merge-base 到候選 SHA 用 git diff --name-status 找變更，再以 git grep 反查舊名、新名、路由字串、欄位、註冊點及間接事件。逐一登錄兩站 UI、API、DB、MCP、Agent、排程與 Telegram。未受影響要附查找範圍及理由；無法解析的動態呼叫是待查項。未提交變更、未追蹤檔另外看 git status --short。
2. **先證明檢查會失敗**。在隔離基準套用同一反例，記錄為何失敗；依賴缺失或無法啟動不能算重現。保留 B 的既有正例。候選版再跑相同案例，A 由失敗變成功、B 前後都通過。新增能力沒有舊版正例時，改用已知錯誤輸入驗證守門機制。
3. **故意漏一次 B**。在拋棄式副本只撤回 B 的必要變更或注入等價錯誤，例如保留前端舊欄位或讓一個角色逾時。同一門禁必須因預期原因失敗，恢復後才通過。對「正確拒絕」的測試，受測 CLI 應非零、驗證該退出碼的測試本身應通過。禁止在正式環境注入。
4. **獨立取證**。對同一筆測試資料核對請求、實際回應、持久狀態、畫面和副作用，不以 mock、截圖、成功文字或覆蓋率單獨結案。對比前後測項、skip、xfail、弱化斷言及實際 CI 工作目錄；無法執行的必要項標阻塞。版本換了必須重取受影響的證據。
5. **發布另驗**。只有隔離驗收完成才能提請發布；部署後記錄來源 SHA 與實際部署版本，線上只做授權範圍內的觀察。失敗停止放量，保留證據與已寫入資料，回復上個可用版本。線上未觀察不得標已驗。

| 工作項／案例 | 受影響 B | 基準結果 | 候選結果 | 故意漏 B 的結果 | 歸檔證據 | 結論 |
|---|---|---|---|---|---|---|
| P0.1 單角色逾時 | 報告、log_twin_diagnosis、程序退出碼 | 基準判定式錯誤放行 | 隔離測試退出 1 | 移除全員成功條件後測試失敗 | 下方重跑指令 | 角色實機待驗 |
| P0.2 欄位缺漏 | 兩站實際消費者、DB 回讀與刷新 | 未執行 | 未執行 | 未執行 | 待填 | 待驗 |

每個工作項沿用上表加列。證據含基準及候選 SHA、環境、角色、去識別資料 ID、命令、預期與實際、退出碼、通過／失敗／跳過數、CI run 或產物位置、未驗範圍。第一個可交付變更限定 P0.1，不混入產品功能。

### P0.1 驗收紀錄（02a99fdd → 8f7bd66e）

- 基準僅抽取實際判定式執行，Critical Failure 在兩條分支被歸成功，3 匹配 13。候選版由 Verdict 傳遞至報告、診斷參數、CLI 與 simulator。診斷寫入在測試使用 AsyncMock，不能證明正式 DB 已寫入。
- 獨立程序以記憶體副本將 aggregate 的全員成功條件替換成只查名單完整，timeout 測項因未拋 SystemExit 失敗（退出 1）。原檔重跑 19 passed、6 warnings、0 skipped。首次測得 6.11 Sentinel 失敗，修正兩個 lifecycle 讀取設定的 patch 位置並增加回傳值斷言，未修改正式評分。
- enduser-ui-fe 共 26 檔 84 passed，tsc、指定 Python 檔 Ruff、diff --check 通過。未跑全後端或 archon-ui-main。隔離 Chromium 對本機測試 DOM 接受 0 和 3、拒絕 13；YAML 等待 h1 成功，等待不存在的 h2 失敗。未執行會寫資料的角色劇本。
- 公開 smoke 獨立執行退出 0，四頁兩 API，未見破圖。合併測試曾沿用暫存 file URL 失敗，該次不列為正式結果。只確認當時公開環境可用，未部署或確認線上 SHA。正式 audit（補齊本機 `.env` 後）實跑仍退出 1（報告 `.twin/diagnostics/report_20261221_181748_830187.md`，已寫入 `archon_logs` ALERT）：
  - Charlie / David 已進入 System Health 檢查，5 秒內未見預期文字 `6 registered system entities`。報告未記錄實際顯示值或 API 回應，不能判定實際數量。
  - Alice / Bob 在指標檢查階段未找到 `scout-qualified` / `scout-published`。尚未取得 Vercel 部署 SHA；版本差異、角色可見性和資料請求失敗都需排查。離開登入頁不等同已核對角色。
  - `archondevbot@archon.ai`：`window.location.hash !== "#/auth"` 等待逾時（30000ms，未能確認是否為密碼不符或前端登入阻塞）。
  - 不得把密碼寫入 PRP。驗收前保持 P0.1 未勾選。
- audit 與 action 使用獨立瀏覽器環境。scenario 移除固定業務回應，必須確認隔離目標後再執行有寫入的流程。需要視覺判讀的劇本在缺判讀服務時會失敗。smoke 的 --public-only 不查 DB 或發送通知。

### P0.1 修正順序與防回歸條件（進行中：A/B 觀測完成、待進 C）

先做 A、B，保存原始失敗證據後再修 C–E，最後由 F 分環境驗收。沿用現有 Verdict、PageObserver（單一監聽器，已移除舊 `observe_errors`）、finish 和測試入口。

#### P0.1-A/B 證據完整性實跑結果（`report_20261221_184929_087852.md`，`Exit 1`）
- **版本證據**：`scout=56395e0b dirty=true digest=dc029aaf81e1 frontend=UNKNOWN (https://archon-enduser.vercel.app) api=UNKNOWN (https://chiawei6-myrmidon.hf.space) status=UNVERIFIED (frontend_sha_unknown, api_sha_unknown)`。
- **回歸測試**：`ruff` 通過、`pytest python/tests/server/test_twin_scout_verdict.py` **17 passed**（涵蓋 `API 500`、`API 200 DOM_NOT_RENDERED`、`PENDING`、`NOT_SENT`、`ABORTED`、`auth 400`、合法 `0` 與去敏防洩漏）。
- **五角色實際生命週期**：
  - `MANAGER`（`/admin`）：`supabase_auth:POST 200 (790ms)`、`supabase_rest:GET 200 /rest/v1/profiles (151ms, 224ms)`；`/api/sse/tasks` 曾 `ABORTED (60ms)` 後 `200 (220ms)`；**`/api/stats/system-overview` 為 `PENDING`**（同批 `/api/tasks`、`/api/projects`、`/api/admin/users`、`/api/admin/rbac/matrix`、`/api/auth/permissions`、`/api/stats/ai-usage` 皆仍在 `PENDING`）。
  - `ADMIN`（`/admin`）：`supabase_auth:POST 200 (229ms)`、`supabase_rest:GET 200 /rest/v1/profiles (144ms, 226ms)`；`/api/sse/tasks` 曾 `ABORTED (49ms)`；**`/api/stats/system-overview` 為 `PENDING`**（同批 `/api/sse/tasks`、`/api/tasks`、`/api/projects`、`/api/admin/users`、`/api/system/prompts`、`/api/stats/ai-usage`、`/api/system/logs/connectivity` 皆仍在 `PENDING`）。
  - `SALES`（`/dashboard`）：`supabase_auth:POST 200 (225ms)`、`supabase_rest:GET 200 /rest/v1/profiles (187ms, 458ms)`；**`/api/marketing/leads` 為 `NOT_SENT`**（同批 `/api/sse/tasks`、`/api/tasks`、`/api/projects` 仍在 `PENDING`）。
  - `MARKETING`（`/dashboard`）：`supabase_auth:POST 200 (238ms)`、`supabase_rest:GET 200 /rest/v1/profiles (94ms, 175ms)`；**`/api/blogs` 為 `NOT_SENT`**（同批 `/api/sse/tasks`、`/api/tasks`、`/api/projects` 仍在 `PENDING`）。
  - `AGENT`（`/auth`）：`stage=login_submit`；**`supabase_auth:POST 400 /auth/v1/token (201ms)`**，確認為 Supabase Auth 回傳 HTTP 400（而非前端導頁逾時）。
- **結論**：前次報告 `api_seen=[]` 的根因是請求仍在 `PENDING` 尚未回應。所有密碼、Token、Cookie 與 query string 均已去敏，未延長任何 Timeout 或降低斷言。

#### P0.1-B 根因分流結果（`2026-12-21 18:53–18:57 CST`，`report_20261221_185709_207440.md`，`Exit 1`）
- **版本證據**：`scout=a980706a dirty=true digest=c349a80877bb frontend=UNKNOWN (https://archon-enduser.vercel.app) api=UNKNOWN (https://chiawei6-myrmidon.hf.space) status=UNVERIFIED`。
- **HF 運行狀態與排程落差（未自動喚醒、未硬編碼時段）**：
  - `2026-12-21 18:53:28 CST`（`10:53:28 UTC`）實查 HF API：`chiawei6/myrmidon` 為 **`RUNNING`**（`domains: READY`，`sha: 4f1e7db8bc1875efabd48992ac315c4bf5932c6a`），`/health` 回 `200`（`0.671s`）。
  - GitHub Actions（`info-vin/Archon`）：`hf-restart.yml` 今日於 `2026-12-21T02:12:51Z`（`10:12:51 CST`）執行成功；**`hf-pause.yml` 最近一次排程停在 `2026-11-19T18:18:21Z`**。
  - **排程設定不一致**：`hf-pause.yml` 為 `17:19 CST`、`hf-restart.yml` 為 `07:21 CST`；`python/src/server/services/scheduler/jobs/patrol.py` 的 `is_hf_awake()` 預設為 `17:58 ~ 07:20 CST`。
  - 結論：**連續失敗並非 HF 休眠造成**，而是 HF `RUNNING` 狀態下受測 `/api/*` REST 端點於 5s 內均未回應。
- **前端載入依賴確認（未修改業務邏輯）**：
  - `DashboardPage.tsx`（L64–L73）在 `isLoading && sortedTasks.length === 0` 時提前回傳 Loading，`<RolePipelineBar />`（L205）要等 `useDashboardLogic.ts`（L59）的 `Promise.all([getTasks, getProjects, getEmployees])` 全部完成才會掛載，因此 `SALES` / `MARKETING` 的 `/api/marketing/leads` 與 `/api/blogs` 維持 `NOT_SENT`。
  - `RolePipelineBar.tsx`（L69）內部使用 `Promise.allSettled(tasks)`（但 `.catch(() => undefined)` 靜默吞錯，留待 P0.1-E）。
  - `SystemHealthDashboard.tsx`（L42–L48）使用 `Promise.all` 包覆 5 個 `safeFetch`（`overview`, `ai`, `logs`, `xp`, `recent`），全部完成後才關閉 Loading 顯示 `registered system entities`。
- **`elapsed_ms` 實測耗時（沿用 `PageObserver.pending_summary()` `started_at`）**：
  - `MANAGER`（`/admin`）：`/api/tasks (5035ms)`、`/api/projects (5034ms)`、`/api/admin/users (5034ms, 5027ms)`、`/api/admin/rbac/matrix (5027ms)`、`/api/auth/permissions (5027ms)`、`/api/stats/system-overview (5003ms)`、`/api/stats/ai-usage (5003ms)` 均 `PENDING`。
  - `ADMIN`（`/admin`）：`/api/sse/tasks (5170ms)`、`/api/tasks (5033ms)`、`/api/projects (5033ms)`、`/api/admin/users (5033ms)`、`/api/system/prompts (5033ms)`、`/api/stats/system-overview (5004ms)`、`/api/stats/ai-usage (5004ms)`、`/api/system/logs/connectivity (5004ms)` 均 `PENDING`。
  - `SALES` / `MARKETING`（`/dashboard`）：各自發出重複的 `/api/tasks (5001ms, 5000ms)` 與 `/api/projects (5001ms, 5000ms)` 及 `/api/sse/tasks (5299ms / 5264ms)` 均 `PENDING`；`/api/marketing/leads` 與 `/api/blogs` 因此為 `NOT_SENT`。
  - `AGENT`（`/auth`）：`supabase_auth:POST 400 /auth/v1/token (171ms)` 且 `/api/sse/tasks` 在登入頁仍 `PENDING (29827ms)`。**已獨立列入 P0.1-C，不猜測密碼錯誤。**
- **回歸測試**：`ruff` 通過、`pytest python/tests/server/test_twin_scout_verdict.py` **17 passed**（含 `pending_summary()` `elapsed_ms` 斷言）。

| 待辦 | 修改位置與做法 | 必須攔截的反例和相鄰功能 |
|---|---|---|
| [ ] A 先辨識受測版本 | 已補 `probe_versions`（含 `git_dirty`、`scout_digest`），未知阻擋簽核。尚待前端/API 端點提供實際建置 SHA。 | 故意使用缺新版指標的舊前端，應報版本不符。版本未知可做診斷，但不得簽核。不可從本機 ahead 數推論線上版本。 |
| [x] B 保存第一個失敗 | 已統一為單一 `PageObserver`（覆蓋 `request`/`response`/`requestfailed`/`pending`/`aborted` 及 Supabase Auth/REST + Archon API），區分 `NOT_SENT`/`PENDING`/`FAILED`/`SUCCEEDED`/`DOM_NOT_RENDERED`。 | 注入 API 500、API 200 缺 DOM、PENDING、NOT_SENT、ABORTED、Auth 400、合法 0 及去敏防洩漏皆已通過 17 項回歸測試。 |
| [ ] C 核對登入身分 | audit 和 YAML auth 共用登入完成判定，以既有登入回應及目前使用者資料核對帳號與角色。每個測試身分從執行環境取設定，先確定 DevBot 是否允許互動登入。 | 導向成功但身分錯誤、登入被拒、仍停留登入頁須分別報錯。不能自動略過 DevBot 或推定密碼錯誤。 |
| [ ] D 核對管理頁 | Charlie、David 取該頁實際 GET /api/stats/system-overview 回應。先驗 HTTP、schema、業務狀態，再比 active_agents 全部筆數與註冊數、active 子集與活動數。另以受測後端同版本註冊來源核對 ID 集合，避免 UI 與 API 同錯。 | stats_api.py 例外可能回 200、unknown、空陣列，應判失敗。合法零值、同數量但不同 ID、3 對 13 分開驗。不可硬填 6 或只核對字串。 |
| [ ] E 核對兩條業務管線 | RolePipelineBar.tsx 的 leads、visit logs、blogs 分別呈現載入、合法空態、錯誤及重試；沿用現有 API。Scout 依角色、篩選與分頁比對同一次 UI 請求及指標；資料庫對帳使用相同範圍。 | Alice 拜訪紀錄失敗不應隱藏有效商機；Bob 文章讀取失敗不得顯示為零。必要 API 失敗、無權限隱藏及預期空陣列各自驗證。 |
| [ ] F 分環境結案 | 擴充 python/tests/server/test_twin_scout_verdict.py 與現有前端合約測試，接入 dev-twins-pr-checks.yml。隔離環境重現、修正、刻意撤回 B、還原後重跑。再以版本可追溯的正式環境執行五角色唯讀稽核。 | CI 需留反例失敗與恢復成功證據。正式 5/5、無必要項跳過、報告與診斷一致、退出 0 才勾選。公開 smoke 或本機通過不能替代正式驗收。 |

#### P0.1-B1～B4 細項優先順序（基準 `7bccfaba`）

| 編號 | 工作 | 優先級 | 狀態 |
|---|---|---|---|
| P0.1-B1 | 確認前端實際 API 目的地（記錄去識別化 destination hostname、method、path、resource_type） | P0 | 已驗證：Vercel 正式建置直連 `chiawei6-myrmidon.hf.space` 與 `wnfvkubtvjiggovrymwz.supabase.co` |
| P0.1-B2 | 區分瀏覽器排隊、連線、等待回應及下載（`request` / `response` headers / `requestfinished` / `requestfailed` + `timing`） | P0 | 已驗證：Supabase Auth/REST 均完成 `requestfinished`（`wait_ms=71–802`, `download_ms=29–71`）；所有 Archon REST API 於 5000–5038ms 均未收到回應標頭 |
| P0.1-B3 | SSE 與一般 REST 分開觀測（獨立記錄 `/api/sse/*` 連線建立、HTTP 回應與 welcome event） | P0 | 已驗證：`MANAGER` SSE 收到 `200 (225ms)` 與 `welcome=True`；其餘 4 角色 SSE `welcome=False`；登入頁 `/#/auth` 即開 SSE 且 `AGENT` 停留 `29833ms` |
| P0.1-B4 | 查明 `tasks`、`projects` 重複請求來源（重複掛載、`user` dependency 或 Scout 二次導航） | P0 | 已觀察到重複，觸發來源待驗證。四角色各有兩次 profiles，耗時差不能證明觸發順序。MANAGER 的 admin/users 須獨立追蹤。 |
| P0.1-C | AGENT Auth 400 與角色驗證（禁止猜測密碼） | P0 | `AGENT` 已確認依 `b9cd6aaf` 刻意排除出 `auth.users`（`scripts/init_db.py`），已改為非互動驗證（`verify_agent_account_non_interactive`） |
| P0.1-D | API、DOM、註冊資料對帳 | P0 | 待辦 |
| P0.1-E | 解決前端載入耦合及靜默吞錯 | P0 | 待辦 |
| P0.1-F | 完整回歸與正式驗收 | P0 | 待辦 |

#### 部署前驗收順序（先解決 SHA 簽核，再處理 payload）

| 編號 | 工作 | 驗收條件 | 狀態 |
|---|---|---|---|
| P0.1-A1 | 部署 SHA 契約 | 兩端來源版本可追溯（後端 `/health` 讀 `ARCHON_BUILD_SHA`、`deploy_to_hf.sh` 注入；前端 `vite.config.ts` 產出 `/version.json`） | 進行中 |
| P0.1-A2 | 防止錯誤簽核 | 未知、錯誤格式（非 7–40 碼 hex）、錯版均被 `probe_versions` 阻擋（`version_ok=False`） | 進行中 |
| P0.1-F1 | 回歸缺陷追蹤 | 每項修復具備修復前失敗及修復後通過證據 | 待辦 |
| P1 | Tasks payload 瘦身 | 同批資料比較 bytes、耗時及完整性 | 待辦 |
| P1 | 跨功能回歸 | 列表、詳細、編輯、MCP 全部驗證 | 待辦 |

#### P0.1-B1～B4 實跑證據（`2026-12-21 19:03:55 CST`，`report_20261221_190355_724535.md`，`Exit 1`）
- **版本證據**：`scout=7bccfaba dirty=true digest=f26fb5d1a090 frontend=UNKNOWN (https://archon-enduser.vercel.app) api=UNKNOWN (https://chiawei6-myrmidon.hf.space) status=UNVERIFIED`。
- **回歸測試**：`ruff` 通過、`pytest python/tests/server/test_twin_scout_verdict.py` **18 passed**（新增 SSE/REST 分離、`welcome` 與 `requestfinished` timing 測試）。
- **目的地與耗時**：
  - `MANAGER`：`GET /api/tasks (5032ms)`, `/api/projects (5032ms)`, `/api/admin/users (5032ms, 5031ms)`, `/api/admin/rbac/matrix (5031ms)`, `/api/auth/permissions (5031ms)`, `/api/stats/system-overview (5003ms)`, `/api/stats/ai-usage (5003ms)`, `/api/system/logs/connectivity (5003ms)`, `/api/stats/agent-xp (5003ms)` 皆為 `archon_api@chiawei6-myrmidon.hf.space` `PENDING`；`sse=(welcome=True, aborted=1, 200 in 225ms)`。
  - `ADMIN`：9 筆 `archon_api@chiawei6-myrmidon.hf.space` 皆 `PENDING (5004–5038ms)`；`sse=(welcome=False, aborted=1, pending 5132ms)`。
  - `SALES` / `MARKETING`：重複 `GET /api/tasks (5001ms, 5000ms)` 與 `/api/projects (5001ms, 5000ms)` 皆 `PENDING`；`/api/marketing/leads` 與 `/api/blogs` 維持 `NOT_SENT`；`sse=(welcome=False, aborted=1)`。
  - `AGENT`：`supabase_auth@wnfvkubtvjiggovrymwz.supabase.co:POST[fetch] 400 /auth/v1/token (165ms) timing={'wait_ms': 107, 'download_ms': 56}`（獨立保留給 P0.1-C）；`sse=(welcome=False, aborted=1, pending 29833ms)`。
- **未修改任何前後端業務邏輯、未放寬任何 Timeout/斷言。**
**HF 日誌對帳（未結案）**

讀取 Space 的 logs/run 串流兩次，均為 HTTP 200，取得 690 行後讀取逾時。第二次以每行首個日期時間比對 2026-12-21 11:02:40–11:03:55 UTC，8 行符合，其中 1 行含 /api/。全部 690 行均未匹配 /api/tasks、/api/projects、/api/stats/system-overview。串流未保證涵蓋所有入口事件，不能判定 FastAPI 未收到請求。Scout 的 welcome 取自 console 字串，不能代表 REST 成功。

**下一輪驗證**

1. 同版同角色比較登入後自然導覽與 Scout 額外 goto。記錄掛載次數、SIGNED_IN 的 syncIdentity 與 login 的 setUser、物件參考是否變動、effect 與請求開始順序。逐一隔離變因，驗證切換帳號、角色或專案仍會刷新。
2. 對照瀏覽器 OPTIONS、GET 與服務端入口、回應開始、完成事件。優先沿用既有 request ID，缺少關聯證據時維持未判定。禁止記錄 token 或請求本文。

**受控 A/B 實驗與 HF 直接探測證據（`2026-12-21 19:17 CST`，未修改業務邏輯）**

- **直接 `curl` 探測 `https://chiawei6-myrmidon.hf.space`（不經瀏覽器）**：
  - `OPTIONS /api/tasks`：`HTTP/2 200`，`access-control-allow-origin: https://archon-enduser.vercel.app`（非 CORS 阻擋）。
  - `GET /api/tasks`（未帶憑證）：`401`，`time_starttransfer=8.426s`。
  - `GET /api/stats/system-overview`（未帶憑證）：`401`，`time_starttransfer=0.648s`。
- **Arm A（自然登入 `extra_goto=False`，`alice@archon.com`，觀察 12s）**：
  - `1963ms`：`GET /rest/v1/profiles` **同時發出 2 次**（`useAuth.tsx` `SIGNED_IN → syncIdentity()` 與 `login()` 雙路徑，且 `login()` 切換 `loading` 會卸載重掛 `children`）。
  - `2126ms`：第 1 筆 `profiles` 200 → `2136ms` `NAV /dashboard` → **`2165ms` `GET /api/tasks` + `GET /api/projects`（第 1 批）**。
  - `2254ms`：第 2 筆 `profiles` 200 → **`2256ms` `GET /api/tasks` + `GET /api/projects`（第 2 批，相隔 2ms）**。
  - `9330ms`：`projects` 200（`7165ms`）；`9546ms`：`tasks` 200（`DONE 9996ms`，`7831ms`）。
  - `10047ms`：`<RolePipelineBar />` 才掛載並發出 `GET /api/marketing/leads` 與 `GET /api/visit-logs`。
  - `11593ms`：第 2 批 `projects` 200（`9337ms`）。
- **Arm B（Scout 額外 `goto /#/dashboard`，`extra_goto=True`，觀察 12s）**：
  - `904ms`：`GET /rest/v1/profiles` 同時發出 2 次，分別於 `1020ms`、`1093ms` 完成（均早於 `1109ms` `/dashboard` 掛載完成），該次僅發出 **1 批** `tasks`/`projects`（`1111ms`）。
  - `7345ms`：SSE 200（`6319ms`）；`7349ms`：`tasks`/`projects` 200（`DONE 7988–8004ms`，`6877–6893ms`）。
  - `8047ms`：發出 `GET /api/marketing/leads` 與 `GET /api/visit-logs` → `12263–12509ms` **均回 `200`（`4461–4462ms`）**。
- **本輪證實的事實（不含推論）**：
  - 重複 `tasks`/`projects` 在 **Arm A（無額外 `goto`）** 已完整重現，直接與第 2 筆 `profiles` 200 相隔 2ms 觸發；並非 Scout 額外導航造成。
  - 受測 `archon_api` 端點**實際可回 `HTTP 200`**，但本輪回應耗時達 `4.5–9.3s`（未認證 `401 /api/tasks` 亦達 `8.426s`），加上 `DashboardPage` 需等 `Promise.all` 完成才發出 `marketing/leads`（`t=8.0–10.0s`），因此 5000ms Playwright 斷言會於回應抵達前截斷。
  - 未修改 `user` dependency、未延長 Timeout、未重構 SSE；`MANAGER` `/api/admin/users` 重複、FastAPI 單一端點高延遲成因（如 `401 /api/tasks` 耗時 8.4s）與 `AGENT` Auth 400（P0.1-C）仍待各自排查。


從專案根目錄重跑本次主要檢查：

```bash
python/.venv/bin/python -m pytest python/tests/server/test_phase_6_11_contracts.py python/tests/server/test_phase_7_1_route_parity.py python/tests/server/test_twin_scout_verdict.py -q -o addopts= --tb=short
pnpm --dir enduser-ui-fe run test:unit
pnpm --dir enduser-ui-fe exec tsc --noEmit
python/.venv/bin/ruff check scripts/twin_scout.py scripts/simulator_runner.py python/tests/server/test_twin_scout_verdict.py python/tests/server/test_phase_6_11_contracts.py
python/.venv/bin/python scripts/twin_scout.py --mode smoke --public-only
```

## 3. 近 30 天補丁追溯與共同驗收（P0）

台北 11/22 00:00 到 12/21 當前 02a99fdd。以下指令列出非合併提交及涉及檔案。215 筆中 54 筆主旨以 fix: 或 fix( 起頭，25.1%。PRPs/ 內 190 個不同 Markdown 路徑含封存移動。以下按風險抽查，未逐份完成驗證。fix 可能是既有缺陷、整合或需求變更，不能據此判定回歸率、造假或是哪個模型造成。

```bash
git log --since='2026-11-22 00:00:00 +0800' --until='2026-12-21 23:59:59 +0800' --no-merges --format='@%h %s' --name-only 02a99fdd
git show 2cd747ea --stat
git show 800f96db --stat
```

| 歷史承諾及後續改動 | 現在能證明的事 | 每次同類改動必須補的證據 |
|---|---|---|
| [5.15](archive/phase_5.13_to_5.43/Phase_5.15_Bot_SSOT_and_A2A_Telegram_Gateway.md) ce66b78f → 441f0bcf → 88bdbdfa | PRP 記錄失效審批曾回 500，後續修復 | 正常、過期、重送各一次，核對回應及副作用次數 |
| [6.10](Phase_6.10_RBAC_Alignment_and_Frontend_Cleanup.md) 38530dcf → [6.11](Phase_6.11_Role_Alignment_Blog_Integrity_and_Report_Truth.md) 59719018 | 歷史上標題存在可能掩蓋內容 403；現有 test_phase_6_11_contracts.py 已有 TestClient 案例 | 四角色逐頁核對導覽、實際 API、資料或合法空態；拒絕案例不得改資料 |
| [7.1](Phase_7.1_Intelligent_SaaS_Architecture_and_Closure.md) 7068c750 → 2cd747ea | 後續修封面、照片卡同步、contacted 時間與 mocks | 同一 ID 從 Web 變更、重新整理、DB 回讀至 Telegram 最終狀態；同時檢查退修與禁止發布 |
| [7.2](Phase_7.2_Raspberry_Pi_104_Edge_Harvester.md) bc906a22 → 800f96db → 02a99fdd | 已定位 PITCH_CONTEXT_FIELDS、leads_patrol 查詢及 enrichment 提早返回；三日無重複及 429 仍未勾 | 已有網站但缺聯絡資料、完整資料、失敗重送，追至 pitch 輸出；單次成功不能代替三日觀察 |

### 優先變更現有驗收入口，不新增平行驗收框架

以下為基準 02a99fdd 的歷史問題與驗收要求，P0.1 進度以上方紀錄為準。原反例在 scripts/twin_scout.py 的 inspect_and_analyze 例外分支。單一角色逾時會回傳 Critical Failure；若整份報告沒有 PARITY_MISMATCH，audit 的 final_type 仍會寫 WORKFLOW_SUCCESS（約第 306–308、614–624 行）。這是靜態可追溯的誤判路徑，尚未以瀏覽器重現。修正時讓每個角色回傳明確狀態和證據，報告文字只用於顯示。驗收需保留「其餘角色正常，僅一個角色逾時」的失敗輸出與非零退出碼。

1. **scripts/twin_scout.py** 的 audit 路徑使用通用 selector，取 body 前 1000 字，再以 all(d in txt for d in digits) 判定。預期 3 可被頁尾 13 滿足。總結未見 PARITY_MISMATCH 字串即寫 WORKFLOW_SUCCESS。改成逐角色、逐指標定位可見元件，等必要 API 完成，比對具名欄位與精確值。禁止用 LLM 自述決定通過。403/500、缺角色、持續載入、空報告或缺快照均不得綠燈。預期拒絕需獨立案例。以「標題存在但 API 失敗」「3 對 13」「缺一角色」作負例，保留合法零值及空態正例。必要項失敗或未執行須非零退出。
2. **python/tests/server/test_phase_7_1_route_parity.py** 目前首個測項掃 enduser-ui-fe/src/services/api/*.ts 內指定 callAPI 路徑。保留路徑比對，從既有 FastAPI route/OpenAPI 增補 method、必填 request/response 與錯誤碼，動態路徑無法解析需列未覆蓋。不要另維護一份手寫路由表。業務欄位沿用 lifecycle service、lead_triage、PITCH_CONTEXT_FIELDS，入庫和畫面結果各自比對。避免只斷言 mock 被呼叫。
3. **.github/workflows/dev-twins-pr-checks.yml** 的 frontend job 工作目錄為 enduser-ui-fe。涉及 archon-ui-main 時必須獨立列出其驗證結果，共用合約變更檢查兩者。Makefile 的 audit-qa 有兩個 UI 和快速後端測試，但跳過整合；phase_audit.py 離線或缺 token 時會跳過雲端。不得將這些綠燈寫成已部署或正式 E2E 已過。沿用既有 phase-audit 和 cross-container-preflight，依變更範圍補證據。

## 4. Mac mini 大量重複檔盤點（唯讀）

2026-12-21 Finder 已掛載三個 SMB 共享。AppleSSD、vin 均回報 180 GiB、已用 138 GiB、可用 42 GiB，兩入口的 Desktop、Documents、Downloads 目錄 ID 及修改時間吻合；只走 vin 一份。a 回報 53 GiB、已用 153 MiB，頂層只見隱藏系統項目。此為卷容量，並非個人檔案總量。第一階段只盤點選定使用者資料夾，排除系統、隱藏項、套件、VM 及同步中雲端根目錄。私人清單在 M5 專案外，不放入版本庫。

2026-12-21 17:21 使用者提供的 DualMac 截圖顯示 Mac mini (Late 2012)、macOS Catalina、2.3 GHz 四核心 Intel Core i7、16 GB 1600 MHz DDR3。啟動卷名為 AppleSSD，名稱不足以確認實體磁碟類型、數量或容量。截圖證實當時能看到桌面，未提供 SSH 或檔案共享位置。先從現有桌面讀取主機名稱、帳號短名、網路位址及掛載卷，再選定要比較的資料夾。

2026-12-21 約 17:16 台北時間，M5 的 /Volumes 未見 mini 共享卷，現有 SSH 設定未找到可辨識的 mini 別名。Bonjour 短時觀察未見 SMB、SSH、AFP 或螢幕共享公告，Mac-mini.local 與 Macmini.local 均無解析結果。無法據此判定關機。尚無 mini 磁碟、檔案量或可回收容量讀數。需要實際本機主機名稱或 IP、既有連線方式和指定根目錄。保持現行 macOS，不啟用分享、不裝套件、不寫索引到 mini、不更動或刪除來源。

1. 取得連線後先列機型、OS、RAM、磁碟格式、卷容量、已用與可用量。先選一個使用者資料夾。跳過系統、資源庫、Time Machine、照片圖庫、套件、Git 物件庫、雲端未下載項及符號連結，不跨卷。所有錯誤和排除數要入報告。
2. 以既有 SSH 在原機串流讀取或經現有唯讀掛載由 M5 處理。清單和續跑索引只放 M5 專案外。按卷、檔案 ID 合併硬連結；共享協定不提供可靠 ID 時列為待查。先依邏輯大小分組，只有同大小多檔才讀首尾樣本，再對候選逐檔串流 SHA-256，最後逐位元組比較。單一讀取工作起步，避免旋轉碟大量隨機尋道。檔名相同不代表內容一樣。
3. 比對前後重查大小、ID 與修改時間，過程變動、權限不足、讀取失敗列待查。分開標記資源分支、擴充屬性與標籤差異。相似照片、轉檔與不同版本不列完全相同。APFS clone、稀疏檔與快照可能共享區塊，報告只列邏輯重複量，不保證實際釋放空間。
4. 交付欄位為群組 ID、每份路徑、大小、校驗狀態、日期、保留理由、差異、例外。先列最大 20 組供選擇保留根目錄。原件、唯一備份和關聯檔優先保留；無明確保留規則一律待審。清理是獨立階段，待使用者確認清單後才可動檔。

## 5. 版本比對與資源配置

在 repo 根目錄可重現本次範圍。origin/main 與 HEAD 各有 83、3131 個獨有提交，不能把上游差異全部算成本輪工作。

```bash
git rev-list --left-right --count origin/main...02a99fdd
git log --oneline 3fc9fd83..02a99fdd
git diff --shortstat 3fc9fd83 02a99fdd
git diff --stat 3fc9fd83 02a99fdd -- python/src/server/api_routes python/src/mcp_server docker-compose.yml scripts/grok_vm_lead_harvester.py
git log -5 --oneline 02a99fdd -- scripts/rpi_run_harvester.sh scripts/grok_vm_lead_harvester.py
```

10 個提交共 49 檔、+1732/-1230，含非採集功能。第四行限定範圍只有 internal_api.py、internal_leads_api.py、grok_vm_lead_harvester.py，合計 +343/-40。另有服務層改動。基線選在 104 存活檢查實作前。

| 提交 | 對部署的影響 |
|---|---|
| 447571b9、8c1a33c0 | Ollama 已有獨立 profile，MCP 已支援模組篩選，沿用現有機制 |
| e83ce9f3 | 既有 Pi 批次逾時修正，保留 180 秒及 stderr |
| bc906a22 | 拆出 internal_leads_api 與 contact_verifier，Pi 依賴 HTTP 合約 |
| 8d85c5df | 新增下游觸發與閘道重試，須防止重送引起重複處理 |
| 02a99fdd | 分頁輪詢、遠端 existing-urls 與動態總量，Pi 需配合 API 版本 |

### 配置與容量

1. M5 24 GB 用 VS Code、遠端 Codex 做跨檔改動，工具在本機執行。4-bit 權重下限按參數數目 × 0.5 byte 計，8B 約 3.73 GiB、14B 約 6.52 GiB，另計量化資訊、KV cache 與執行緩衝。依使用者實測排除兩者。Docker Desktop 先設 4 CPU、6 GiB VM 上限。這是試行預算，建置和穩態分開量。觀察 15 分鐘編輯、熱載入與一次典型請求，記錄 docker stats、活動監視器記憶體壓力與前後 swap。若容器 OOM 且主機壓力綠色可調至 8 GiB。若持續黃紅或 swap 持續增加，先停 Agents、瀏覽器任務及不用的 UI。Dockerfile.server 內含 Chromium 和 ffmpeg，映像大小不能當作常駐 RAM。
2. Pi 4 8 GB 沿用 Debian arm64、原生 venv、單一 cron 和 flock。09:30 Asia/Taipei 跑 104，僅呼叫 HF internal leads API。既有 Phase 7.2 記錄為 Python 3.13.5，保留採集器最小依賴，勿將整套後端鎖檔裝上 Pi。ext4 保留權限 600 的 .env 與 venv。現有 exFAT SSD 不支援該 venv 建立時需要的符號連結。
3. Mac mini 維持現行系統、磁碟和排程。當前只做重複檔案唯讀盤點，不部署 Archon、Linux、常駐服務或新 cron。
4. iPad M2 僅在 01:00–06:30 評估選用的本機辨識工作，未證實回報前不開發 worker。不安排 Ollama、模型基準測試或本機推理部署。

### 容量與成本決策

### 實際工作負載與 coding 分工

以 committer 時間 Asia/Taipei 12/15 零時至 12/21 當下為準，按提交逐筆計數，同一檔跨提交重算。51 筆非合併提交中 27 筆動到至少五檔，6 筆同時碰 API 路由和 Service，0 筆改 python/src/mcp_server/。含文件，不能當成模型成功率、工時或單一作者產能。e8474704 的 MCP 相關範圍改的是 Compose。

```bash
git log --since='2026-12-15 00:00:00 +0800' --until='2026-12-21 23:59:59 +0800' --no-merges --format='@%h' --name-only 02a99fdd | awk '/^@/{c++} /^python\/src\/server\/api_routes/{a[c]=1} /^python\/src\/server\/services/{s[c]=1} /^python\/src\/mcp_server/{m[c]=1} NF && !/^@/{f[c]++} END{for(i=1;i<=c;i++){if(f[i]>=5)x++;if(a[i]&&s[i])y++;if(m[i])z++} print c,x+0,y+0,z+0}'
```

- [M5](https://support.apple.com/en-ie/125405) 10 CPU、10 GPU、153 GB/s。對每 token 讀一次完整稠密 4-bit 權重的單序列解碼，理想記憶體頻寬上界約 8B 38、14B 22、32B 9.6 token/s。未扣 KV、解量化、其他程式搶頻寬，也不代表理解能力。32B 光權重約 14.9 GiB，與用滿 6 GiB 的 VM 合計約 20.9 GiB，尚未含系統與 IDE。不要讓本機推理占用五小時以上的編輯時段。四機記憶體不能直接相加。
- 跨 API、DB、併發、重試語意的任務交遠端 Astra，預設中等推理，需要追多條錯誤路徑時再調高。固定格式、搜尋、差異統計用 rg、Git、Ruff，無須推理。窄範圍文案或單檔調整才評估較輕模型。沿用既有 CI，不在 mini 複製一套規則。
- Gemini 與 Codex 共用下方交付條件。只統計已發生的開發工作，記每個需求首次驗收結果、漏改的消費端、回修分鐘、實付費用和可取得的 token，不額外重跑模型競賽。

### 三種用量不要混算

本機 Archon 的 12/21 Codex session 在 16:20:51 台北時間的單次累計快照，29 次計量事件只取最後值。輸入 1,484,682，其中已快取 1,363,355（91.83%），未快取 121,327，輸出 11,123（含 reasoning 126），合計 1,495,805。包括討論及規劃，不代表五小時寫碼，也無法證實整段使用單一模型。未複製對話內容。每個功能一條對話，保留穩定前綴，用 git diff 路徑與必要函式取代整份 PRP 重貼。監看未快取輸入與輸出，避免只看總量。

1. [Plus / Codex](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits) 依帳戶實際共享額度、訂閱與加購計費。記錄開工、午間、收工的餘額與重置時間。每日額度消耗除以有效工時才能判斷能否撐五小時，另記同期 ChatGPT 使用。
2. 假設相同組合全部按 [Astra 標準短上下文 API](https://developers.openai.com/api/docs/models/gpt-6.3-astra) 計價，無額外寫入費，則 (121327×8 + 1363355×0.40 + 11123×40)/1e6 = US$1.961。全未快取約 US$12.322。這是單筆樣本的敏感度分析，不能列入 Plus 支出或推估整月。
3. Archon 業務端依 services/token_usage_service.py 和 config.token_pricing。未知模型可能套預設單價，cost_usd 是估值。Phase 7.2 歷史 20 筆產生 15 筆 ALICE_LEAD_DECISION 和 2 筆 ALICE_HYDE_BASELINE 用量紀錄，沒有實際 token 總量。14 天記錄內平日 155–185 次、週一 397 次、3 次 429。保留 1a8910d6、232f6728 的既有 lead_triage、A:B 後才 infer_need，在服務端查重後再取必要的 baseline。先核對 baseline 快取與模型版本，不另設 Pi、iPad 評分。以下為待執行唯讀查詢，正式帳單以供應商為準。

```sql
select (created_at at time zone 'Asia/Taipei')::date as day_tw,
       provider, model, context_type, count(*) as records,
       sum(input_tokens) as input_tokens, sum(output_tokens) as output_tokens,
       sum(cost_usd) as estimated_usd
from token_usage
where created_at >= (date_trunc('day', now() at time zone 'Asia/Taipei')
                     at time zone 'Asia/Taipei') - interval '13 days'
group by 1,2,3,4 order by 1 desc, 5 desc;
```

### iPad OCR 的去留條件（P3，未執行）

要回答的問題只有一個：最終 PNG 有沒有丟失原稿的關鍵字、數字、日期或截斷頁尾，而且這些問題是否逃過現有 HTML 檢查？不讀 mini 私人文件，不用 OCR 比對重複檔，不把 OCR 當成前端 E2E。

1. 先查歷史實際成品與對應輸入是否成對可得。來源為 python/src/server/services/system/briefing_renderer.py 的 BriefingDeckPayload、render_briefing_html 和 render_html_pages_to_pngs。只取對應版型確實顯示的欄位。已有 DOM 能抓到的 overflow、缺字、日期錯誤先在原渲染端解決。缺成對素材或沒有 PNG 特有失敗案例就暫停。
2. 提案取 12 張去識別原圖（Swiss、Editorial、BMC 各 4），涵蓋繁中長標題、中英混排、數字百分比及小字頁尾。另製 12 張已標記錯誤的副本，分別截尾、漏行、改數值或日期，各 4 張。輸入 payload 和人工確認的可見文字為答案，按區域對照，僅正規化空白，數字、正負號、日期須精確。禁止把 OCR 自己的輸出當答案。
3. 僅用已可用的本機文字辨識。逐張記漏報、誤報、每張秒數、人工覆核時間、中斷能否續作。先做前景，另記鎖屏後能否完成，不假定 [iPadOS 背景排程](https://developer.apple.com/documentation/BackgroundTasks/BGProcessingTask) 會準時。台北時間 01:00 前不啟動，06:20 停領，06:30 停止；無法確保截止就只做有人操作的短批次。
4. 進下一階段的提案門檻為 12 個注入缺陷全抓、12 張正常最多誤報 1 張、比既有 DOM 檢查多抓至少 1 個真實成品問題，且傳輸加覆核時間低於原人工時間。小樣本不能推算生產準確率。無增益即結案，雲端 token 節省先記 0。

### Pi 供電及網路

- Pi 使用有線乙太網路、DHCP 保留位址，電源備援涵蓋 Pi、SSD、交換器、路由器與光纖終端。UPS 可用 Wh 除以整組插座 W 才能估算續航。ISP 中斷要持續連線需第二 WAN，換 IP 時重建連線，不假設舊請求成功。優先保住已取得的資料。mini 掛機或 iPad 離線不得阻塞 Pi。

### 每月用電與增量成本

[離線試算表](Phase_7.3_Energy_Budget.html) 為費率計算唯一入口。按 [台電住宅非時間電價](https://www.taipower.com.tw/media/dhuhrppu/%E7%B0%A1%E8%A6%81%E9%9B%BB%E5%83%B9%E8%A1%A8.pdf?mediaDL=true#page=3) 與 [115 下半年決議](https://www.moea.gov.tw/Mns/populace/news/News.aspx?kind=1&menu_id=40&news_id=124874)，新增電費為加入設備後的分段費用減原費用。此方案凌晨無離峰優惠。家中電價方案尚未確認。

| 同型參考值 | 30 天情境 | kWh |
|---|---|---|
| [M5 14 測試](https://www.notebookcheck.net/Apple-MacBook-Pro-M5-2025-review-The-fastest-single-core-performance-in-the-world.1144391.0.html) 閒置平均 11.6 W／負載平均 51.1 W | 每天 5 小時 | 1.74／7.665 |
| [Pi 4 板端](https://www.raspberrypi.com/news/thermal-testing-raspberry-pi-4/) 2.62／7.01 W | 全天閒置／壓力測試 | 1.886／5.047 |
| [mini 2012 非 Server 款](https://support.apple.com/en-asia/103253) 11 W 待機、85 W CPU Max | 全天待機／每天 23h 待機加 1h CPU Max | 7.92／10.14 |
| [iPad 12.9 M2 測試](https://www.notebookcheck.net/Apple-iPad-Pro-12-9-2022-review-Apple-s-giant-tablet-now-runs-with-the-M2-SoC.671454.0.html) 負載 12.97／16.6 W | 每晚 5.5 小時 | 2.140／2.739 |

兩組參考點合計 13.69／25.59 度，非預測上下界。mini 每天少開 18 小時待機，若關機耗電忽略，最多省 5.94 度/月。M5 每多一小時/日增加 0.03 × 工作平均瓦數 度/月。連續七天分表記錄工作、閒置、睡眠和週邊，電池起訖電量相近，按實際天數折算。原本就會開機的開發設備只計新增差額。每件合格工作成本以額外雲端實付加額外電費除以成功件數，人工返工另記。

## 6. P1.1　隔離本機與正式排程

- python/src/server/config/config.py 加入嚴格布林 ARCHON_BACKGROUND_ENABLED。先在 HF 明設 true，Compose 開發預設 false。python/src/server/core/lifespan.py 同時控制 SchedulerService 和 worker_service 啟停，只清理成功初始化的元件。排程停用時 internal_leads_api.py 的 trigger-downstream 明確回 503。正式 HF 維持單副本、單 Uvicorn worker。python/start_all.sh 的 START_MCP、START_AGENTS 需依實際呼叫者核對後決定。
- docker-compose.yml 將 MCP 健康檢查的固定 8051 改讀容器 ARCHON_MCP_PORT，三個後端主機連接埠預設綁 127.0.0.1。Makefile 加 dev-core 只起 backend。原 make dev 同時啟動 agents 和前端。先確認開發 .env 全部指向隔離的 Supabase 和測試通知目的地，server 直接載入 .env，單改 ARCHON_ENV 無法隔離 DB。固定 container_name 與埠號限制同機同時啟動多份 checkout。
- 驗收要求本機熱載入兩次無排程補跑、無正式佇列消費。整合測試才用隔離 DB 開啟背景工作。正式切換失敗就停本機堆疊並回退該 PR。

日常命令在 repo 根目錄執行，已有舊容器先看 ps，啟動 backend 不會自動停掉先前啟動的其他 profile。

```bash
git switch -c feat/dev-core-isolation
docker compose --profile backend config --services
docker compose ps
docker compose --profile backend up -d --build archon-server
docker stats --no-stream archon-server archon-mcp
curl -fsS http://127.0.0.1:8181/health
```

以上 curl 使用預設埠。server 依賴 healthy MCP，兩者都掛載 python/src。API 由 uvicorn --reload 處理，MCP 變更後執行 docker compose restart archon-mcp。改依賴或 Dockerfile 才重新 build，改環境變數用 up -d 重建容器。需要 Agents 時將開發 .env 設 AGENTS_ENABLED=true 並執行 docker compose --profile backend --profile agents up -d --build。結束後停 archon-agents，恢復 false 並重新套用 backend。需要管理 UI 時另開終端執行 pnpm --dir archon-ui-main run dev。

## 7. P0.3　固定 Pi 版本和寫入位置

優先順序為先保全採集結果，再接 P2.1 的遠端回執，之後才自動重送。02a99fdd 的 harvest_jobs 用記憶體 collected 收整輪，run_harvester 隨後才送出。job104_client.py 的 search_jobs 部分例外會回 []，不能據此提交空頁。現有 15/30/45 秒退避只涵蓋指定閘道錯誤、ConnectError、RemoteProtocolError，不能跨程序復原。

1. 在既有 Job104Crawler 分離清單與詳情的交接點，傳輸失敗明確拋錯，成功空頁才標完成。先將清單鍵與頁進度一起落盤，每筆詳情取得並驗證 JobData 後即提交。保留 round-robin、CrawlerJobConfig 與既有節流；網路失敗保留未完成頁，403/429 停抓。查重端失聯則暫存清單待查，不把未知視為新職缺。
2. Pi 專用持久佇列選本機 ext4 SSD 上 SQLite 單寫者，交易內存採集項與進度，synchronous=FULL。現有 exFAT 只做輪替日誌。先備妥獨立 ext4 空間，禁止直接格式化現有資料碟。空間不足或掛載不符就停抓告警，tmpfs 僅能存暫時日誌。網路中斷可保住已提交項，回應尚未提交仍可能重抓。
3. 09:30 只新增一次採集任務，另以同一 runner 的補送模式每 15 分鐘處理到期項，沿用 flock。HF 無服務時等下個可用窗口。未實作 P2.1 前遇到 POST 回應不明先保留待對帳，不盲送。每批固定內容與 ID，伺服器持久回執逐項確認成功或業務拒絕才結案，不能靠 received/saved 差額推定。外部模型已扣費但本機未記帳的缺口仍需人工核對。
4. 隔離驗收情境包含抓到一半斷 WAN、HF 已寫入後丟回應、重啟 Pi、拔除資料碟。核對唯一項總數等於待處理、在途、已完成及明確失敗之和，沒有重複寫入或補送造成的重複觸發。以下三日觀察另計，不宣稱已通過。

- scripts/rpi_run_harvester.sh 移除每次 cron 的 fetch/reset，更新移到獨立部署步驟。將已驗證 SHA 的 sparse checkout 放到 ext4 releases/<sha>，以 current 符號連結切換，cron 改指 current/scripts/rpi_run_harvester.sh 並同步設定 HARVESTER_REPO_DIR。更新與 cron 共用鎖。保留上一版。停用 Python bytecode 寫入。SSD 掛載失敗時改用 /run 下預建、專屬且限額的 tmpfs 目錄，發出告警，禁止退回家目錄寫 log。正常 log 每日輪替、保留 7 份。OS 日誌與 swap 另查，不能宣稱零 SD 寫入。
- 先沿用單工、HARVESTER_BATCH_SIZE=10、HARVESTER_INGEST_TIMEOUT_SECS=180、HARVESTER_MAX_TOTAL_JOBS=20 做三日觀察，再升 50，最高 150。這是明確覆寫動態上限。歷史兩批 57.0、58.8 秒，150 筆線性估算光 ingest 約 14.5 分鐘，未含採集、活性檢查、重試。依實測完成時間決定是否升量。
- 在 scripts/grok_vm_lead_harvester.py 記錄 run_id、SHA、查重失敗、抓取、收到、寫入、拒絕、失敗原因、HTTP 狀態、耗時及下游結果。修正 existing-urls 查詢失敗回空集合的行為，無法確認的批次跳過並列入失敗。保留 104 封鎖停抓與 HF 閘道有限重試的區別。若出現 429，停止升量並查來源。連續三日無重複 URL 寫入、無新增 SalesBot 429、無漏報、已儲存批次確有下游處理才升量。

## 8. P2.1　跨檔合約與發布

1. 每次給遠端 Codex 一個垂直功能，要求先列路由、schema、Service、DB 約束、HTTP 呼叫者與 MCP 註冊點，再按同一個驗收案例修改。以現有 leads 為例，internal_api.py 掛載 internal_leads_api.py，後者呼叫 services/job_board_service.py。Pi 直接走 HTTP。只有 IDE 需要的操作才在 python/src/mcp_server/features 下加工具並核對 mcp_server.py 的 enabled/disabled 清單。
2. 查 migration 與實庫的唯一約束及既有重複資料。JobBoardService 目前先查再 insert，無法單靠預查保證併發去重。確認業務唯一鍵與租戶範圍後才補缺少的唯一索引。對同批重送以穩定 run_id + batch_id 記錄處理狀態及結果，成功重播回原結果，執行中不可再次呼叫 LLM。downstream 依 run_id 去重，保留部分批次成功也會觸發的語意。
3. 每個 PR 檢視 git diff --stat 與 git diff --check，按 .github/workflows/dev-twins-pr-checks.yml 執行相關檢查，重點為 python/tests/server/test_phase_5_23_leads_ingest.py、重送、逾時與停用排程。先確認 Pi 固定版本，再合併 dev/twins。deploy-hf.yml 對僅改 migration、PRPs 或 Markdown 的 push 會略過，SQL 需獨立套用並記錄。確認 HF build SHA 對應來源提交、健康及新端點契約後才切 Pi。回退順序為暫停 cron、切回上一版 Pi、必要時回退 HF，保留已寫入資料並對帳後才恢復。

## 9. 依據

2026-12-21 約 17:16 台北時間，透過 SSH 別名 pi4 讀取 uname -m、df -h / /mnt/ssd、free -h。架構 aarch64；根卷 /dev/mmcblk0p2 共 29 GiB，剩 21 GiB；/dev/sda3 已掛載 /mnt/ssd，共 239 GiB，已用 15 MiB；記憶體共 7.6 GiB，可用 7.2 GiB；swap 共 2 GiB，使用 0。僅代表當時可連線及容量，未核對採集結果或長時網路可用率。

Pi 歷史紀錄見 PRPs/Phase_7.2_Raspberry_Pi_104_Edge_Harvester.md 第 2、4、5 節與 GEMINI.md。hf-restart.yml、hf-pause.yml 在 dev/twins 有排程，本機 origin/main 樹未見這兩檔，先查 Actions 最近成功時間再設定監控時段。

[Docker Desktop 支援範圍](https://docs.docker.com/desktop/setup/install/mac-install/) · [Mac mini](https://support.apple.com/en-mt/111926) · [Pi 4](https://pip-assets.raspberrypi.com/categories/545-raspberry-pi-4-model-b/documents/RP-008344-DS-7-raspberry-pi-4-product-brief.pdf) · [iPad Pro](https://support.apple.com/en-us/111841)
