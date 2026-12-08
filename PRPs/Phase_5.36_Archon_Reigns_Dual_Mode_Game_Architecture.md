# Phase 5.36: 《Archon: AI 導入決策沙盤 (AI Readiness Tabletop Simulator)》高 ROI 商務架構 (PRP)

> **狀態**：**Completed（2026-12-08 實機驗證與全量門禁通過）**
> **實作與止血總結**：
> 1. ✅ **音訊資產已搶救**：`archon-agency-tycoon/Assets/Sound/*.wav` 6 首 BGM/SFX 已以 `ffmpeg` 轉為輕量 `.mp3` 並存放於 [enduser-ui-fe/public/games/reigns/audio/](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/public/games/reigns/audio)。
> 2. ✅ **破圖債與失效 CI 已拔除**：已移除 `archon-agency-tycoon/`、59 MB `enduser-ui-fe/public/games/card-battler/` 與 `.github/workflows/ci.yml` 失效 `godot-tests`，並於 [PublicLayout.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/components/layout/PublicLayout.tsx) 切換導覽入口為 `AI 導入沙盤`。
> 3. ✅ **原 Godot 卡牌專案完整保留**：`recontextualization/`（201 MB）**全部保留不動**，並已白名單壓縮 16 張 `.webp` 與 3 檔 `.ogg`（總計 `1.1 MB` / 25 檔）。
> 4. **戰略轉向（A → C'）**：聚焦 B2B 決策沙盤＋動態體檢 PDF 漏斗（寫入 `leads`），廢除低 ROI 的「Founder 網頁審批」與「60 張滾動牌庫」，多人 WebSocket 同步則依 YAGNI 延後至首場付費工作坊成交後再建。

---

## 1. 商業 ROI 模型：為什麼轉向「B2B AI 導入決策沙盤」？

過去純內部儀表板套皮、固定問卷小遊戲或追求社群自嗨，皆無法替 Archon 帶來可觀的現金流回報。市場數據（Engineering as Marketing / B2B Tabletop Exercises）證明，將同一套《Reigns》二元決策引擎轉為 **企業 AI 導入決策沙盤**，可直接對接 **3 條高 ROI 變現路徑**：

| ROI 路徑 | 目標受眾與場景 | 核心轉換機制 | 市場基準與商業價值 |
| :--- | :--- | :--- | :--- |
| **1. 企業沙盤工作坊（現階段以單機投影帶場）** | 雙北中小企業內訓、高階主管 20 分鐘／半天提案 | 現場投影由主講人領讀滑牌表決，或會前先試玩預熱，直接聚焦「業務派 vs. 資安派」決策分歧（多人 WebSocket 連線待首場付費工作坊成交後再擴充，嚴守 YAGNI） | 國際 B2B AI Tabletop 報價 **US\$1,500–\$5,000／場**（對應台灣顧問工作坊 **NT\$5 萬～15 萬／場**）；完課率 > 90% |
| **2. 行為遙測 → 免費玩完解鎖《風險體檢 PDF》** | 官網訪客、冷開發回覆者、展覽掃碼 | **前置不鎖表單**，玩家免費玩完拿黑色幽默結局；輸入公司 Email 即解鎖基於其 12 次滑牌行為動態歸一化生成的 **瑞士白底《AI 導入風險體檢 PDF》** | 互動模擬器訪客轉名單率 **15%–35%**（傳統靜態白皮書僅 1%–3%），停留 3–8 分鐘；複用 [briefing_renderer.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/briefing_renderer.py)（\$0 新輪子）並寫入 `leads` 供 Alice 跟進 |
| **3. Alice 20 分鐘會前破冰誘餌** | B2B 陌生開發與會前預熱 | 在開發信附上一句話連結，客戶會前花 3 分鐘滑完沙盤，Alice 在開會前即握有對方「資安紀律／成本控管／速度激進度」真實盲點數據 | 客戶帶著預教育共識入會，縮短信任建立時間並提高 20 分鐘會議成交率 |

### 1.1 實測 As-Is → To-Be 落差分析（零猜測、物理對帳）

以下全數依本機檔案與已實測數值對帳，不帶任何臆測：

