# Phase 5.24: 門禁離線/線上邊界切分 ＋ Model SSOT 與基準壓測 (PRP)

> **狀態**: 已完成
> **原則**: 零硬編碼、嚴守 SSOT / DRY、單檔 `< 360` 行、零虛假驗證。

---

## 一、實作項目與完成目標（Definition of Done）

### 1. `phase_audit.py --offline` 與 `Makefile` 瘦身
- **實作內容**：
  1. 於 [phase_audit.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/phase_audit.py) 新增 `--offline` CLI 旗標：
     - 離線模式下跳過 `git fetch origin` 與 Step 5 遠端 Hugging Face API 請求，保留所有本機靜態門禁（Monolith、Anti-Fragmentation、MyPy、Schema 同步、SSOT 硬編碼、`os.getenv`、Repository bypass、Agent Rules）。
     - `HF_SPACE_ID` 改由環境變數讀取（預設 `chiawei6/myrmidon`）。
  2. 於 [Makefile](file:///Users/vincenta/GoogleKwok022/Archon/Makefile) 新增 `phase-audit-offline`，並將 `audit-qa` 中已歸檔的 `scripts/archive/` 子行程替換為 `make phase-audit`。
- **完成目標（DoD）**：
  - `python/.venv/bin/python scripts/phase_audit.py --offline` 無網路請求且全部門禁通過；
  - `make phase-audit` 維持完整線上檢查通過。

### 2. 移除 `llm/base.py` 硬編碼並接通 Model SSOT
- **實作內容**：
  1. 於 [model_ssot.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/config/model_ssot.py) `SYSTEM_MODELS` 新增 `HF_FALLBACK_MODEL` 與 `OLLAMA_FALLBACK_MODEL`。
  2. 於 [base.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/llm/base.py) 移除硬編碼的 `"google/gemma-1.1-2b-it"`、`"https://api-inference.huggingface.co/v1/"` 與 `"gemma3"`，改為優先讀取 `credential_service` 動態設定，並以 `get_model_path(...)` 及 `get_config().hf_base_url` 作為 SSOT。
- **完成目標（DoD）**：
  - `llm/base.py` 零硬編碼模型與 URL；既有關聯測試全數通過。

### 3. Lead 評分模型基準壓測腳本：`scripts/benchmark_lead_models.py`
- **實作內容**：
  - 建立 [benchmark_lead_models.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/benchmark_lead_models.py)，從 `model_ssot.get_model_path` / CLI / 環境變數取得待測模型清單，讀取校準資料集並統計 Schema 成功率、分類一致率與平均/P95 延遲（支援 `--dry-run`）。
- **完成目標（DoD）**：
  - 單元測試覆蓋 `--offline` 行為、`llm/base.py` SSOT 解析與 `benchmark_lead_models.py` 指標計算；
  - `ruff`、`make phase-audit`、`pytest` 全數通過。

---

## 二、驗證結果實錄
- **Ruff**（`cd python && .venv/bin/ruff check src/ tests/`）：`All checks passed!`（`0` errors）
- **Phase Audit**（`--offline` 與 `make phase-audit` 線上皆通過）：`0` monolith files (`>400 lines`)、`0` 空 `__init__.py`、`mypy src --disallow-untyped-defs` 合計 303 檔 / 50,044 行 `0` errors
- **Pytest**：`1055 passed, 69 skipped, 4 xfailed`（涵蓋 [test_phase_5_24_ssot_and_audit.py](file:///Users/vincenta/GoogleKwok022/Archon/python/tests/server/test_phase_5_24_ssot_and_audit.py) 與 `test_llm_fallback.py`）
