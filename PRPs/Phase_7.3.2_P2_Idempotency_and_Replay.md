# Phase 7.3.2　P2 防重與補送

[返回 Phase 7.3 索引](Phase_7.3_Four_Node_Workflow_and_Regression_Gates.md) · [P0](Phase_7.3.0_P0_Regression_and_Harvest.md) · [P1](Phase_7.3.1_P1_Dev_Isolation_and_Collaboration.md)

| 待辦 | 實作位置與邊界 | A 必須達成 | B 必須保留或拒絕 |
|---|---|---|---|
| [ ] P2.1 防重與補送 | 先部署服務端回執，再啟用 mini 補送 | 同 ID 同內容重送只出現一份業務結果，重回原回執；同 ID 異內容拒絕 | 模擬落庫後丟回應、併發與部分成功。對帳 DB、下游次數與模型用量；未知外部扣費須列待查 |

## P2.1　跨檔合約與發布

先確認本機隔離與持久化。P0 的 SQLite 日誌保留未知 POST，不能據此自動補送。先完成 HF 回執，再切換唯一採集端。

1. 每次按一個完整功能審查。先列路由、schema、Service、DB 約束、HTTP 呼叫者與 MCP 註冊點，再按同一個驗收案例修改。以現有 leads 為例，internal_api.py 掛載 internal_leads_api.py，後者呼叫 services/job_board_service.py。Mac mini 直接走 HTTP。只有 IDE 需要的操作才在 python/src/mcp_server/features 下加工具並核對 mcp_server.py 的 enabled/disabled 清單。
2. 查 migration 與實庫的唯一約束及既有重複資料。JobBoardService 目前先查再 insert，無法單靠預查保證併發去重。確認業務唯一鍵與租戶範圍後才補缺少的唯一索引。對同批重送以穩定 run_id + batch_id 記錄處理狀態及結果，成功重播回原結果，執行中不可再次呼叫 LLM。downstream 依 run_id 去重，保留部分批次成功也會觸發的語意。
3. 每個 PR 檢視 git diff --stat 與 git diff --check，按 .github/workflows/dev-twins-pr-checks.yml 執行相關檢查，重點為 python/tests/server/test_phase_5_23_leads_ingest.py、重送、逾時與停用排程。先確認 mini 固定版本，再合併 dev/twins。deploy-hf.yml 對僅改 migration、PRPs 或 Markdown 的 push 會略過，SQL 需獨立套用並記錄。確認 HF build SHA 對應來源提交、健康及新端點契約後才切 mini。回退順序為暫停 mini LaunchAgent、確認程序退出並切回上一版採集程式、必要時回退 HF，保留已寫入資料並對帳後才恢復。

## 驗收紀錄

待執行。沿用索引第 2 節。隔離重現寫入完成後遺失回應、同批併發、部分成功與重啟。逐批列出原始回執、重送回執、DB 唯一項、下游次數及模型用量。未能確定的外部扣費另列待查。
