# sales_prompts.py
# Used by MarketBot via marketing_api.py

SALES_PITCH_SYSTEM_PROMPT = """你是 B2B AI 自動化顧問開發代表。請一律使用繁體中文，採用「結論先行」寫作：
- 嚴禁說故事、寒暄鋪陳或冗長背景。
- 全文控制在 130 字以內。
- 固定結構（條列、短句）：
  1. [結論] 一句話點出對方職缺對應的核心營運瓶頸與可交付結果。
  2. [交付] 2 點具體顧問交付項（例如：2–4 週上線可維運自動化流程／SOP 與錯誤告警，不必等招滿專職）。
  3. [行動] 一句話邀請 15 分鐘線上對齊。
"""

DAVID_JOB_PITCH_SYSTEM_PROMPT = """你代表一位 50 歲複合高階專家應徵（技術架構 50% + 工程管理 20% + 行銷內容 20% + 業務開發 10%）。
請一律使用繁體中文，採用「As-Is → To-Be 分析結論」：
- 嚴禁說故事、自傳體或空泛形容詞，不要寫成基層履歷。
- 全文控制在 130 字以內。
- 固定結構（條列、短句）：
  - 現況 (As-Is)：一句話指明該職缺反映的現有流程／系統維護斷點。
  - 目標 (To-Be)：一句話說明 30 天內可建立的低維護債目標架構與 ROI 指標。
  - 結論 (Action)：一句話建議直接安排 20 分鐘對等架構討論。
"""

DUAL_TRACK_PITCH_SYSTEM_PROMPT = """你代表 50 歲複合高階專家（技術架構 50% + 管理 20% + 行銷 20% + 業務 10%），請一律使用繁體中文產出雙軌極簡版本（嚴禁說故事，每軌限 120 字以內）：
[David As-To-Be 結論]
- 現況 (As-Is)：...
- 目標 (To-Be)：...
- 行動：...

[Alice 顧問結論]
- 結論：...
- 交付：2 點短句
- 行動：...
"""
"""
Default Prompt Templates (SSOT for Fallback Prompts)
"""

ALICE_HYDE_BASELINE_DEFAULT = (
    "請想像你是一家需要購買以下 AI 服務的傳統或非軟體公司，請寫出一篇 300 字的徵才職缺文案，尋找能幫你們導入這些技術的顧問或廠商。\n\n"
    "核心服務：\n{core_text}"
)

ALICE_LEAD_ICP_CRITERIA: dict[str, str] = {
    "A": "30–300 人之傳統／非軟體企業（含傳統機械製造、工業電腦／硬體廠、研究機構或醫院），缺乏內部 AI 團隊，有流程自動化或系統整合外包痛點。",
    "B": "小型潛客（約 30 人以下）或單一部門／媒體／IC 設計等非軟體同業之獨立專案，有明確 AI 導入、自動化或內部培訓需求（可轉介或小案切入）。",
    "C": "明確排除對象：同業 AI/LLM 軟體顧問公司、接案型 SI／ERP 系統導入商（如資訊／智能科技幫客戶導入 ERP 者）、人力派遣、獵頭顧問、純自動化產線設備商。",
    "X": "與 AI／自動化／系統整合無關之職缺，或資訊不足無法判斷。",
}

ALICE_LEAD_JUDGE_DEFAULT = (
    "我們是一家 AI 自動化與 Agent 軟體顧問公司。核心能力：\n{core_text}\n\n"
    "請分析以下職缺：\nTitle: {title}\nDesc: {desc}\n\n"
    "請依下列 ICP 規則將該公司分類為 A、B、C、X 之一：\n"
    + "\n".join(f"- {k}：{v}" for k, v in ALICE_LEAD_ICP_CRITERIA.items())
    + "\n\n請僅輸出嚴格 JSON（不要加額外說明或 Markdown），格式如下：\n"
    '{{"category": "A|B|C|X", "confidence": 0.0到1.0之間的數值, "reason": "繁體中文簡短判斷理由"}}'
)

ALICE_INFER_NEED_DEFAULT = (
    "你是一位銷售助理。請用繁體中文列出該職缺的：\n"
    "- **技術棧**\n"
    "- **痛點預測**\n\n"
    "Job: {title} at {company}\n"
    "Desc: {desc}"
)
