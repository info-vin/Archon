# Phase 5.19: `其他 server/*`（P0）與 `Agents`（P1）碎片化收斂實作計畫

> **狀態**: 已完成（Waves 1–3 全數完成並通過全量 `ruff` / `make phase-audit` / `pytest` 驗證）
> **依賴規範**: [.agents/skills/anti-fragmentation/SKILL.md](file:///Users/vincenta/GoogleKwok022/Archon/.agents/skills/anti-fragmentation/SKILL.md)
> **目標**: 在嚴守單檔 `< 360` 行、全量 `pytest` / `mypy --disallow-untyped-defs` 零錯誤的前提下：
> - **P0（`其他 server/*`）**: 從 **59 檔 / 5,993 行** 收斂至 **~44–46 檔**（`-13 ~ -15` 檔）
> - **P1（`Agents`）**: 從 **36 檔 / 3,965 行** 收斂至 **~28–30 檔**（`-6 ~ -8` 檔，空 `__init__.py` 歸零）

---

## 一、物理基線盤點（2026-11-30 實測）

- **`其他 server/*`**: `59` 檔 / `5,993` 行（平均 `101.6L`），`__init__.py` `8` 個（`1` 個空白 `server/repositories/__init__.py`），`<50L` `24` 檔（40.7%）、`50–99L` `17` 檔（合計 69.5% `<100L`）。
- **`Agents`**: `36` 檔 / `3,965` 行（平均 `110.1L`），`__init__.py` `7` 個（**`5` 個空白**），`<50L` `15` 檔（41.7%）、`50–99L` `4` 檔。
- **凍結不動區（高風險 / 密集依賴）**:
  - `server/models/auth_models.py` (24L)：被 50+ 路由與測試直接匯入 `UserProfileDTO`，搬動 ROI 過低，保留。
  - `agents/routes/workflow.py` (45L)：被 `test_phase_5_15_p2_a2a_and_telegram.py` patch `src.agents.routes.workflow.*`，保留。

---

## 二、分波實作計畫

### Wave 1（✅ 已完成，實減 `-7` 檔）

1. **清除 6 個 `0L` 空白 `__init__.py`（`-6` 檔）**
   - `Agents`（5 個）：`agents/document/__init__.py`、`agents/document/templates/__init__.py`、`agents/rag/__init__.py`、`agents/routes/__init__.py`、`agents/utils/__init__.py`。
   - `其他 server/*`（1 個）：`server/repositories/__init__.py`。
2. **`agents/routes/health.py` (23L) → `agents/routes/endpoints.py`（`-1` 檔）**
   - 同步更新 `agents/server.py` 路由掛載。
3. **門禁升級**：於 `scripts/phase_audit.py` 將全 `python/src/`（含 `Agents` 與 `其他 server/*`）空 `__init__.py` 檢查升級為硬阻斷（實測 `0` 空 `__init__.py`）。

---

### Wave 2（✅ 已完成，實減 `-9` 檔）

1. **`server/prompts/`（8 檔 → 3 檔，`-5` 檔）**
   - 將 `design_prompts.py`、`marketing_prompts.py`、`patrol_prompts.py`、`sales_prompts.py`、`rag_prompts.py` 併入 `prompts/__init__.py`（339L `< 360`），同步更新 `crawling/lead_evaluator.py` 3 處相對匯入。
2. **`server/schemas/` `<50L` 碎檔收斂（5 檔 → 1 檔，`-4` 檔）**
   - 合併 `knowledge.py`、`visit_logs.py`、`prompts.py`、`changes.py`、`rag.py` 為 `schemas/api_common.py`（185L `< 360`），並更新對應 5 支路由匯入。
3. **實測門禁**: `ruff` 0 errors、`make phase-audit` Exit 0（`Agents`: `30` 檔 / `3,963` 行；`其他 server/*`: `49` 檔 / `5,945` 行；`mypy` `321` 檔 `0` errors）、`pytest` `1061 passed, 69 skipped, 4 xfailed`。

---

### Wave 3（✅ 已完成，實減 `-6` 檔）

1. **`其他 server/*`（`49 -> 45` 檔，`-4` 檔）**：
   - `server/core/exceptions.py` (22L) → `server/core/__init__.py`。
   - `server/schemas/tool_schemas.py` (25L) → `server/schemas/api_common.py`（更新 `dev_ops_prompts.py` 與 `test_devbot_skills.py`）。
   - `server/utils/api_utils.py` (29L) → `server/utils/etag_utils.py`（更新 `projects/{core,ops,versioning}.py`）。
   - `server/utils/json_utils.py` (47L) → `server/utils/__init__.py`（更新 `extraction_service.py` 與 `blog_generator.py`）。
   - 依測試 patch 邊界凍結：`server/auth/utils.py`、`server/core/app_state.py`、`server/models/auth_models.py`。
2. **`Agents`（`30 -> 28` 檔，`-2` 檔）**：
   - `agents/document/models.py` (28L) → `agents/document_agent.py`。
   - `agents/workflow/tools.py` (49L) → `agents/workflow/utils.py`（更新 `agents/workflow/nodes.py`）。
   - 依測試 patch 邊界凍結：`agents/workflow/state.py`、`agents/rerank_router.py`、`agents/librarian/tools.py`、`agents/routes/workflow.py`。
3. **最終實測門禁（Waves 1–3 合計 `-22` 檔）**:
   - `ruff check src/ tests/`：`0` errors。
   - `make phase-audit` Exit 0：`Agents` `36 -> 28` 檔（`<50L`: `15 -> 5`）、`其他 server/*` `59 -> 45` 檔（`<50L`: `24 -> 5`）、全 `python/src/` `337 -> 315` 檔 / `0` 空 `__init__.py` / `0` monoliths / `mypy` `0` errors。
   - 全量 `pytest --ignore=tests/external`：`1061 passed, 69 skipped, 4 xfailed`。

---

## 三、每波固定驗證步驟（禁止虛假驗證）

1. `cd python && .venv/bin/ruff check src/ tests/`（0 errors）
2. `make phase-audit`（0 monoliths、`mypy src --disallow-untyped-defs` 0 errors、全分區碎片化指標實降）
3. `set -a; . ./.env.test; set +a; export HOME=/tmp; cd python && .venv/bin/pytest -q --tb=short --ignore=tests/external`（0 failed / 0 errors）
