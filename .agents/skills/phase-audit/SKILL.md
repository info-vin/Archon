---
name: phase-audit
description: 階段目標完整性稽核 (Phase Audit)。當啟動新階段、新里程碑或目標模糊時，用於物理掃描計畫文件 (PRPs)、代碼庫 (Codebase) 與 Git 狀態，找出「文件承諾 vs 代碼實現」之間的斷層 (Gap)，並揪出虛假開發與巨型技術債。
---

# Phase Audit Skill (階段稽核技能)

## Overview

本技能旨在消除「開發斷層」，確保 AI 助理在持續開發過程中，能精確繼承前期的技術決策、安全性承諾或待辦功能，並透過物理證據（代碼或測試）驗證目標達成率。

在我們的開發經驗中，經常遇到**「幽靈文件 (Ghost Documents)」**（代碼已實作，但文件忘記打勾 `[x]`）或是**「虛假開發」**（有 Commit 紀錄但無實體代碼變更）。本技能將引導你系統性地拆解這些迷霧。

## 落地稽核流程 (Grounded Audit Workflow)

當啟動新里程碑、收到模糊指令（如「查清楚前案」）或需追溯目標時，必須嚴格執行以下步驟：

### Step 1: 文件狀態掃描 (Document State Scan)
不可僅憑文件標題或人類記憶判斷，應先定位「遺漏點」。
- **指令**: `grep_search(pattern="- [ ]", include_pattern="PRPs/*.md")`
- **目標**: 找出計畫文件中所有未勾選的 `[ ]` 待辦事項。

### Step 2: 代碼實體對帳 (Code-to-Doc Parity Check)
這是最關鍵的一步。針對 Step 1 找出的未完成項目（如 `useSSE`, `waitForSpinner`），進行物理搜索。
- **指令**: `grep_search(pattern="SymbolName", include_pattern="*.ts*")`
- **判定準則**: 
  - 🟢 **Ghost Document (幽靈文件)**: 代碼中已實作目標邏輯，但文件仍是 `[ ]`。
  - 🔴 **Code Gap (真實開發斷層)**: 文件有寫，但代碼中完全搜尋不到實體邏輯。

### Step 3: 版本同步與技術債掃描 (Branch Sync & Tech Debt Scan)
確認當前工作區狀態，強制與遠端對齊，並巡邏是否有累積的技術債。
- **Git 狀態對齊**: 必須先確認地端與遠端同步，執行 `run_shell_command("git fetch origin && git status")` 確認落差。
- **拉取最新代碼**: 若有落後，執行 `run_shell_command("git pull --rebase origin <當前分支名稱>")` 進行乾淨的合併。
- **檢查變更歷史**: 執行 `run_shell_command("git log -n 5 --oneline")` 確認最新變更，並檢查是否有未追蹤的垃圾檔案。
- **巨型檔案巡邏 (Monolith Check)**: 執行 Python 腳本掃描超過 400 行的源碼檔案，預防 God Object 產生。
  - *Script 範例*: 遍歷 `src/` 目錄，找出行數大於 400 的 `.py`, `.ts`, `.tsx` 檔案。

### Step 4: 產出報告與行動提案 (Gap Report & Action)
彙整所有發現，並主動向使用者提出修復計畫：
- 若發現 **Ghost Documents**：主動提議使用 `replace` 工具將 `[ ]` 修改為 `[x]`。
- 若發現 **Code Gaps**：提議優先實作這些遺漏的功能。
- 若發現 **環境髒亂**：提議將垃圾檔案加入 `.gitignore` 並清除。

### Step 5: 雲端與排程健康稽核 (Cloud & Scheduler Health Audit)
在具備 Hugging Face Spaces 部署或排程任務的專案中，必須稽核雲端狀態以防地端與雲端脫節。
- **雲端狀態檢索**: 透過 Hugging Face API 查詢 Space 狀態：
  - *呼叫 API*: `GET https://huggingface.co/api/spaces/<username>/<space_name>`
  - *目標*: 驗證 `runtime.stage` 是否為 `RUNNING`。
- **日誌健康稽核 (Log Audit)**: 讀取最新的執行期容器日誌以驗證背景排程健康度：
  - *呼叫 API*: `GET https://huggingface.co/api/spaces/<username>/<space_name>/logs/run`
  - *驗證指標*: 檢查背景排程器（如 `apscheduler`, `Clockwork`）是否成功啟動，且無 Python 未捕獲 Exception 或 RAG 斷層。
