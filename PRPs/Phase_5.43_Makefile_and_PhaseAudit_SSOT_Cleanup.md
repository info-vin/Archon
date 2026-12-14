# Phase 5.43: Makefile & Phase Audit SSOT/DRY Cleanup

> **目標**：消除 `Makefile` 與 `scripts/phase_audit.py` 中的重複硬編碼與過時殭屍目標，確保 `test-be`、`phase-audit`、`dev-twins-pr-checks.yml` 嚴格共用單一依賴群組 SSOT，不改 A 壞 B。

---

## 1. 物理盤點（已驗證）

1. **`Makefile` 依賴群組與執行入口非 SSOT**：
   - `UV_BACKEND_GROUPS := --group dev --group mcp --group agents --group server` 僅被 `phase-audit` 引用，`test-be` 與 `test-be-fast` 重複手寫；`phase-audit-offline` 與 `test-be-tia` 繞過 `$(UV)` 與 `$(UV_BACKEND_GROUPS)` 直接硬寫 `.venv/bin/python`。
2. **`Makefile` 過時殭屍目標（0 程式碼/CI 依賴）**：
   - `merge-twins`（`feat/twins -> dev/twins`，現行主開發分支已直接為 `dev/twins`）。
   - `test-fe-background`（0 caller）。
   - `tech-debt-audit`（已被 `make phase-audit` 與 `.github/workflows/weekly-tech-debt-audit.yml` 取代）。
3. **`scripts/phase_audit.py` 門檻硬編碼與漏印明細**：
   - `360` 行警告門檻分兩處硬寫（`monolith_check` 與 `GIT_HOTSPOT_LINES_THRESHOLD`）。
   - Step 4.5 僅印出 `Services`、`其他 server/*`、`Agents` 的 `<50L` 碎檔，漏印 `API Routes`（`ethics_api.py`, 39L）與 `MCP`。

---

## 2. 執行步驟

1. **收斂 `Makefile`**：
   - 保留 `UV_BACKEND_GROUPS`（相容 `test_pr_check_groups_match_workflow_and_makefile` 測試）。
   - 新增 `UV_RUN_BACKEND := $(UV) run --project python --frozen $(UV_BACKEND_GROUPS)`，統一 `phase-audit`、`phase-audit-offline`、`test-be`、`test-be-fast`、`test-be-tia` 的執行入口。
   - 補齊 `.PHONY` 並移除殭屍目標 `merge-twins`、`test-fe-background`、`tech-debt-audit`。
2. **收斂 `scripts/phase_audit.py`**：
   - 抽出頂層 SSOT 常數 `LINE_MAX_THRESHOLD = 400`、`LINE_WARN_THRESHOLD = 360`，讓 `monolith_check` 與 `GIT_HOTSPOT_LINES_THRESHOLD` 共用。
   - Step 4.5 改為遍歷全部分區鍵值，完整印出 `API Routes` / `MCP` 等 `<50L` 碎檔明細。

---

## 3. 物理驗證門禁
1. `make phase-audit`（exit 0，確認 Step 4.5 印出 `API Routes` 明細）
2. `HOME=/tmp uv run --directory python pytest tests/unit/services/test_architecture_type_health.py -q`（確認 `test_pr_check_groups_match_workflow_and_makefile` 通過）
3. `HOME=/tmp uv run --directory python ruff check`
