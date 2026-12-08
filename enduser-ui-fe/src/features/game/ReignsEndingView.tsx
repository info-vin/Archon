import React from 'react';
import type { ReignsEndingInfo, ReignsRelicInfo } from './reignsApi';
import { REIGNS_ASSETS } from './reignsAssets';

interface ReignsEndingViewProps {
  endingInfo: ReignsEndingInfo;
  relics: ReignsRelicInfo[];
  unlockedRelics: string[];
  wordleSummary: string;
  copiedShare: boolean;
  onCopyShare: () => void;
  onOpenReport: () => void;
  onReplay: (relicKey: string | null) => void;
}

export const ReignsEndingView: React.FC<ReignsEndingViewProps> = ({
  endingInfo,
  relics,
  unlockedRelics,
  wordleSummary,
  copiedShare,
  onCopyShare,
  onOpenReport,
  onReplay,
}) => {
  const unlockedMeta = endingInfo.unlock_relic
    ? relics.find((r) => r.key === endingInfo.unlock_relic)
    : undefined;

  return (
    <div className="mx-auto w-full max-w-2xl rounded-2xl border border-red-400/60 bg-slate-950/90 p-6 shadow-2xl backdrop-blur-md flex flex-col gap-4">
      <div>
        <span className="inline-block rounded-full border border-red-400/50 bg-red-950/70 px-3 py-0.5 text-xs font-bold text-red-200 mb-2">
          {endingInfo.tag}
        </span>
        <h2 className="text-xl font-extrabold text-white">{endingInfo.title}</h2>
        <p className="mt-1 text-sm text-slate-300">「{endingInfo.quote}」</p>
      </div>

      {endingInfo.unlock_relic && (
        <div className="flex items-center gap-3 rounded-xl border border-emerald-400/40 bg-emerald-950/50 p-3">
          <img
            src={REIGNS_ASSETS.images.relics[endingInfo.unlock_relic]}
            alt={endingInfo.unlock_relic}
            className="h-12 w-12 rounded-lg object-cover border border-emerald-400/50"
          />
          <div className="min-w-0">
            <p className="text-xs font-bold text-emerald-200">
              🔓 解鎖單槽神器：{unlockedMeta?.name}
            </p>
            <p className="text-xs text-slate-300">{unlockedMeta?.effect}</p>
          </div>
        </div>
      )}

      <pre className="whitespace-pre-wrap rounded-xl border border-slate-700 bg-slate-900/90 p-3 font-mono text-xs text-slate-200">
        {wordleSummary}
      </pre>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <button
          type="button"
          onClick={onCopyShare}
          className="rounded-xl border border-slate-600 bg-slate-800 px-4 py-2.5 text-xs font-bold text-slate-100 hover:bg-slate-700"
        >
          {copiedShare ? '✅ 已複製無雷戰績' : '📋 一鍵複製無雷戰績'}
        </button>
        <button
          type="button"
          onClick={onOpenReport}
          className="rounded-xl bg-amber-400 px-4 py-2.5 text-xs font-extrabold text-slate-950 hover:bg-amber-300"
        >
          📄 領取專屬《AI 導入風險體檢 PDF》
        </button>
      </div>

      {unlockedRelics.length > 0 && (
        <div className="border-t border-slate-800 pt-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-slate-300">裝備 1 張神器重開：</span>
            {unlockedRelics.map((rk) => {
              const meta = relics.find((r) => r.key === rk);
              return (
                <button
                  key={rk}
                  type="button"
                  onClick={() => onReplay(rk)}
                  className="rounded-lg border border-emerald-500/45 bg-emerald-950/60 px-2.5 py-1 text-xs font-semibold text-emerald-100 hover:bg-emerald-900"
                >
                  {meta?.name || rk}
                </button>
              );
            })}
          </div>
          <button
            type="button"
            onClick={() => onReplay(null)}
            className="text-xs font-semibold text-slate-300 underline hover:text-white"
          >
            裸裝重玩本局
          </button>
        </div>
      )}
    </div>
  );
};
