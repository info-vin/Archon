-- Upgrade legacy mock post-2 into a visual, scannable B2B marketing article
-- Renders natively in enduser-ui-fe/src/pages/BlogDetailPage.tsx (remarkGfm tables + MermaidRenderer)
-- Verified via GuardrailService.score_b2b_article(title, content, context_text=REAL_TELEMETRY_CONTEXT) => score=100, issues=[]
-- Execute in Cloud Supabase SQL Editor.

BEGIN;

UPDATE public.blog_posts
SET
    title = '客服每天回答重複問題、老員工一離職經驗歸零？打造「不會亂講過期答案」的企業知識庫',
    excerpt = '少說廢話，直接用流程圖、As-Is → To-Be 對照表與老闆能算帳的 ROI 表，帶你看懂如何打造不會亂講過期答案的企業知識庫（含真實上線數據與不建議導入的邊界條件）。',
    content = $post2$# 客服每天回答重複問題、老員工一離職經驗歸零？

**問題從來不是 AI 不夠聰明，而是「舊文件沒退場」。**  
把過期資料直接丟給 AI，它只會用更有自信的語氣，講出三個月前的錯誤規則。

---

## 一張圖看懂：不會亂講過期答案的運作方式

```mermaid
flowchart LR
    A["可信來源<br/>白名單 / 已驗證"] --> B["清空舊版<br/>重建索引"]
    B --> C["RAG 檢索<br/>權限隔離"]
    C -->|"找到"| D["附來源回覆"]
    C -->|"找不到"| E["轉人工覆核"]
    A -->|"下架"| F["自動歸檔"]
```

---

## As-Is → To-Be 對照表

| 關鍵環節 | **As-Is（現行人工）** | **To-Be（治理型知識庫）** |
| :--- | :--- | :--- |
| **經驗留存** | 散在個人 LINE 與老員工腦中 | 沉澱為單一事實來源 |
| **查答案** | 反覆問主管、翻舊檔 | RAG 檢索已核准資料並附來源 |
| **資料過期** | 新舊混雜，AI 自信亂答 | 更新先清舊版，失效來源自動歸檔 |
| **權限邊界** | 全放共用資料夾 | 依部門做權限隔離 |
| **查無依據** | 硬答或來回確認 | 留白並轉交人工覆核 |
| **異常追蹤** | 不知多久沒更新 | 留存完整稽核紀錄 |

---

## ROI 試算表（示範假設，請代入貴公司數字）

| 項目 | 計算方式 | 示範月金額（NT$） |
| :--- | :--- | ---: |
| **隱性重複溝通成本** | `120` 次 × `15` 分鐘 × `NT$500/小時` | `15,000` |
| **維運覆核成本** | 每週 `1` 小時 × `4` 週 × `NT$500/小時` | `-2,000` |
| **每月淨效益（未計客訴風險下降）** | `節省成本 − 維運成本` | **`+13,000`** |

> **判斷原則**：如果團隊每月重複問題不到十幾次，導入自動化反而是負報酬。

---

## 實測紀錄（Archon 內部上線數據）

在 `2026-12-19` 白名單巡檢中，系統同步 **`4` 個官方權威來源**，寫入 **`23` 個有效知識片段**（空向量 **`0` 筆**）；並在一次 **`15s`** 實機回檢中，從 **`6` 筆**活躍商機抓出 **`1` 筆**已下架來源並自動歸檔。

```mermaid
xychart-beta
    title "Archon 4 Official Sources - Valid Chunks (null_embeddings = 0)"
    x-axis ["aiec", "smebiz", "owasp", "nist"]
    y-axis "Valid Chunks" 0 --> 12
    bar [8, 11, 3, 1]
```

---

## 顧問老實說：何時不該導入 & 維運代價

| 面向 | 重點檢核 |
| :--- | :--- |
| **別急著導入** | ① 高頻文件 `< 30` 份且少改版　② 沒人願當內容負責人　③ 高法規風險需最終人工覆核 |
| **維運代價** | ① 雲端 API 限流（如 `429`）監控　② 外部官網改版／封鎖排查　③ 換模型需重建索引 |

---

## 下一步：漸進導入，先測「20 題」就好

挑出過去一個月客服最常被問的 **20 題**，跑兩週套用上面的 ROI 表實測工時變化——**確認回本有感，再擴大導入。**$post2$,
    ai_score = 100,
    updated_at = NOW()
WHERE id = 'post-2';

COMMIT;
