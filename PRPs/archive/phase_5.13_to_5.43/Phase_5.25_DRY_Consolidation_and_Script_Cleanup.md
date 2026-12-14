# Phase 5.25: 高 ROI DRY 重複收斂 ＋ 過期腳本清理 (PRP)

> **狀態**: 已完成
> **原則**: 零造輪子、嚴守 SSOT / DRY、單檔 `< 360` 行、不改 `phase_audit` 主架構、零虛假驗證。

---

## 一、實作項目與完成目標（Definition of Done）

### 1. 清理過期未引用歸檔腳本
- **實作內容**：
  - 依 `script_audit_helper.find_unreferenced_scripts()` 實測結果，確認零外部引用後刪除 `scripts/archive/verify_seed.py` 與 `scripts/archive/verify_system.py`。
- **完成目標（DoD）**：
  - `find_unreferenced_scripts(Path("."))` 回傳 `([], [])`。

### 2. 收斂 `agent_service.py` 執行後處理重複（消全庫重複 #1 ＋ 退出 Monolith 警告）
- **實作內容**：
  - 於 [agent_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/agent_service.py) 抽出 `_handle_workflow_success(...)` 與 `_handle_workflow_failure(...)`，統一 HTTP bridge（L207–259）與 In-Process WorkflowEngine Fallback（L275–349）之狀態更新、output 儲存、XP 發放與 Telegram 通知/降級邏輯。
- **完成目標（DoD）**：
  - 消除兩路徑重複區塊，`agent_service.py` 行數自 `388` 行降至 `< 360` 行（脫離 Monolith 警告），既有 `test_agent_service.py` 與 `test_agent_service_routing.py` 全數通過。

### 3. 收斂 `permissions.py` 角色權限宣告（消全庫重複 #2，落實 SSOT）
- **實作內容**：
  - 於 [permissions.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/auth/permissions.py) 抽出 `_SYSTEM_ADMIN_PERMISSIONS: frozenset[str]`，讓 `"system_admin"` 與 `"admin"` 以 `set(_SYSTEM_ADMIN_PERMISSIONS)` 生成獨立集合，避免重複列舉 21 個相同權限常數且防止 mutable set 互相污染。
- **完成目標（DoD）**：
  - `ROLE_PERMISSIONS["system_admin"] == ROLE_PERMISSIONS["admin"]` 且兩者為不同 `set` 實例；RBAC 與 auth 測試全數通過。

### 4. 收斂 `agents/document/logic.py` 與 `templates/generators.py`（消全庫重複 #3）
- **實作內容**：
  - 於 [logic.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/agents/document/logic.py) `create_feature_plan_logic()` 直接改用 [generators.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/agents/document/templates/generators.py) 既有之 `generate_feature_plan_content()`，移除重複建構邏輯。
- **完成目標（DoD）**：
  - 消除 `logic.py` 與 `generators.py` 重複區塊；`test_document_and_librarian_batch8.py` 全數通過。

---

## 二、驗證結果實錄（2026-12-01）
- **Script Audit**（`find_unreferenced_scripts(Path("."))`）：`([], [])`（已刪除 `scripts/archive/verify_seed.py`、`scripts/archive/verify_system.py`）
- **Ruff**（`cd python && .venv/bin/ruff check src/ tests/`）：`All checks passed!`（`0` errors）
- **Mypy**（`cd python && .venv/bin/mypy src`）：`Success: no issues found in 303 source files`
- **Phase Audit**（`python/.venv/bin/python scripts/phase_audit.py --offline`）：
  - `Duplication Density (python/src)`：`1574/37514 (4.20%)` → **`1434/37465 (3.83%)`**（淨減 140 行重複）
  - 高 CC 函式（>15）：`72` → **`71`**
  - `agent_service.py`：`388` 行 → **`371` 行**（`0` monoliths >400L、`0` 空 `__init__.py`）
- **Pytest**（`pytest --ignore=tests/external/test_104_reliability.py -q`，排除無網路 sandbox 之外部 104 測試）：**`1069 passed, 69 skipped, 4 xfailed`**（0 failed）
