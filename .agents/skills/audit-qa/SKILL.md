---
name: audit-qa
description: 固定回歸清單、比對雙模型測試證據、執行品質門禁與隔離庫驗收。適用於自驗、獨立複驗和發布前檢查。
---

# 同一版本、同一範圍、可重現的驗收

沿用任務單的案例 ID。開始前確認權限、目標環境與副作用。審查者只讀專案，測試快取、報告與隔離副本放在受限暫存區。測試可能寫入外部系統，先查設定與 fixture，無法證明隔離就停止該項，記為受阻。

## 固定驗收基準

程式交付前依 [檔案規模規則](../anti-fragmentation/SKILL.md) 核對完整變更清單。規模阻斷與功能測試結果分列，測試全綠不能抵銷超限。

- 記錄 base、HEAD、分支與 `git status --short`。未提交時對 `git diff --binary HEAD` 與每個相關未追蹤檔的相對路徑、內容分別取摘要。前後比對，若變更影響受測內容，舊結果只屬原版。不同機器以提交或相同檔案內容比對，不靠時間或分支名稱。
- 兩方共用同一份有序路徑清單、工作目錄、直譯器、依賴鎖、環境設定名稱、選取參數和測試資料版本。清單放在雙方可取得的任務或 CI 產物。只列設定名稱，不存密鑰。固定既有範圍，新增案例另列，改名或刪除須交代原因。
- 比對實際測試 ID，包含參數化案例、略過、排除、預期失敗及意外通過。總數相等仍須比對集合。數量不同先查雙方清單、收集錯誤、外掛及篩選條件。缺對方原始證據就報差異未解，不能推測原因。
- 缺陷先以原版重現，確認失敗理由正確。執行者修正後重跑同一反例及整份清單。獨立驗收者直接看差異、原始結果與關鍵行為，依風險重跑。無法還原修前版本時標明 RED 僅為轉述，不能改動共享工作樹回退。

### Pytest 清單範例

從專案根目錄用 Bash 執行，MANIFEST 每行一個相對測試檔路徑，OUT 指向本次專用空目錄。兩方使用相同參數。若 pytest 設定改變輸出格式，改讀結構化報告，不能拿空清單比對。

```bash
set -eu
: "${OUT:?}" "${MANIFEST:?}"
tests=()
while IFS= read -r file || [ -n "$file" ]; do
  [ -f "$file" ] || exit 2
  tests+=("$file")
done < "$MANIFEST"
[ "${#tests[@]}" -gt 0 ] || exit 2
runner=(python/.venv/bin/python -B -m pytest -p no:cacheprovider)
run_gate() {
  local name=$1 rc=0
  shift
  "$@" >"$OUT/$name.log" 2>&1 || rc=$?
  printf '%s\n' "$rc" >"$OUT/$name.exit"
  return "$rc"
}
run_gate collect "${runner[@]}" --collect-only -qq "${tests[@]}"
grep '^[^ ]*\.py::' "$OUT/collect.log" >"$OUT/ids"
LC_ALL=C sort "$OUT/ids" >"$OUT/ids.sorted"
run_gate regression "${runner[@]}" -v -ra "${tests[@]}"
```

用 `diff -u` 比較兩份 ids.sorted 及原始清單。復核 regression.log 的實際執行項目與結尾。避免用 tail、tee 或記錄器的退出碼代替主命令。保留去敏的命令、退出碼、案例結果、未驗原因及可追溯產物。暫存路徑不可作唯一長期證據。

## 依任務選門禁

- Git 檢查含 `git diff --check HEAD` 與提交範圍。Python 審查從根目錄跑 `python/.venv/bin/ruff check --no-cache python/src python/tests` 並涵蓋變動腳本、`(cd python && .venv/bin/mypy --cache-dir=/dev/null src)`、`python/.venv/bin/python -B scripts/tia_tests.py --run` 與 `python/.venv/bin/python -B scripts/phase_audit.py --offline`。先核實 TIA 的 base、收集和隔離範圍，必要時在副本跑。TIA 只補足影響面。記錄實際 flags，不能把忽略錯誤的設定概稱為嚴格檢查。
- 前端依實際 package scripts、Makefile 與 CI 核對型別、靜態與單元測試。完整交付用 `make audit-qa`，先讀當版依賴鏈。此目標含 lint-be 的自動修正、依賴同步及環境檔操作，唯讀時用隔離副本或只跑無寫入子項並列出缺口。副本若被自動修正，不能算原版通過。
- `make test` 會串接 `test-fe`，涉及 E2E。`make audit-qa-e2e` 可重置資料庫。僅在明確授權的可拋棄隔離環境執行。禁止繞過正式庫防護、改測試為跳過或放寬斷言換取通過。
- 實庫測試先核對實際連線目標、權限與初始狀態，用專屬識別碼驗證寫入、重放與清理。結束後核對回到基線，禁止清空共用表。模擬、隔離實庫、CI 與正式運行分開回報。
