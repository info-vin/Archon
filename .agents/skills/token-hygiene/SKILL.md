---
name: token-hygiene
description: >-
  雙模型（Codex × Gemini CLI）協作 Token 衛生與稽核技能。在準備跨時段續聊、派工給 agy CLI、
  檢視 token 流量／浪費報告，或評估是否該開新視窗時觸發。用確定性腳本量測，嚴禁猜測 token 數。
---

# Token Hygiene Skill

以實測數據控管雙模型協作成本，降低快取過期冷啟動與權限／路徑返工。

## 核心原則
1. **數據優先，禁止猜測**：Token 消耗一律由腳本從原始紀錄讀取；若來源無明文欄位（如 `agy` SQLite `.db`），必須明確標記缺失，改報可驗證指標（`steps`、`gen_metadata`）。
2. **熱快取續用，冷快取切窗**：同一任務連續推進可吃到約 99% input 快取；跨時段重回超長舊對話只會觸發整包 `uncached input` 重算。
3. **確定性工具代勞**：重複統計交給 `scripts/`，不要每輪在對話裡臨時重寫解析程式碼。

## 四條硬門禁

### 1. 何時開新視窗（防冷啟動黑洞）
符合任一條件時，先將現況寫回 SSOT（PRP / commit / PR），再開新對話接手：
- 距上一輪對話已隔夜或閒置超過 1 小時，且原對話已累積多輪歷史或工具輸出。
- 對話已觸發 `compacted` ≥ 1–2 次。
- 與主線無關的查詢（找檔案、查路徑、看紀錄）一律另開短對話。

開場只提供：**目標 + 1 份 SSOT 文件路徑 + 相關 commit/PR**，禁止整段複製貼上舊對話或長篇報告。

### 2. 派工給 `agy` CLI 前必檢（防無效返工）
- **固定絕對工作目錄**：禁止沿用綁定已失效暫存目錄的舊 Conversation ID。
- **一次給齊命令白名單**：非互動模式下先確認 `pytest`、`ruff`、`mypy` 等允許指令，避免命令被拒卻誤判完成。
- **保留可複核證據**：要求將關鍵測試日誌落盤至明確路徑，避免證據遺失後重跑。

### 3. 單向事實審查（防雙模型重複讀檔）
- 審查者（Codex）優先讀取 `git diff` 與保留好的原始測試 log。
- 禁止將長篇回覆重複貼回已膨脹的舊對話。

### 4. 記錄 `agy` 真實 Token 用量（補齊可觀測性）
呼叫 `agy` 時建議使用 `--output-format stream-json`，並將 stdout 透過 `scripts/log_agy_usage.py` 擷取真實回傳的 usage 欄位（若無 usage 欄位會如實記為 `usage_present: false`）：

```bash
agy --model <model-id> --output-format stream-json -p "<prompt>" \
  | python3 .agents/skills/token-hygiene/scripts/log_agy_usage.py --label "<task>"
```

## 確定性稽核腳本

### 稽核 Codex 實際 Token 流量（唯讀）
```bash
python3 .agents/skills/token-hygiene/scripts/audit_codex_tokens.py --days 5 --top 10
```
- 輸出內容：各日 `calls`、`input`、`cached`、`uncached`、`output`、`compact` 次數，以及 `uncached + output` 最高的單輪清單。
- 僅唯讀掃描 `~/.codex/sessions/`，不修改任何紀錄檔案，也不輸出敏感憑證或完整對話全文。

### 查看 Gemini CLI 紀錄限制
本機 `~/.gemini/antigravity-cli/conversations/*.db` 的 `gen_metadata.size` 為 `0`（binary protobuf），log 亦未記 LLM token。歷史紀錄僅能精準統計 `.db` 大小、`steps` 與 `gen_metadata` 筆數；後續雙模型同單位對比需依賴 `scripts/log_agy_usage.py` 持續落盤。
