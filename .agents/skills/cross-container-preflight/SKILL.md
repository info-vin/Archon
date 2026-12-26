---
name: cross-container-preflight
description: 檢查共用依賴、Docker 建置、排程、建單與單一入隊。適用於 agents、server、worker 共用模組或部署拓樸變更。
---

# 依賴與入隊

從 docker-compose.yml 的所有 build.dockerfile、依賴群組、啟動入口與實際發布清單反查消費端。覆蓋 shared_constants、agent_registry、scheduler、maintenance、report_service 及動態載入。檢查 server-only 依賴如 apscheduler 是否傳入 agents，避免僅靠本機全依賴環境判定可用。

從專案根目錄執行靜態預檢，記錄實際涵蓋項目。

```bash
(cd python && .venv/bin/python ../scripts/preflight_cross_container.py)
```

- 追蹤 task_service.create_task、maintenance hook、agent_service.run_agent_task、佇列與消費者。列明誰負責每個副作用，包含排程與人工入口。檢查 fallback 是否保留實際錯誤，避免一律顯示逾時。
- 涉及執行語意時，在隔離環境以相同任務鍵測首次、併發、重試和落庫後中斷。分開計數建單、入隊、執行與回報。涉及建置時按實際依賴群組測各受影響映像的匯入與啟動。靜態掃描不能證明執行次數。
- 按 [audit-qa](../audit-qa/SKILL.md) 回填版本、容器、事件鍵、預期與實際次數及未驗環境。相同根因合併回報，不另行派工。
