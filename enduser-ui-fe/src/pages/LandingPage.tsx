import React from 'react';
import { Link } from 'react-router-dom';
import { ROUTES } from '@/lib/routes';

const NOT_TO_DO_ITEMS = [
  {
    index: '01',
    title: '不再人工重打跨系統單據',
    description: '把報關、訂單與對帳中的重複人工轉檔交由外圍規則檢查，異常單據自動標記攔截。',
  },
  {
    index: '02',
    title: '不再為了導入 AI 汰換舊 ERP',
    description: '保留既有核心系統與權限架構，在外圍建立可稽核的中介層，降低組織導入風險。',
  },
  {
    index: '03',
    title: '不再盲目投資未標準化流程',
    description: '先釐清適用邊界與投資門檻；低頻例外維持人工處理，兩週聚焦單一高頻場景驗證。',
  },
];

const LandingPage: React.FC = () => {
  return (
    <div className="flex flex-col bg-background text-foreground">
      {/* Hero: Sansan-style asymmetrical negative space + Bakuraku 3-second clarity */}
      <section className="border-b border-border py-24 md:py-36">
        <div className="container mx-auto max-w-5xl px-6">
          <p className="text-xs font-semibold tracking-[0.25em] uppercase text-muted-foreground mb-8">
            Archon Advisory · 企業流程外圍自動化
          </p>
          <h1 className="text-4xl md:text-6xl font-bold tracking-tight leading-[1.2] max-w-3xl mb-8">
            不換掉舊系統，
            <br />
            先把最耗人力的那一條接起來。
          </h1>
          <p className="text-lg md:text-xl text-muted-foreground max-w-2xl leading-relaxed mb-12">
            專注協助台灣中大型企業在不中斷現行 ERP、CRM 與倉儲作業的前提下，以可稽核、權限隔離的外圍架構收斂跨系統人工重工。
          </p>
          <div className="flex flex-wrap items-center gap-4">
            <Link
              to={ROUTES.SOLUTIONS}
              className="px-7 py-3.5 rounded-md bg-primary text-primary-foreground text-sm font-semibold hover:opacity-90 transition-opacity"
            >
              查看產業解決方案
            </Link>
            <Link
              to={ROUTES.BLOG}
              className="px-7 py-3.5 rounded-md border border-border text-sm font-semibold text-foreground hover:bg-secondary transition-colors"
            >
              閱讀實戰案例專欄
            </Link>
          </div>
        </div>
      </section>

      {/* Not-To-Do List: Calm 1px editorial grid */}
      <section className="py-20 md:py-28 bg-secondary/20">
        <div className="container mx-auto max-w-5xl px-6">
          <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 mb-14 pb-6 border-b border-border">
            <div>
              <p className="text-xs font-semibold tracking-[0.2em] uppercase text-muted-foreground mb-2">
                Not-To-Do Approach
              </p>
              <h2 className="text-2xl md:text-3xl font-bold tracking-tight">
                導入前，先決定哪些事不用再做
              </h2>
            </div>
            <Link
              to={ROUTES.GAME_CARD_BATTLER}
              className="text-sm font-medium text-primary hover:underline"
            >
              測試企業 AI 導入成熟度 →
            </Link>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            {NOT_TO_DO_ITEMS.map((item) => (
              <div
                key={item.index}
                className="p-8 bg-background border border-border rounded-lg flex flex-col justify-between"
              >
                <div>
                  <span className="text-xs font-mono tracking-widest text-muted-foreground block mb-4">
                    {item.index}
                  </span>
                  <h3 className="text-lg font-semibold mb-3 leading-snug">{item.title}</h3>
                  <p className="text-sm text-muted-foreground leading-relaxed">{item.description}</p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
};

export default LandingPage;
