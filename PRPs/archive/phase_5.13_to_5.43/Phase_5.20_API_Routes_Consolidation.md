# Phase 5.20: `API Routes` 碎片化收斂實作記錄

> **狀態**: 已完成（已提交至 `dev/twins`，commit `6489c190`，並通過全量 `ruff` / `make phase-audit` / `pytest` 驗證）
> **依賴規範**: [.agents/skills/anti-fragmentation/SKILL.md](file:///Users/vincenta/GoogleKwok022/Archon/.agents/skills/anti-fragmentation/SKILL.md)
> **目標**: 在嚴守單檔 `< 360` 行、全量 `pytest` / `mypy --disallow-untyped-defs` 零錯誤的前提下，將 `python/src/server/api_routes/` 從 **50 檔 / 6,342 行** 收斂至 **43 檔 / 6,258 行**（`-7` 檔）。

---

## 一、物理基線與實作結果（2026-11-30 實測）

- **調整前基線（`3f148aa8`）**: `50` 檔 / `6,342` 行（`0` 空 `__init__.py`、`<50L` 碎檔 `6` 檔）。
- **調整後實測（`6489c190`）**: **`43` 檔 / `6,258` 行**（實減 **`-7` 檔**，`0` 空 `__init__.py`、`<50L` 碎檔 `6 -> 2` 檔）。
- **凍結不動區（測試 `patch` 密集）**:
  - `ollama/health.py`、`ollama/discovery.py`、`ollama/routing.py`
  - `telegram_webhook_api.py`、`migration_api.py`、`visit_log_api.py`、`prompts_api.py`、`files_api.py`

---

## 二、實際整併明細（`-7` 檔，全數 `< 360` 行）

1. **`models_ethics.py` (12L) → `ethics_api.py`**（**-1 檔**）
   - 將 `EthicsEvent` 模型併入 [ethics_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/ethics_api.py)，同步更新 [test_ethics_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/tests/server/api_routes/test_ethics_api.py)。
2. **`sse_api.py` (32L) + `log_api.py` (36L) → `system_api.py`**（**-2 檔**）
   - 於 [system_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/system_api.py) 定義 `sse_router`（`/api/sse`）與 `log_router`（`/api/logs`），更新 [main.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/main.py) 匯入。
3. **`internal_llm_api.py` (50L) → `internal_api.py`**（**-1 檔**）
   - 於 [internal_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/internal_api.py) 定義 `internal_llm_router`（`/internal/llm`），更新 [main.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/main.py) 匯入。
4. **`projects_api.py` (38L) → `projects/__init__.py`**（**-1 檔**）
   - 統一由 [projects/__init__.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/projects/__init__.py) 掛載 `/api` 前綴與完整 facade exports，更新 [main.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/main.py)。
5. **`knowledge_api.py` (64L) + `rag_api.py` (59L) → `knowledge/__init__.py`**（**-2 檔**）
   - 於 [knowledge/__init__.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/knowledge/__init__.py) 定義 `router`（`/api`）與 `rag_router`（`/rag`），更新 [main.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/main.py)。

---

## 三、實測驗證紀錄（Zero Fake Verification）

- `ruff check src/ tests/`：**All checks passed!**（`0` errors）
- `make phase-audit`：**Exit 0**（`API Routes`: `43` 檔 / `6,258` 行；全 `python/src/` `308` 檔 / `50,663` 行；`0` monoliths；`0` 空 `__init__.py`；`mypy --disallow-untyped-defs` **`0` errors**）
- 全量後端 `pytest`（`.venv/bin/pytest -q --tb=short --ignore=tests/external`）：**`1061 passed, 69 skipped, 4 xfailed`**（`0` failed / `0` errors）
