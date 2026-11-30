---
name: anti-fragmentation
description: Python 模組過度碎片化收斂與防反彈技能。在整併 `python/src/` 過碎子模組（`<50L` 碎檔、空 `__init__.py`、零 caller barrel、單檔孤島目錄）或擴充模組時使用，確保不觸發 `400` 行 Monolith 紅線且不改 A 壞 B。
---

# Anti-Fragmentation Skill (模組防碎片化收斂技能)

## Overview

本技能提煉自 `Phase 5.18`（將 `python/src/server/services/` 由 `221` 檔收斂至 `160` 檔且全量測試零失敗）的實戰 SOP，確保模組整併過程**有憑有據、零虛假驗證、不破壞測試 `patch(...)`**。

## 強制執行流程

### Step 1: 物理盤點先行（禁猜測）
在提出任何整併計畫前，必須先對目標分區執行真實統計：
- 統計總檔數、總行數、平均行數。
- 列出所有 `0L` 空白 `__init__.py`、薄 `__init__.py`（`<30L`）、`<50L` 碎檔與 `50–99L` 小檔。
- 檢查同目錄下其他檔案的行數，確保合併後新檔行數 **嚴守 `< 360` 行**（離 `400` 行 Monolith 紅線保留安全緩衝）。

### Step 2: Caller 與 Test Patch 拓樸掃描
合併或刪除任何檔案前，必須以 `grep` 檢查所有引用端：
- **匯入掃描**：同時搜尋絕對匯入（`services.foo.bar`）與相對匯入（`from .bar`、`from .subpkg.bar`、`from ..bar`）。
- **Test Patch 掃描**：搜尋 `tests/` 中的 `patch(...)` 與 `monkeypatch.setattr(...)`：
  - 若目標檔案被測試密集 `patch` 且行數已接近 `360L`（例如 `services/agents/dispatcher.py` 326L），列為**凍結區**不搬動。
  - 若主檔被測試 `patch`（例如 `marketing/content_handler.py`），採**「子檔併入被 patch 的主檔」**，讓現有測試無需大改。
- **Barrel `__init__.py` 判定**：僅刪除「零外部 caller」的薄/空 `__init__.py`；若有測試或路由匯入該套件頂層符號（如 `search/__init__.py`），必須保留或先遷移呼叫端。

### Step 3: 三道架構紅線
1. **單檔行數紅線**：合併後檔案必須 `< 360` 行（`phase_audit.py` 硬阻斷為 `> 400` 行）。
2. **避免循環匯入**：若 `A` 模組原本從 `B` 匯入某類別且現在改為將該類別併入 `A`，該類別必須定義在 `A` 匯入 `B` 之前，或改為函式內延遲匯入。
3. **SSOT 與白名單**：不得為整併而把 `os.getenv()` 搬出 `phase_audit.py` 白名單，也不得在合併過程中引入硬編碼 fallback。

### Step 4: 分波整併順序
- **Wave A（零風險速贏）**：刪除 `0L` 空 `__init__.py` 與零 caller 的純 re-export `__init__.py`。
- **Wave B（同目錄內聚）**：將同目錄下的常數、DTO、Error/Adapter、Validator 等 `<60L` 碎檔併入對應主服務或兄弟檔。
- **Wave C（孤島目錄扁平化）**：將僅含 1–2 檔的子目錄（如 `lean/`）收斂為單一模組並移除空目錄。

### Step 5: 三段式實測門禁（嚴禁虛假驗證）
每波整併完成後，必須依序執行並通過以下三項檢查，才可進入下一波或標記完成：
1. `cd python && .venv/bin/ruff check --fix src/ tests/ && .venv/bin/ruff check src/ tests/`（`0` errors）
2. `make phase-audit`（確認 `0` monoliths、`0` empty `__init__.py`、`mypy src --disallow-untyped-defs` 全分區 `0` errors）
3. `set -a; . ./.env.test; set +a; export HOME=/tmp; cd python && .venv/bin/pytest -q --tb=short --ignore=tests/external`（必須全量收集與執行通過，`0` failed / `0` errors）
