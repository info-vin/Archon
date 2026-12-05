---
name: cross-container-preflight
description: 跨容器依賴隔離與任務派工單一入口預檢技能。在修改 `python/src/agents/`、`shared_constants.py`、`agent_registry.py`、`scheduler/`、`report_service.py` 或 `Dockerfile*` 後務必執行，防止 `apscheduler` 等 server-only 套件滲入 `archon-agents` 或發生雙重 `Enqueuing task`。
---

# Cross-Container Preflight Skill

## 何時觸發
- 修改任何被 `archon-agents`（`python/src/agents/`）與 `archon-server` 共用的模組（例如 `agent_registry.py`、`shared_constants.py`、`scheduler/utils.py`）。
- 修改建單、派工或排程邏輯（`task_service.create_task`、`report_service.py`、`maintenance.py`）。

## 強制執行腳本（禁猜測、禁口頭保證）
```bash
cd python && .venv/bin/python ../scripts/preflight_cross_container.py
```

## 檢核原理（腳本實體驗證）
1. **跨容器依賴邊界**：遞迴追蹤 `python/src/agents/` 所有本機 `src.*` 匯入鏈，確認零傳遞依賴 `apscheduler` 等 `server-only` 套件。
2. **單一入隊冪等**：檢查呼叫 `task_service.create_task()` 的服務函式不可同時手動再呼叫 `agent_service.run_agent_task()`（因 `create_task` 內部 `maintenance` hook 已負責入隊）。
3. **錯誤透傳**：`AgentService._format_fallback_header` 必須保留真實 `err_msg`，禁止將程式依賴錯誤偽裝成討論超時。
