---
name: code-review
description: 執行 Archon 專案之系統化程式碼審查（Code Review）。當使用者要求 `code review`、審查 `git diff` / PR、或在提交前做最後檢查時觸發。嚴守唯讀診斷先行、先跑確定性門禁再檢視語意紅線，禁止無根據猜測。
---

# Code Review Skill

## 核心原則（對齊業界最佳實踐與 Archon 規範）
1. **唯讀審查先行**：審查時只輸出診斷與建議，未經使用者確認不擅自改檔。
2. **訊號優先（工具代勞機械檢查）**：不浪費上下文挑格式細節，先跑確定性腳本取得事實數據。
3. **實證與零猜測**：每條發現必須附確切 `file:line` 與影響說明（Why it matters）；若無阻斷問題，依「No Findings Protocol」明確宣告並註記殘餘風險。

## 執行步驟

### Step 1: 取得真實 Diff 與範圍
```bash
git status --short && git diff --stat && git diff
```

### Step 2: 執行現有確定性門禁（不造輪子）
依異動範圍執行對應現有工具（至少執行基礎 4 項）：
```bash
cd python && .venv/bin/ruff check src/ tests/ && .venv/bin/mypy src
python3 scripts/tia_tests.py --run
python3 scripts/phase_audit.py --offline
```
- 若異動 `agents/`、`scheduler/`、`report_service.py`：加跑 `cd python && .venv/bin/python ../scripts/preflight_cross_container.py`。
- 若異動 `telegram_*`、`briefing_*`、`sales_pitch.py`、`blog_generator.py`：加跑 `cd python && .venv/bin/python ../scripts/preflight_telegram.py --dry-run`。

### Step 3: 逐行語意檢查清單
- **SSOT 與設定貫穿**：是否透過 `load_settings_model(..., sb)` 讀取 DB 設定，而非僅用靜態 `Config()` 預設值？有無新增硬編碼數字／URL／詞表？
- **早退、效能與安全**：無效輸入／WAF 網域／Malformed JSON 重寫是否有早退保護？有無 N+1 查詢、未關閉連線或 SSRF／SQL／HTML 注入風險？
- **DRY 與架構邊界**：是否複用既有 helper？單檔是否逼近 `>360` 預警或 `>400` Monolith 紅線？
- **測試與無虛假驗證**：是否只改代碼未對齊測試？所報數據是否為最終編輯後實測？

### Step 4: 結構化輸出
依 **Blocker / Critical** → **Medium（建議修補）** → **Low / Nit** 分級列出，每項皆附 `file:line`、問題原因與建議修法；若全數通過則明確註明「無 Blocker / Medium 問題」。
