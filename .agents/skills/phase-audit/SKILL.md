---
name: phase-audit
description: 查核里程碑、PRP 勾選、Git 歷史、架構基準、部署與週期作業。用於回答完成度、交付瓶頸與下一步。
---

# 階段驗收

先固定使用者指定階段和本次要交付的層級。從 `git status -sb`、`git log -5 --oneline`、主 PRP 與其連結開始。用 `rg -n '\[[ xX]\]' PRPs` 找已勾與未勾項，同時核對表格、正文限制及驗收條件。用 `git log --oneline -- 路徑`、`git show` 與基底差異追溯實際變更，區分已提交、工作樹與線上版本。

每個目標沿用 [任務單](../token-hygiene/SKILL.md) 案例 ID，記錄需求段落、實作入口、[測試證據](../audit-qa/SKILL.md)、部署版本及觀察時間。文件勾選和程式存在都不能單獨證明完成。缺原始證據標未驗，文件過期單列。只有授權的文件維護者更新 PRP，不擅自清工作樹。

## 判斷交付層級

- 程式驗收看 [呼叫鏈與反例](../code-review/SKILL.md)。區分本機測試、隔離實庫、PR 和 CI 的實際 SHA。CI 通過要核對被測提交和跳過的工作。
- 若目標含發布，核對 migration 實際套用證據、HF build 與來源 SHA 對應、健康和端點契約，再核對 Vercel 或 Mac mini 的實際版本、檔案清單與設定。缺人工作業證據保留待驗。驗收不附帶部署、資料修正或重送權限。
- 若涉及週期作業，讀當版 `.github/workflows/hf-pause.yml`、`hf-restart.yml`、實際觸發紀錄與主機排程。依日期、UTC 和業務時區比較預期與實際。查 HF Space API 的 runtime.stage、執行日誌、排程器啟動與錯誤。mini 核對 LaunchAgent、上次退出碼、最後成功 run、回執與下游次數。服務在線、已載入、手動演練與自然觸發分列。未到觀察時間列下次窗口，不以手跑替代。
- 回報已驗／失敗／受阻／待觀察及不適用理由。只對已定義的母集合計數，根因數與反例數分列。指出今天可做的動作及真正依賴，未滿足完整階段條件時只宣告已驗收層級。

## 架構與健康度

- 階段報告分列新增超限、既有大檔變動與未觸及技術債，依 [規模規則](../anti-fragmentation/SKILL.md) 補查腳本及測試。架構門禁依 `scripts/phase_audit.py` 實際掃描範圍。完整 `make phase-audit` 會讀環境與同步依賴，離線檢查不可替代雲端證據。
- 型別分區與比較看 `scripts/backend_type_health.py`、`scripts/baselines/health_baseline.json`、`.github/workflows/dev-twins-pr-checks.yml`。對齊 Makefile 的 frozen groups，區分缺依賴、一般 mypy 和嚴格型別基準。週期巡檢若只讀基準，標來源提交與日期。
- 需要覆蓋率時，在隔離副本的 python 目錄跑 `uv run pytest --cov=src --cov-branch --cov-report=json:coverage.json` 和 `uv run python ../scripts/backend_coverage_report.py coverage.json`。核對未匯入模組與測量分母，沿用 partition_for。enduser-ui-fe 用 `pnpm exec vitest run --coverage`。排除與門檻依當版設定。更新基準須另有授權，保留 source_commit、measured_at、generated_by。
