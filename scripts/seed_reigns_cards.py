#!/usr/bin/env python3
"""Idempotent seed and cloud schema probe for Phase 5.36 Reigns tabletop cards."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
PYTHON_DIR = ROOT_DIR / "python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from dotenv import load_dotenv  # noqa: E402

METER_KEYS = ("cash", "trust", "compute", "buzz")
TELEMETRY_KEYS = ("speed_aggression", "security_discipline", "cost_control", "org_alignment")
VALID_ROLES = ("alice", "bob", "charlie", "david")
BANNED_JARGON = ("PGRST205", "apscheduler", "401", "min_score", "Data Poisoning", "Test Corp")


def _choice(
    label: str,
    cash: int,
    trust: int,
    compute: int,
    buzz: int,
    speed_aggression: int,
    security_discipline: int,
    cost_control: int,
    org_alignment: int,
    reaction: str,
    *,
    plant_flag: str | None = None,
    blind_spot_summary: str | None = None,
    agenda_topic: str | None = None,
) -> dict[str, Any]:
    """Build a normalized choice payload matching the game_reigns_cards JSONB contract."""
    return {
        "label": label,
        "delta": {
            "cash": cash,
            "trust": trust,
            "compute": compute,
            "buzz": buzz,
        },
        "telemetry": {
            "speed_aggression": speed_aggression,
            "security_discipline": security_discipline,
            "cost_control": cost_control,
            "org_alignment": org_alignment,
        },
        "reaction": reaction,
        "plant_flag": plant_flag,
        "blind_spot_summary": blind_spot_summary,
        "agenda_topic": agenda_topic,
    }


REIGNS_CARDS: list[dict[str, Any]] = [
    # --- Act 1: 暖身與埋雷 (Cards 01-03, ±8 ~ ±15) ---
    {
        "card_key": "card-01-shadow-ai",
        "act": 1,
        "sort_order": 1,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "alice",
        "role_label": "業務總監 · 業績擴張",
        "title": "業務部偷跑的外掛",
        "prompt_text": "老闆，我用私人信用卡訂了國外 AI 工具整理客戶名單，這週簽約率多三成！IT 要我關掉，我該聽誰的？",
        "left_choice": _choice(
            "默許他繼續衝業績",
            cash=12, trust=-10, compute=-8, buzz=6,
            speed_aggression=15, security_discipline=-18, cost_control=5, org_alignment=-5,
            reaction="太棒了，下個月業績獎金我先謝老闆！",
            plant_flag="FLAG_SHADOW_AI",
            blind_spot_summary="為衝短期簽約率默許業務使用未審查外部工具，使客戶名單暴露於再訓練與外流風險。",
            agenda_topic="盤點業務端目前私下使用的外部 AI 工具與資料脫敏邊界",
        ),
        "right_choice": _choice(
            "立刻叫停，改走合規評估",
            cash=-10, trust=10, compute=8, buzz=-6,
            speed_aggression=-10, security_discipline=15, cost_control=-5, org_alignment=8,
            reaction="好吧⋯⋯那這季少掉的兩張急單，您別怪我沒提醒。",
            blind_spot_summary="急停合規審查守住底線，但缺乏替代的自動化業務流程導致短期推進放緩。",
            agenda_topic="建立不拖垮成交速度的輕量級業務 AI 合規白名單",
        ),
    },
    {
        "card_key": "card-02-friday-bot",
        "act": 1,
        "sort_order": 2,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "charlie",
        "role_label": "技術合規官 · 系統把關",
        "title": "總經理想要的 AI 萬能客服",
        "prompt_text": "董事長指定週五前讓官網客服全面換成 AI 自動回覆，還說「不用測試太久」。直接上線只要兩天，補齊防呆把關要兩週。",
        "left_choice": _choice(
            "週五準時上線交差",
            cash=10, trust=-12, compute=-10, buzz=12,
            speed_aggression=15, security_discipline=-12, cost_control=8, org_alignment=-8,
            reaction="系統是上線了，但我建議公關電話先充飽電。",
            plant_flag="FLAG_HALUCINATION_BOT",
            blind_spot_summary="在缺乏輸出防呆與人工覆核閘門的情況下強行上線客服機器人，埋下胡亂報價風險。",
            agenda_topic="為面向客戶的 AI 生成流程補齊承諾攔截與最低風險測試基線",
        ),
        "right_choice": _choice(
            "頂住高層壓力跑完兩週測試",
            cash=-12, trust=12, compute=12, buzz=-8,
            speed_aggression=-12, security_discipline=15, cost_control=-8, org_alignment=5,
            reaction="董事長臉色很沉，但至少客戶不會被亂開 1 折優惠券。",
        ),
    },
    {
        "card_key": "card-03-viral-case",
        "act": 1,
        "sort_order": 3,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "bob",
        "role_label": "內容策略長 · 品牌聲量",
        "title": "行銷長的爆紅實戰文",
        "prompt_text": "我們把幫傳統製造業導入 AI 省下四成人工審核的時間寫成案例，但我建議直接放上真實數據對比，法務則堅持全部打馬賽克。",
        "left_choice": _choice(
            "直球公開真實數據衝聲量",
            cash=8, trust=-10, compute=0, buzz=15,
            speed_aggression=10, security_discipline=-10, cost_control=0, org_alignment=5,
            reaction="留言區已經炸了，明天開始準備接同行與媒體電話！",
            blind_spot_summary="過度揭露未經客戶書面同意的實戰數據，易引發合約保密與同行爭議。",
            agenda_topic="制定對外實證案例的去識別化規範與客戶授權檢核點",
        ),
        "right_choice": _choice(
            "全數去識別化再發布",
            cash=-6, trust=14, compute=0, buzz=-8,
            speed_aggression=-8, security_discipline=12, cost_control=0, org_alignment=5,
            reaction="文章很安全、客戶很安心，就是讚數少了一半。",
        ),
    },
    # --- Act 2: 派系逼宮與業力引爆 (Cards 04-08, ±15 ~ ±25) ---
    {
        "card_key": "card-04-dirty-rush",
        "act": 2,
        "sort_order": 4,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "alice",
        "role_label": "業務總監 · 大廠急單",
        "title": "老字號大廠的三天急單",
        "prompt_text": "上市製造大廠急簽兩百萬年約！唯一條件是三天內把五年紙本報價單直接餵進 AI 產出試算表，先別管欄位髒不髒與權限切分！",
        "left_choice": _choice(
            "先簽合約，邊跑邊補破網",
            cash=24, trust=-18, compute=-20, buzz=10,
            speed_aggression=18, security_discipline=-20, cost_control=-10, org_alignment=-12,
            reaction="兩百萬入帳！至於系統冒煙⋯⋯交給技術部頂住！",
            plant_flag="FLAG_DIRTY_DATA_DEBT",
            blind_spot_summary="為搶大廠急單跳過原始文件清洗與權限切分，造成髒資料雪崩與運算雪球債。",
            agenda_topic="示範如何用低成本前處理閘門兼顧三天交期與資料品質隔離",
        ),
        "right_choice": _choice(
            "拒絕帶毒急單先清洗資料",
            cash=-18, trust=16, compute=15, buzz=-8,
            speed_aggression=-15, security_discipline=18, cost_control=10, org_alignment=10,
            reaction="客戶冷冷說去找別家廠商報價了，你最好賭得起。",
        ),
    },
    {
        "card_key": "card-05-talent-revolt",
        "act": 2,
        "sort_order": 5,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "david",
        "role_label": "營運與人才顧問 · 組織穩定",
        "title": "內部骨幹的反彈與挖角風聲",
        "prompt_text": "推動 AI 自動化後，兩位資深專案經理以為自己要被取代開始消極配合；同時外部獵頭開 1.6 倍薪水來挖你最核心的系統架構師。",
        "left_choice": _choice(
            "加薪留人並授權主導流程",
            cash=-22, trust=12, compute=16, buzz=0,
            speed_aggression=-5, security_discipline=8, cost_control=-18, org_alignment=22,
            reaction="帳面燒了一筆人事費，但核心大腦與交接知識留住了。",
            blind_spot_summary="留才支出大幅壓縮短期現金流，需把人工智慧投資轉化為可衡量的產能複利。",
            agenda_topic="設計讓資深人員成為流程驗證把關者的 AI 協作激勵分工",
        ),
        "right_choice": _choice(
            "改用精簡外包與高壓 KPI 補位",
            cash=15, trust=-12, compute=-18, buzz=-8,
            speed_aggression=10, security_discipline=-10, cost_control=15, org_alignment=-22,
            reaction="省下薪資預算，但下週交接文件只剩下三行便條紙。",
            plant_flag="DAVID_RESENTMENT_HIGH",
            blind_spot_summary="以高壓替代溝通導致核心人才流失與隱性知識斷層，自動化流程無人能維運。",
            agenda_topic="補救核心系統架構交接斷層與重建跨部門信任機制",
        ),
    },
    {
        "card_key": "card-06-bill-spike",
        "act": 2,
        "sort_order": 6,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "charlie",
        "role_label": "技術合規官 · 算力帳單",
        "title": "免費額度到期，算力帳單暴漲四倍",
        "prompt_text": "雲端廠商送的試用額度昨晚歸零了！因為之前沒設流量節流與模型分級，目前全公司都在燒高價旗艦模型跑簡單分類，財務長準備來找人。",
        "left_choice": _choice(
            "硬吞帳單保住最高品質不降階",
            cash=-24, trust=14, compute=15, buzz=6,
            speed_aggression=5, security_discipline=5, cost_control=-22, org_alignment=0,
            reaction="體驗絲滑無比，就是財務長剛剛進門時手在抖。",
            blind_spot_summary="缺乏模型大小分級與快取節流，讓簡單分類任務長期消耗旗艦算力預算。",
            agenda_topic="導入高低模型自動分流路由，在不降品質下壓低六成以上推論成本",
        ),
        "right_choice": _choice(
            "連夜改用輕量模型與限流排隊",
            cash=18, trust=-16, compute=-16, buzz=-10,
            speed_aggression=-8, security_discipline=5, cost_control=20, org_alignment=-6,
            reaction="帳單壓下來了，但主力客戶抱怨尖峰時段要轉圈十五秒。",
        ),
    },
    {
        "card_key": "card-07-vip-custom",
        "act": 2,
        "sort_order": 7,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "alice",
        "role_label": "業務總監 · 客製化誘惑",
        "title": "大客戶要求獨家客製化所有功能",
        "prompt_text": "最大金主非常滿意這次導入並願意追簽二期，唯一要求是把他們家獨有的特殊審批邏輯硬塞進產品核心，且下不為例！",
        "left_choice": _choice(
            "全部吞下去！金主就是天",
            cash=20, trust=24, compute=-20, buzz=-10,
            speed_aggression=5, security_discipline=-10, cost_control=-15, org_alignment=-15,
            reaction="客戶把我們當神主牌供著——直到工程團隊變成他的專屬外包。",
            blind_spot_summary="無節制答應單一客戶特規改寫主線，將標準產品退化為高維護負擔的客製專案。",
            agenda_topic="用外掛設定層取代核心改碼，守住單一事實來源與可規模化邊界",
        ),
        "right_choice": _choice(
            "畫出邊界，堅持標準化可組裝模組",
            cash=-16, trust=-15, compute=18, buzz=14,
            speed_aggression=5, security_discipline=12, cost_control=15, org_alignment=15,
            reaction="金主臉色臭了三天，但我們終於守住規模化複製的命脈。",
        ),
    },
    {
        "card_key": "card-08-kb-feeding",
        "act": 2,
        "sort_order": 8,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "bob",
        "role_label": "內容策略長 · 知識治理",
        "title": "跨部門知識庫誰來餵最新資料？",
        "prompt_text": "企業知識庫上線兩個月，問題不是模型不聰明，而是研發、業務、客服都不想手動更新最新報價與規格，舊檔案一直產出過期答案！",
        "left_choice": _choice(
            "建立自動審批並綁定部門更新績效",
            cash=-10, trust=15, compute=18, buzz=-8,
            speed_aggression=0, security_discipline=15, cost_control=10, org_alignment=14,
            reaction="前兩週大家哀號連連，但系統終於不再拿去年舊價目表回客戶了。",
        ),
        "right_choice": _choice(
            "放任 AI 自動爬全公司聊天群自己猜",
            cash=10, trust=-16, compute=-18, buzz=12,
            speed_aggression=18, security_discipline=-20, cost_control=12, org_alignment=-12,
            reaction="省事是真省事，但昨天 AI 差點把主管群組吐槽的對話摘要給客戶看。",
            blind_spot_summary="未切分公開標準文件與內部非正式對話群組，讓內部失言直接外流至對外問答。",
            agenda_topic="梳理跨部門文件生命週期與唯讀／審批後入庫的知識治理流程",
        ),
    },
    # --- Act 3: 終局鋼索 (Cards 09-12, ±20 ~ ±35) ---
    {
        "card_key": "card-09-pr-war",
        "act": 3,
        "sort_order": 9,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "bob",
        "role_label": "內容策略長 · 輿論決戰",
        "title": "同行發表會暗指你們只是「套殼假 AI」",
        "prompt_text": "競爭對手在大型論壇貼出你們早期失誤截圖，暗批你們毫無企業治理護欄。媒體與潛客群組都等著看你今天怎麼回應！",
        "left_choice": _choice(
            "公開治理架構與實證數據正面對決",
            cash=-15, trust=18, compute=-15, buzz=28,
            speed_aggression=12, security_discipline=10, cost_control=0, org_alignment=10,
            reaction="業界開始轉傳我們的資安與防呆清單，但流量湧入把伺服器撐到滿載！",
        ),
        "right_choice": _choice(
            "冷處理口水戰，預算全拿去回饋續約戶",
            cash=-18, trust=22, compute=10, buzz=-24,
            speed_aggression=-10, security_discipline=8, cost_control=10, org_alignment=8,
            reaction="老客戶續約率漂亮到不行，不過新潛客圈幾乎忘了我們。",
        ),
    },
    {
        "card_key": "card-10-cloud-blackout",
        "act": 3,
        "sort_order": 10,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "charlie",
        "role_label": "技術合規官 · 高可用備援",
        "title": "海外主模型供應商深夜無預警停權斷線",
        "prompt_text": "單一海外模型供應商凌晨突然鎖定區域配額，所有依賴它產出的自動化流程全面卡死！切換本地與多雲備援要立刻多吞雙倍算力費。",
        "left_choice": _choice(
            "立刻啟動多雲＋本地降階備援不斷線",
            cash=-28, trust=18, compute=28, buzz=10,
            speed_aggression=5, security_discipline=22, cost_control=-18, org_alignment=10,
            reaction="客戶早上一覺醒來完全沒發現昨晚驚魂，就是銀行帳戶瘦了一圈。",
        ),
        "right_choice": _choice(
            "掛出系統維護公告等官方申訴解封",
            cash=15, trust=-28, compute=-32, buzz=-20,
            speed_aggression=-10, security_discipline=-25, cost_control=20, org_alignment=-15,
            reaction="省下備援改造費，代價是整整兩天全公司業務改用電話手動道歉。",
            blind_spot_summary="將核心商業營運綁死在單一外部供應商且無離線／備援降階路徑，一點停權即全公司停擺。",
            agenda_topic="為高關鍵流程設計多供應商斷線備援與離線降階安全網",
        ),
    },
    {
        "card_key": "card-11-vc-gamble",
        "act": 3,
        "sort_order": 11,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "alice",
        "role_label": "業務總監 · 資本對賭",
        "title": "創投開出估值翻倍對賭協議 vs. 守住自主權",
        "prompt_text": "創投被我們的討論度吸引想重金入股，但合約附帶嚴苛對賭條款：半年內客戶數必須翻五倍，否則創始團隊經營權直接稀釋出局！",
        "left_choice": _choice(
            "簽下對賭協議！重金衝刺市佔",
            cash=35, trust=-20, compute=-24, buzz=26,
            speed_aggression=25, security_discipline=-12, cost_control=-25, org_alignment=-18,
            reaction="千萬資金進來了，全公司正式進入每晚十一點的數字追殺賽。",
            blind_spot_summary="在內部治理與算力穩定尚未成熟前背負對賭擴張KPI，極易將組織逼入過熱失控。",
            agenda_topic="在低風險前提下先鎖定一個高毛利標準試點，再決定是否放大資本投入",
        ),
        "right_choice": _choice(
            "婉拒毒藥條款，靠顧問與試點現金滾雪球",
            cash=-20, trust=20, compute=18, buzz=-15,
            speed_aggression=-15, security_discipline=12, cost_control=25, org_alignment=18,
            reaction="雖然少了一次媒體頭條，但我們還是這間公司唯一說了算的人。",
        ),
    },
    {
        "card_key": "card-12-board-boundary",
        "act": 3,
        "sort_order": 12,
        "is_backlash": False,
        "trigger_flag": None,
        "agent_role": "david",
        "role_label": "全體角色逼宮 · 年末大考",
        "title": "金控與製造龍頭最終驗收簡報",
        "prompt_text": "最後一哩路了！兩大指標客戶董事會要求當場表態：你要承諾明年「全面無人化自動放行」搶最大合約，還是誠實劃出「AI 提案、人類最終核准」邊界？",
        "left_choice": _choice(
            "押注「全面無人化自動決策」拿大單",
            cash=25, trust=-25, compute=28, buzz=22,
            speed_aggression=20, security_discipline=-20, cost_control=-10, org_alignment=-20,
            reaction="合約簽下來了——現在每一筆自動核銷只要出錯，法律責任都掛你名下。",
            blind_spot_summary="高風險流程缺乏人類最終簽核閘門（Human-in-the-Loop），將合規責任暴露在零防線之下。",
            agenda_topic="劃清 AI 自動草擬與人類最終核准權限（雙軌把關架構）",
        ),
        "right_choice": _choice(
            "堅持「AI 輔助、人類最終把關」雙軌契約",
            cash=-14, trust=20, compute=-10, buzz=-10,
            speed_aggression=-5, security_discipline=22, cost_control=12, org_alignment=22,
            reaction="現場稽核主管點頭笑了——這是今天唯一沒畫大餅的實話方案。",
        ),
    },
    # --- Backlash Cards: 因果反噬卡池 (3 張，依旗標插隊登場) ---
    {
        "card_key": "backlash-b1-shadow-leak",
        "act": 2,
        "sort_order": 101,
        "is_backlash": True,
        "trigger_flag": "FLAG_SHADOW_AI",
        "agent_role": "charlie",
        "role_label": "技術合規官 · 業力引爆",
        "title": "未授權外掛與客戶名單疑雲",
        "prompt_text": "還記得業務部偷用的國外工具嗎？免費條款寫明「輸入資料將用於模型再訓練」，剛才大客戶法務來函要求說明資料流向！",
        "left_choice": _choice(
            "全面清查、斷開外掛並向客戶坦白補救",
            cash=-22, trust=10, compute=12, buzz=-12,
            speed_aggression=-5, security_discipline=18, cost_control=-10, org_alignment=5,
            reaction="認賠付了鑑識顧問費，總算沒讓整筆大單直接撤簽。",
        ),
        "right_choice": _choice(
            "低調換掉帳號、冷處理等客戶忘記",
            cash=-5, trust=-26, buzz=-18, compute=-10,
            speed_aggression=6, security_discipline=-25, cost_control=0, org_alignment=-15,
            reaction="客戶沒忘記——他們直接把往來函發進採購黑名單通知書。",
            blind_spot_summary="面對影子 AI 資料流向質疑採取掩蓋冷處理，直接重創企業最難挽回的客戶信任。",
            agenda_topic="建立可稽核的外部 AI 呼叫日誌與一鍵斷線緊急開關",
        ),
    },
    {
        "card_key": "backlash-b2-bot-discount",
        "act": 2,
        "sort_order": 102,
        "is_backlash": True,
        "trigger_flag": "FLAG_HALUCINATION_BOT",
        "agent_role": "bob",
        "role_label": "內容策略長 · 業力引爆",
        "title": "AI 客服把 1 折當正式報價發出去",
        "prompt_text": "週五趕鴨子上架的 AI 客服昨晚被人套話，寫出「企業版一年免費試用」的截圖正在業界社群瘋傳，現在已有 17 家企業來截圖要貨！",
        "left_choice": _choice(
            "認賠提供前 17 家限時體驗，化危機為公關",
            cash=-26, trust=15, compute=-8, buzz=22,
            speed_aggression=0, security_discipline=10, cost_control=-15, org_alignment=10,
            reaction="虧了一筆導入工時，但業界一致盛讚你們敢做敢當。",
        ),
        "right_choice": _choice(
            "發聲明指稱遭惡意誘導，截圖一律作廢",
            cash=8, trust=-24, compute=5, buzz=-22,
            speed_aggression=0, security_discipline=5, cost_control=5, org_alignment=-10,
            reaction="省了這批試用成本，不過社群上整個月都在轉貼你們的推託截圖。",
            blind_spot_summary="對外 AI 回覆欠缺價格與承諾字詞的確定性護欄，引爆品牌公關危機。",
            agenda_topic="在生成回覆前後加上確定性業務規章護欄，徹底封鎖未授權報價",
        ),
    },
    {
        "card_key": "backlash-b3-dirty-cascade",
        "act": 2,
        "sort_order": 103,
        "is_backlash": True,
        "trigger_flag": "FLAG_DIRTY_DATA_DEBT",
        "agent_role": "charlie",
        "role_label": "技術合規官 · 業力引爆",
        "title": "髒資料雪崩造成自動報表全數停擺",
        "prompt_text": "先前沒清洗就硬餵進系統的五年舊報價單，今天連鎖污染了自動排程，大廠月結報表全數錯位亂碼，離交件只剩 4 小時！",
        "left_choice": _choice(
            "全體手動重對並連夜補寫隔離閘門",
            cash=-18, trust=12, compute=20, buzz=-6,
            speed_aggression=-5, security_discipline=15, cost_control=-8, org_alignment=-8,
            reaction="四小時死線前壓線送出，只是這筆加班與返工成本吞掉了半張合約毛利。",
        ),
        "right_choice": _choice(
            "先出簡化版交差，把問題推給對方原始格式",
            cash=-10, trust=-28, compute=-15, buzz=-15,
            speed_aggression=5, security_discipline=-20, cost_control=0, org_alignment=-15,
            reaction="把責任推給客戶原始檔案的那一刻，對方顧問已經在準備替換名單。",
            blind_spot_summary="資料入庫欠缺結構驗證閘門，導致單批異常文件污染下游全部自動化交付。",
            agenda_topic="導入結構化前檢與隔離失敗樣本機制，讓異常資料進不來、也不拖垮主線",
        ),
    },
]


def validate_cards(cards: list[dict[str, Any]] = REIGNS_CARDS) -> tuple[int, int]:
    """Deterministically validate card count, schema completeness, and absence of engineer jargon."""
    seen_keys: set[str] = set()
    main_count = 0
    backlash_count = 0

    for card in cards:
        key = str(card["card_key"])
        assert key not in seen_keys, f"Duplicate card_key: {key}"
        seen_keys.add(key)

        assert card["act"] in (1, 2, 3), f"Invalid act on {key}: {card['act']}"
        assert card["agent_role"] in VALID_ROLES, f"Invalid role on {key}: {card['agent_role']}"

        is_backlash = bool(card["is_backlash"])
        if is_backlash:
            backlash_count += 1
            assert card["trigger_flag"], f"Backlash card {key} missing trigger_flag"
        else:
            main_count += 1

        text_fields = [
            str(card["title"]),
            str(card["prompt_text"]),
            str(card["role_label"]),
        ]
        for side in ("left_choice", "right_choice"):
            choice = card[side]
            assert set(choice["delta"].keys()) == set(METER_KEYS), f"Invalid meter keys on {key}.{side}"
            assert set(choice["telemetry"].keys()) == set(TELEMETRY_KEYS), f"Invalid telemetry keys on {key}.{side}"
            for k, v in choice["delta"].items():
                assert isinstance(v, int), f"Non-int delta {k} on {key}.{side}"
            for k, v in choice["telemetry"].items():
                assert isinstance(v, int), f"Non-int telemetry {k} on {key}.{side}"
            text_fields.extend([str(choice["label"]), str(choice["reaction"])])

        joined = "\n".join(text_fields)
        for term in BANNED_JARGON:
            assert term not in joined, f"Banned engineer jargon '{term}' found in player text of {key}"

    assert main_count == 12, f"Expected 12 main cards, got {main_count}"
    assert backlash_count == 3, f"Expected 3 backlash cards, got {backlash_count}"
    return main_count, backlash_count


def probe_cloud_tables() -> None:
    """Verify cloud tables exist (HTTP 200, zero PGRST205 drift) before seeding."""
    load_dotenv(ROOT_DIR / ".env")
    from src.server.services.client_manager import get_supabase_client

    sb = get_supabase_client()
    checks = [
        ("game_reigns_cards", "id"),
        ("game_reigns_daily_runs", "id"),
        ("user_game_saves", "user_id"),  # PK is user_id, never select id
    ]
    for table, col in checks:
        try:
            res = sb.table(table).select(col, count="exact").limit(1).execute()
            print(f"CLOUD_PROBE_OK table={table} count={res.count}")
        except Exception as exc:
            err_msg = str(exc)
            if "PGRST205" in err_msg or "does not exist" in err_msg or "Could not find the table" in err_msg:
                raise RuntimeError(
                    f"Cloud table '{table}' not yet created ({err_msg}). "
                    "Please execute migration/20261207_phase_5_36_reigns_tabletop.sql in Supabase SQL Editor first."
                ) from exc
            raise


def upsert_cards() -> int:
    """Upsert all validated cards into public.game_reigns_cards."""
    load_dotenv(ROOT_DIR / ".env")
    from src.server.services.client_manager import get_supabase_client

    sb = get_supabase_client()
    rows = [{**c, "is_active": True} for c in REIGNS_CARDS]
    sb.table("game_reigns_cards").upsert(rows, on_conflict="card_key").execute()
    verify = sb.table("game_reigns_cards").select("id", count="exact").eq("is_active", True).execute()
    total = int(verify.count or 0)
    assert total >= len(REIGNS_CARDS), f"Expected >= {len(REIGNS_CARDS)} active cards, got {total}"
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed Phase 5.36 B2B tabletop cards.")
    parser.add_argument("--dry-run", action="store_true", help="Validate cards locally without DB connection.")
    parser.add_argument("--probe-only", action="store_true", help="Only probe cloud tables for PGRST205 schema readiness.")
    args = parser.parse_args()

    main_count, backlash_count = validate_cards()
    print(f"VALIDATION_OK main={main_count} backlash={backlash_count} total={main_count + backlash_count}")

    if args.dry_run:
        return 0

    try:
        probe_cloud_tables()
    except RuntimeError as exc:
        print(f"CLOUD_PROBE_BLOCKED: {exc}", file=sys.stderr)
        return 2

    if args.probe_only:
        return 0

    total = upsert_cards()
    print(f"SEED_OK active_cards={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
