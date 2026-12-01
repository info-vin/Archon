import React, { useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  Cell,
  ResponsiveContainer,
  Tooltip as ReTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { SystemOverview, AlertItem } from '../../../types';

type BadgeTone = 'favorable' | 'unfavorable' | 'neutral';

interface ChartPoint {
  label: string;
  value: number;
  isLatest: boolean;
}

const TONE_BADGE_CLASSES: Record<BadgeTone, string> = {
  favorable: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  unfavorable: 'bg-rose-50 text-rose-700 border-rose-200',
  neutral: 'bg-slate-100 text-slate-600 border-slate-200',
};

interface ExecutiveMonthlyBriefingProps {
  overview: SystemOverview | null;
  aiStats: any;
  knowledgeRoi: any;
  slaReliability: any;
  alerts: AlertItem[];
  approvals: { blogs: any[]; leads: any[] };
}

export const ExecutiveMonthlyBriefing: React.FC<ExecutiveMonthlyBriefingProps> = ({
  overview,
  aiStats,
  knowledgeRoi,
  slaReliability,
  alerts,
  approvals,
}) => {
  const [showTable, setShowTable] = useState(false);

  const summary = useMemo(() => {
    const monthlyUsd = Number(aiStats?.total_monthly_usd ?? 0);
    const burnTrend = Array.isArray(aiStats?.burn_trend) ? aiStats.burn_trend : [];
    const roiTrend = Array.isArray(knowledgeRoi?.trend) ? knowledgeRoi.trend : [];
    const slaTrend = Array.isArray(slaReliability?.trend) ? slaReliability.trend : [];
    const pendingTotal = (approvals?.blogs?.length || 0) + (approvals?.leads?.length || 0);
    const activeAlerts = alerts?.length || 0;
    const integrity = Number(overview?.integrity_score ?? 0);

    const chartSource = roiTrend.length > 0 ? roiTrend : burnTrend;
    const chartData: ChartPoint[] = chartSource.slice(-8).map((pt: any, idx: number, arr: any[]) => ({
      label: String(pt.date || pt.period || `P${idx + 1}`).slice(-5),
      value: Number(pt.conversion ?? pt.cost ?? 0),
      isLatest: idx === arr.length - 1,
    }));

    const latestSla = slaTrend.length > 0 ? Number(slaTrend[slaTrend.length - 1]?.rate ?? slaTrend[slaTrend.length - 1]?.sla ?? 100) : null;
    const latestConv = roiTrend.length > 0 ? Number(roiTrend[roiTrend.length - 1]?.conversion ?? 0) : null;

    const decisions: string[] = [];
    if (pendingTotal > 0) {
      decisions.push(`優先拍板 ${pendingTotal} 筆待審內容與高意向名單，打通商機跟進閉環。`);
    } else {
      decisions.push('維持每週商機跟進回填節奏，確保高意向名單即時轉換。');
    }
    if (activeAlerts > 0) {
      decisions.push(`檢視並處理 ${activeAlerts} 則系統營運預警，防止漏斗中斷。`);
    } else {
      decisions.push(`持續以單位商機效益評估 AI 投入（近 30 日總花費 $${monthlyUsd.toFixed(2)} USD）。`);
    }

    const actionTitle =
      chartSource.length > 0 && roiTrend.length > 0
        ? `最新商機轉換率達 ${latestConv ?? 0}%，近期趨勢一目了然`
        : `近 30 日 AI 總投入 $${monthlyUsd.toFixed(2)} USD，算力維持低耗高產出`;

    const kpis: Array<{ label: string; value: string; delta: string; tone: BadgeTone }> = [
      {
        label: '待拍板／跟進項目',
        value: `${pendingTotal} 筆`,
        delta: pendingTotal > 0 ? '待主管確認加速轉換' : '目前無審核積壓',
        tone: pendingTotal > 0 ? 'unfavorable' : 'favorable',
      },
      {
        label: '30 日 AI 算力投入',
        value: `$${monthlyUsd.toFixed(2)}`,
        delta: `${Number(aiStats?.total_monthly_tokens ?? 0).toLocaleString()} tokens`,
        tone: 'neutral',
      },
      {
        label: latestSla !== null ? '營運 SLA 達成率' : '系統健康指數',
        value: `${latestSla !== null ? latestSla.toFixed(1) : integrity}%`,
        delta: activeAlerts > 0 ? `${activeAlerts} 則活躍警示` : '運行穩定無阻斷',
        tone: activeAlerts > 0 ? 'unfavorable' : 'favorable',
      },
    ];

    return { decisions, kpis, chartData, actionTitle, monthlyUsd, pendingTotal, activeAlerts, integrity };
  }, [overview, aiStats, knowledgeRoi, slaReliability, alerts, approvals]);

  return (
    <section
      aria-label="總經理決策簡報"
      className="bg-white border border-slate-200 rounded-3xl p-6 shadow-sm space-y-6"
    >
      {/* Level 1: Decision First (BLUF) */}
      <div className="bg-slate-900 text-white rounded-2xl p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold tracking-tight truncate">
            🎯 總經理待拍板決策（Decision First）
          </h2>
          <span className="text-xs font-semibold text-sky-300">金字塔精簡視圖</span>
        </div>
        <ol className="space-y-1.5 text-sm text-slate-100 list-decimal list-inside">
          {summary.decisions.map((item, i) => (
            <li key={i} className="leading-relaxed">
              {item}
            </li>
          ))}
        </ol>
      </div>

      {/* Level 2: 3 Large Tabular KPI Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {summary.kpis.map((kpi) => (
          <div
            key={kpi.label}
            className="min-w-0 bg-slate-50/70 border border-slate-200/80 rounded-2xl p-4 flex flex-col justify-between gap-2"
          >
            <span className="text-xs font-semibold text-slate-500 truncate">{kpi.label}</span>
            <div className="text-3xl font-bold tracking-tight text-slate-900 tabular-nums">
              {kpi.value}
            </div>
            <span
              className={`inline-flex w-fit items-center px-2.5 py-0.5 rounded-full text-xs font-medium border ${TONE_BADGE_CLASSES[kpi.tone]}`}
            >
              {kpi.delta}
            </span>
          </div>
        ))}
      </div>

      {/* Level 2b: Focal Chart with Action Title */}
      <div className="border border-slate-200/80 rounded-2xl p-4 space-y-3">
        <h3 className="text-sm font-bold text-slate-900 truncate">{summary.actionTitle}</h3>
        <div className="h-[190px] w-full min-w-0">
          {summary.chartData.length > 0 ? (
            <ResponsiveContainer width="100%" height={190}>
              <BarChart data={summary.chartData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                <XAxis dataKey="label" axisLine={false} tickLine={false} tick={{ fontSize: 11, fill: '#64748B' }} />
                <YAxis axisLine={false} tickLine={false} tick={{ fontSize: 11, fill: '#64748B' }} width={36} />
                <ReTooltip />
                <Bar dataKey="value" radius={[6, 6, 0, 0]} isAnimationActive={false}>
                  {summary.chartData.map((entry: ChartPoint, idx: number) => (
                    <Cell key={`cell-${idx}`} fill={entry.isLatest ? '#2563EB' : '#CBD5E1'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <div className="h-full flex items-center justify-center text-xs text-slate-400">
              尚無歷史序列資料，待下期彙整後自動繪製焦點趨勢圖。
            </div>
          )}
        </div>
      </div>

      {/* Level 3: Collapsible Supporting Data Table */}
      <div className="border-t border-slate-100 pt-3">
        <button
          type="button"
          aria-expanded={showTable}
          onClick={() => setShowTable((prev) => !prev)}
          className="text-xs font-semibold text-indigo-600 hover:text-indigo-700"
        >
          {showTable ? '▲ 收合佐證數據明細' : '▼ 展開佐證數據明細（供查核）'}
        </button>
        {showTable && (
          <div className="mt-3 w-full overflow-x-auto scrollbar-hide">
            <table className="w-full text-left text-xs border border-slate-200 rounded-xl overflow-hidden">
              <thead className="bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-3 py-2 font-semibold">營運項目</th>
                  <th className="px-3 py-2 font-semibold text-right">實測數值</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                <tr>
                  <td className="px-3 py-2 text-slate-700">系統健康評分</td>
                  <td className="px-3 py-2 text-right font-semibold">{summary.integrity}%</td>
                </tr>
                <tr>
                  <td className="px-3 py-2 text-slate-700">30 日 AI 總投入</td>
                  <td className="px-3 py-2 text-right font-semibold">${summary.monthlyUsd.toFixed(2)} USD</td>
                </tr>
                <tr>
                  <td className="px-3 py-2 text-slate-700">待審與待跟進項目</td>
                  <td className="px-3 py-2 text-right font-semibold">{summary.pendingTotal} 筆</td>
                </tr>
                <tr>
                  <td className="px-3 py-2 text-slate-700">活躍警示數量</td>
                  <td className="px-3 py-2 text-right font-semibold">{summary.activeAlerts} 則</td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
};