| 維度 | 現行實況 (As-Is) | 目標架構 (To-Be) | 對現在 Archon 專案的實際影響 |
| :--- | :--- | :--- | :--- |
| **1. 前端封包與載入路徑** | [GamePage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/pages/GamePage.tsx#L17-L43) 以 `iframe` 載入 `/games/card-battler/index.html`，實測 `public/games/card-battler/` 體積達 **59 MB**（需手動開 Godot 匯出 WASM） | React 原生引擎 + [public/games/reigns/](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/public/games/reigns)（Wave 0 實測僅 **1.1 MB**：16 張 `.webp` `768K` ＋ 9 檔 `.mp3`/`.ogg` `364K`） | 總體積縮減 **98%**、免手動 Godot Export，徹底消除 HTML5 `< 3.2s` 跳出率死線問題 |
| **2. 商業定位與漏斗整合** | 現行 [game_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/game_api.py)（51 行）與 [game_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/game_service.py)（48 行）僅存 `funds`/`reputation` 兩個數字，與 `leads`、PDF 零連動 | 補齊 Archon 唯一缺少的 **Inbound 主動留資入口**：玩家滑牌遙測直寫既有 `leads` 並複用 `BriefingTheme.SWISS` 產出體檢 PDF | 不再只有 Outbound 爬蟲冷開發；Alice 20 分鐘會議前即可握有客戶真實盲點 |
| **3. 數值與設定治理 (SSOT)** | 舊 Godot 腳本與最初探針將分數切點、背景遮罩與診斷分數（如 `84`/`22`）寫死於程式中 | 全數收斂進 `ReignsGameConfig`（[settings.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/settings.py) ＋ `archon_settings`）＋ DB JSONB 卡牌；PDF 4 軸分數改採**已滑過卡牌理論極值動態歸一化** | 前後端 0 魔術數字、改營運門檻與文案免改碼重佈 |
| **4. 視覺亮度與美術活化** | `recontextualization/`（201 MB）長期閒置未產生商業產出；前版探針背景遮罩 `0.78 → 0.92` 過暗掩蓋原畫 | 保留 `recontextualization/` 原檔 100% 不動，壓縮 16 張輕量 WebP；背景遮罩改為可配置輕量漸層 `0.38 → 0.56` 還原原畫明亮度 | \$0 新美術費即可讓原畫細節透出，兼顧文字對比與視覺辨識度 |
| **5. 資產安全與 CI 健康度** | `archon-agency-tycoon/`（16 MB 破圖）＋ `.github/workflows/ci.yml` 失效 `godot-tests`（引用不存在的 `arena`）拖垮 CI | Part A 已拔除破圖目錄與失效 CI Job；Wave 0 嚴格白名單複製，實測 `public/games/reigns/` 共 **25 檔（僅 `.webp`/`.mp3`/`.ogg`）** | 零 `.gd`/`.import`/內部設定洩漏風險，前端 TypeScript 與 CI 回歸綠燈 |
| **6. 階段範圍控管 (YAGNI)** | 過去曾嘗試同時做 3 款遊戲、22 份微補丁 PRP 或預建過度複雜架構 | 本期**暫不建構多人即時 WebSocket 同步房號伺服器**，專注打通「單機沙盤／會前試玩 → 動態體檢 PDF → `leads` 寫入」閉環 | 工時聚焦唯一能立即幫業務成交的流程，等第一場付費工作坊需求成立再加多人房間 |

---

## 2. 遊戲設計核心規範 (Game Design Spec — MDA 與防重演)

從過去 [Phase 5.8.2](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.2_Recontextualization_Gameplay_Loop.md)、[5.8.4](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.4_UX_and_Tutorial_Enhancements.md)、[5.8.5](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.5_Workshop_Synthesis.md)、[5.8.6](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.6_Non_Linear_RPG_Progression.md)、[5.8.18](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.18_TDD_Alignment.md) 與 [TDD_Agent_Card_Battler.md](file:///Users/vincenta/GoogleKwok022/Archon/docs/game_design/TDD_Agent_Card_Battler.md) 吸取血淚教訓，本引擎嚴格落實以下 **5 項遊戲設計鐵律**：

1. **前 3 張牌即教學（零彈窗、零術語牆）**：
   - 徹底禁絕 `min_score`、`Data Poisoning`、`apscheduler`、`PGRST205`、`401` 等工程黑話；一切系統故障必須轉譯為**企業老闆聽得懂的商業與人性代價**。
   - 嚴禁獨立彈窗教學或紅框閃爍補丁：第 1 張必是秒懂商業兩難、第 2 張體感傾角預覽、第 3 張引爆一顆小型因果伏筆，30 秒內自然學會規則。
2. **單槽神器制（1-Slot Relic，嚴禁合成／升級膨脹）**：
   - 嚴禁重蹈 `5.8.5` 合成爐與 `5.8.6` 天賦星盤的過度設計覆轍。
   - 通關或觸發特定結局解鎖的 10 張 `action_*.png` 不是無用貼紙：玩家開局（重玩／工作坊進階挑戰）**僅能裝備 1 張神器**作為被動護身符（例如：`action_reranker` 抵銷一次信任歸零、`action_xray` 偷窺延遲伏筆引爆回合），低維護成本創造 Roguelite 重玩動力。
3. **《Reigns》資訊迷霧＋危機回饋（Juice，拒當問卷）**：
   - 左右拖曳或懸停選項時，只於 4 條核心指標上方顯示**受影響的圓點尺寸（大圓點／小圓點），絕對不直接劇透「+15 / -20」精準數字與正負號**，維持決策張力。
   - 任一指標落入警戒區（`<= 20` 或 `>= 85`）觸發脈動警示、邊緣視覺壓力與緊湊音效／背景樂切換；因果反噬卡進場伴隨微震動與警示音。
4. **三幕式 12 回合張力曲線與 Delta 預算**：
   - **Act 1（第 1–3 回合，暖身與埋雷）**：單卡變動鎖定 `±8 ~ ±15`（保證不會莫名其妙前 3 步暴斃），固定埋入 1 顆因果伏筆。
   - **Act 2（第 4–8 回合，派系逼宮與業力引爆）**：單卡變動放大至 `±15 ~ ±25`，因果反噬卡插隊引爆，Alice（衝業績）、Bob（搶聲量）、Charlie（卡資安／算力）、David（組織與人才誘惑）互相拆台。
   - **Act 3（第 9–12 回合，終局鋼索）**：單卡變動 `±20 ~ ±35`，董事會稽核／API 中斷／公關炎上／挖角攤牌連環逼近，決定走向「第 12 季穩健落幕」或 **8 條極端死亡結局＋1 條 David 隱藏結局**。
5. **雙邊 0% / 100% 平衡 ＋ 正負情緒節拍 ＋ 黑色幽默結局**：
   - 每條指標維持雙邊死亡線（歸零破產／爆表反噬），杜絕單邊無腦選好人；每張牌兩側選項皆有真實短期甜頭與長期代價。
   - 結局採用黑色幽默稱號與毒舌評語，加上 Wordle 式無雷戰績複製與「體檢 PDF」領取入口，把負向死亡轉化成願望分享與留資轉換點。

---

## 3. 系統架構與「行為遙測 → 體檢 PDF」流向圖

```mermaid
flowchart TD
    Visitor["訪客 / 企業主管進入 /game/reigns"] --> Engine["React 輕量 Reigns 引擎<br/>(Daily Seed 或標準 12 卡沙盤 / 現場投影帶場)"]
    Engine -->|"12 次滑牌靜默累積"| Telemetry["4 維度決策遙測<br/>(依實際滑過卡牌理論極值動態歸一化，0 硬編碼)"]

    Telemetry -->|"任一指標 <= min / >= max 或撐過 12 回合"| Outcome["免費展示：黑色幽默結局 + 1 張神器解鎖 + Wordle 無雷分享"]

    Outcome -->|"選填公司 Email 解鎖深度報告"| ReportAPI["POST /api/game/public/diagnostic-report"]
    ReportAPI -->|"複用 Phase 5.31 PDF 引擎 ($0 新輪子)"| BriefingRenderer["briefing_renderer.py (Swiss White PDF)"]
    ReportAPI -->|"寫入動態盲點與 20m 議程"| LeadsDB[("Supabase leads (供 Alice 20 分鐘會議破冰)")]
```

---

## 4. 精簡資料策略與 SSOT / DRY 邊界（拒絕資料膨脹）

### 4.1 資料策略（少而精，零執行期 `git log` / 零 LLM Token）
1. **公開劇本作為 SSOT**：鎖定 **12 張主線兩難卡 ＋ 3 張因果反噬卡**（可選極少數工作坊產業換皮卡），由 `game_reigns_cards` 儲存（或直接配合版控 Seed），**永久不設「無限自動累積 60 張」機制，執行期 0 次呼叫 `git log` 與 LLM**。
2. **行為遙測寫入既有 `leads`**：玩家自願填寫公司 Email 領取《AI 導入風險體檢 PDF》時，呼叫既有 [lead_handler.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/marketing/lead_handler.py) 模式（共用規範寫入 `leads`），將 4 維度決策分數與最致命 2 個盲點存進 `notes` / `metadata`，讓 Alice 開會直接命中痛點。
3. **複用 `user_game_saves`（主鍵 `user_id`，無 `id` 欄）** 與 **`game_reigns_daily_runs`**：僅存必要匿名戰績統計與已解鎖神器圖鑑（`Workshop Room Code` 多人同步資料表待首場付費工作坊成交後再建，嚴守 YAGNI）。

### 4.2 後端 `ReignsGameConfig` SSOT 與複用清單
- **SSOT 配置**：於 [settings.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/schemas/settings.py) 新增 `ReignsGameConfig(BaseModel)`，統一納管 `reigns_deck_size: int = 12`、`reigns_initial_meter_value: int = 50`、`reigns_meter_min: int = 0`、`reigns_meter_max: int = 100`、`reigns_warning_low: int = 20`、`reigns_warning_high: int = 85`、`reigns_fog_big_delta_threshold: int = 14`、`reigns_diagnostic_high_risk_max: int = 35`、`reigns_diagnostic_moderate_max: int = 65`、`reigns_bg_overlay_top_alpha: float = 0.38`、`reigns_bg_overlay_bottom_alpha: float = 0.56`、`reigns_bgm_default_volume: float = 0.35`、`reigns_sfx_default_volume: float = 0.65`、`reigns_default_bgm_track: str = "bgm_cyberpunk"`，由 `/api/game/public/daily-deck` 下發給前端，前後端 0 重複硬編碼。
- **零寫死動態體檢演算法**：4 維度遙測分數依「該局實際走過的卡牌與選項理論最小／最大可能累計值」動態歸一化至 `0–100`；PDF 中呈現的 2 個最大盲點與 20 分鐘會議切入點直接抽取自**玩家當局扣分最重的 2 張實際決策卡**，嚴禁寫死分數或範例文案。
- **零新輪子複用**：
  - 體檢 PDF 渲染：直接複用 [briefing_renderer.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/system/briefing_renderer.py) 既有的 `BriefingTheme.SWISS` Playwright 無頭管線。
  - DB 查詢：複用 `BaseRepository` 安全查詢（嚴禁 `.single()`）。
  - BGM / SFX 音訊：直接使用 Wave 0 已搶救完成的 [audio/](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/public/games/reigns/audio) `.mp3` 與 `recontextualization/assets/maaack/Sourced/Sounds/` 卡牌 `.ogg`（採首次手勢解鎖播放，合規不報 `NotAllowedError`）。

---

## 5. 歷史踩坑防重演 4 道工程門禁（封存 PRP 對帳結論）

針對過去 [Phase 5.8.11](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.11_Hardcoding_and_Disconnect_Fix.md)、[5.8.13](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.13_Art_Refinement_And_Validation_Fix.md)、[5.8.14](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/archive/phase_5.8/Phase_5.8.14_Gamified_UI_UX_Overhaul.md) 與 [Phase 5.21](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/Phase_5.21_Security_Broken_Loops_and_Game_Migration.md) 曾發生的失敗，強制加入以下 4 道防線：

1. **公開資產嚴格白名單門禁（防 Phase 5.21 靜態曝險）**：複製到 `enduser-ui-fe/public/games/reigns/` 的檔案**僅限**壓縮後圖片與音檔（`.png`/`.webp`/`.mp3`/`.ogg`），嚴禁帶入 `.gd`、`.tscn`、`.import`、內部 Prompt 或設計文件。
2. **雲端 Schema 實體探針（防 Phase 5.21 `PGRST205`）**：Migration SQL 於雲端執行後，必須實跑唯讀探針確認新表回傳 `HTTP 200`（0 `PGRST205`）；操作 `user_game_saves` 一律以 `user_id` 為鍵，嚴禁選取不存在的 `id` 欄。
3. **單一 `reignsAssets.ts` Manifest ＋ 單屏 Hub（防 Phase 5.8.11 / 5.8.14）**：所有圖音路徑收斂至單一型別化查表 `REIGNS_ASSETS`，禁止元件散落字串路徑；遊玩、神器選配、結局與報告領取全部在單一畫面完成（不跳轉多層選單）。
4. **Playwright 反佔位＋100% 繁中＋0 404 門禁（防 Phase 5.8.13 虛假驗證）**：E2E 必須開啟 Console 與 Network 監聽，嚴格斷言所有圖音皆 `HTTP 200`、每張 `<img>` 皆 `complete && naturalWidth > 0`、畫面上無未翻譯英文除錯字樣洩漏（如 `Input 1`、`undefined`、`null`），並產出主畫面／滑牌／結局／PDF 截圖公證。
5. **`UI_STANDARDS.md` 合規**：遵守 [UI_STANDARDS.md](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/ai_docs/UI_STANDARDS.md) 靜態 Tailwind v4 查表類別、雙主題 `dark:` 支援、響應式 `min-w-0` 防溢位與鍵盤/減弱動態無障礙規範。

---

## 6. 分階段執行計畫與實測結論 (Completed)

- **Step 0（劇本紙上驗貨）✅ 已完成**：[Phase_5.36_Reigns_B2B_Script_v1.md](file:///Users/vincenta/GoogleKwok022/Archon/PRPs/Phase_5.36_Reigns_B2B_Script_v1.md) 12 張主線＋3 張因果反噬卡＋8+1 結局。
- **Wave 0（圖片／音效搬運與白名單）✅ 已完成**：6 首 `.mp3`、3 首卡牌 `.ogg` 與 16 張 `.webp`（總計 `1.1 MB` / 25 檔）已就位於 [public/games/reigns/](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/public/games/reigns)。
- **Wave 1（Database & Seed）✅ 已完成**：[20261207_phase_5_36_reigns_tabletop.sql](file:///Users/vincenta/GoogleKwok022/Archon/migration/20261207_phase_5_36_reigns_tabletop.sql) 已於雲端執行，[seed_reigns_cards.py](file:///Users/vincenta/GoogleKwok022/Archon/scripts/seed_reigns_cards.py) 實測 `CLOUD_PROBE_OK`（0 `PGRST205`）與 `SEED_OK active_cards=15`。
- **Wave 2（Backend SSOT, API & PDF 串接）✅ 已完成**：完成 `ReignsGameConfig` SSOT、[reigns_deck_service.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/services/reigns_deck_service.py)（`get_reigns_deck_service()` 惰性初始化、動態極值歸一化、複用 `BriefingTheme.SWISS` 與 `LeadHandler`）、[game_api.py](file:///Users/vincenta/GoogleKwok022/Archon/python/src/server/api_routes/game_api.py)（`ChoiceSide` `StrEnum`）。
- **Wave 3（Frontend《Archon: AI 導入決策沙盤》）✅ 已完成**：拆分 [ReignsTabletop.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/game/ReignsTabletop.tsx)（`400` 行）、[ReignsCardStage.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/game/ReignsCardStage.tsx)、[ReignsEndingView.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/game/ReignsEndingView.tsx)、[DiagnosticReportDialog.tsx](file:///Users/vincenta/GoogleKwok022/Archon/enduser-ui-fe/src/features/game/DiagnosticReportDialog.tsx)（單屏 Hub、資訊迷霧圓點、調亮背景 `0.38→0.56`、原生 `<dialog>`、Autoplay 合規音訊）。*註記實況：10 張單槽神器目前於局內已接線 `action_reranker`、`action_keyword`、`action_xray`（其餘 7 張目前顯示解鎖與效果說明，待後續迭代補齊）。*
- **Wave 4（端到端全門禁公證）✅ 已完成**：`make phase-audit`（0 Monolith、313 檔 0 mypy 錯誤、HF Space `RUNNING`）、`make test-be`（`1182 passed, 9 skipped, 4 xfailed`）、`npx tsc --noEmit`（0 錯誤）、`vitest run`（`1 passed`）與 Playwright 實機 E2E（0 404、`naturalWidth > 0`）全數通過。