- **排程合理性對帳 (Cron Alignment)**: 比對當前 UTC 時間與 `.github/workflows/hf-scheduler.yml` 中定義的 `cron` 設定，確保目前 Space 狀態（如 PAUSED 或 RUNNING）與時間軸完全吻合。

### Step 6: 後端型別健康度 (Backend Type Health)
指標、分區與比較規則的單一事實來源是 `scripts/backend_type_health.py` 與 `scripts/baselines/health_baseline.json`。
- 指標是 `mypy src --disallow-untyped-defs` 的原始 error 數。
- 分區是 MCP、Agents、Services、API Routes、其他 server/*、其他 src。
- 數字以 CI 為準：`.github/workflows/dev-twins-pr-checks.yml` 先 `uv sync --frozen` 安裝 `dev`、`mcp`、`agents`、`server`，backend type health 高於 baseline 就失敗。正式環境的週五巡檢不跑 mypy，只讀 `health_baseline.json`，並標明數字來自哪個 commit 和日期。
- 本地與每週稽核都走 Makefile 的 `phase-audit`。`UV_BACKEND_GROUPS` 就是那四個 group，並加上 `--frozen`。只裝 dev group 時，Step 6 會把缺依賴算成 error（基準 85，dev-only 會變成 90）。
- 目前的解釋器沒有 mypy，或沒有這組 groups 時，`scripts/backend_type_health.py` 會用同一組 groups 再跑一次 mypy。groups 補不上且數字和基準不同時，stderr 會說明可能是依賴缺漏。mypy 出錯就中止。

### Step 7: 覆蓋率基準 (Coverage Baseline)
覆蓋率與型別健康度共用 `scripts/baselines/health_baseline.json`。覆蓋率寫在 `coverage` 鍵，不改動既有的 `total_errors` 與 `partitions`。`backend_type_health.py` 與週五 `architecture_patrol` 只讀型別欄位，忽略 `coverage`。

六個分區與 Step 6 相同，規則只存在 `scripts/backend_type_health.py` 的 `partition_for`：

| 分區 id | 名稱 | 路徑 |
| --- | --- | --- |
| `mcp` | MCP | `src/mcp_server/` |
| `agents` | Agents | `src/agents/` |
| `services` | Services | `src/server/services/` |
| `api_routes` | API Routes | `src/server/api_routes/` |
| `other_server` | 其他 server/* | `src/server/` 其餘檔案 |
| `other_src` | 其他 src | `python/src` 其餘檔案 |

**後端怎麼量**

1. 在 `python/` 執行 `uv run pytest --cov=src --cov-branch --cov-report=json:coverage.json`。
2. 分母是 `python/pyproject.toml` 的 `[tool.coverage.run] source = ["src"]`，並在 `[tool.coverage.report]` 開啟 `include_namespace_packages`，讓父目錄沒有 `__init__.py`、也沒被 import 的模組仍計入。測量檔數應等於 `python/src` 下的 Python 檔數。
3. `uv run python ../scripts/backend_coverage_report.py coverage.json` 印出總行覆蓋、總分支覆蓋，以及上面六區。腳本只呼叫 `partition_for`，不複製分區規則。
4. CI（`.github/workflows/dev-twins-pr-checks.yml` 的 Pytest `run`）做同樣的事。只顯示，不設 fail-under，覆蓋率數字本身不會讓該步驟失敗。

**enduser-ui-fe 怎麼量**

- 在 `enduser-ui-fe/` 執行 `pnpm exec vitest run --coverage`。
- `vite.config.ts` 的 `test.coverage.exclude` 含 `public/**`，`public/`（含 `public/games/card-battler/index.js`）不進分母。
- 既有 thresholds（statements 21、branches 60、functions 48、lines 21）維持。低於這些門檻時 vitest 失敗。

**基準裡有什麼**

`coverage.backend` 記錄總行、總分支、六區與測量檔數。`coverage.enduser_ui_fe` 記錄行覆蓋。後端合計、每一區、以及 enduser 各帶 `source_commit`、`measured_at`、`generated_by`。更新基準前記下測量當下的 commit，不要把 fail-under 寫進 CI。

## 稽核鐵律 (Golden Rules)

1. **證據至上**: 嚴禁在未執行 `grep_search` 或 `read_file` 的情況下，宣稱「一切已對齊」。
2. **警惕幽靈文件**: 永遠不要因為文件上寫著 `[ ]` 就假設功能還沒做。**必須**先去代碼庫驗證。
3. **三點連動驗證**: 每個功能必須同時通過 **[文件描述]**、**[代碼邏輯]**、**[測試日誌]** 三方的核對。
