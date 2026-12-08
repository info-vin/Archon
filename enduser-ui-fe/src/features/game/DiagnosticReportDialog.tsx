import React from 'react';
import type { DiagnosticReportResponse, DynamicDiagnostic } from './reignsApi';
import { RISK_TIER_CLASSES } from './reignsAssets';

interface DiagnosticReportDialogProps {
  dialogRef: React.RefObject<HTMLDialogElement | null>;
  diagnostic: DynamicDiagnostic | null;
  companyInput: string;
  emailInput: string;
  pdfLoading: boolean;
  pdfError: string | null;
  pdfReport: DiagnosticReportResponse | null;
  onCompanyChange: (val: string) => void;
  onEmailChange: (val: string) => void;
  onSubmit: (e: React.FormEvent) => void;
  onDownload: () => void;
}

export const DiagnosticReportDialog: React.FC<DiagnosticReportDialogProps> = ({
  dialogRef,
  diagnostic,
  companyInput,
  emailInput,
  pdfLoading,
  pdfError,
  pdfReport,
  onCompanyChange,
  onEmailChange,
  onSubmit,
  onDownload,
}) => {
  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="diagnostic-dialog-title"
      className="m-auto w-full max-w-2xl rounded-2xl bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 p-6 shadow-2xl backdrop:bg-slate-950/75 overscroll-contain"
    >
      <div className="flex items-start justify-between border-b border-slate-200 dark:border-slate-700 pb-3 mb-4">
        <div>
          <p className="text-[11px] font-bold tracking-widest uppercase text-slate-500">
            ARCHON EXECUTIVE AI READINESS DIAGNOSTIC
          </p>
          <h2 id="diagnostic-dialog-title" className="text-lg font-extrabold mt-0.5">
            企業 AI 導入風險體檢簡報（{diagnostic?.archetype || '動態計算中'}）
          </h2>
        </div>
        <form method="dialog">
          <button
            type="submit"
            className="rounded-lg border border-slate-300 dark:border-slate-700 px-3 py-1 text-xs font-bold hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            關閉
          </button>
        </form>
      </div>

      {diagnostic && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-4">
          <div className="space-y-2.5">
            <p className="text-xs font-bold uppercase tracking-wide text-slate-500">
              四維決策行為遙測（依實際滑牌動態歸一化）
            </p>
            {diagnostic.axes.map((axis) => (
              <div key={axis.key} className="space-y-1">
                <div className="flex items-center justify-between text-xs font-bold">
                  <span>{axis.label}</span>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] ${RISK_TIER_CLASSES[axis.tier]}`}>
                    {axis.score} / 100
                  </span>
                </div>
                <div className="h-2 rounded-full bg-slate-200 dark:bg-slate-800 overflow-hidden">
                  <div className="h-full rounded-full bg-slate-900 dark:bg-emerald-400" style={{ width: `${axis.score}%` }} />
                </div>
              </div>
            ))}
          </div>

          <div className="space-y-2.5">
            <p className="text-xs font-bold uppercase tracking-wide text-slate-500">
              本局曝光盲點與 20 分鐘會議切入點
            </p>
            {diagnostic.blind_spots.length > 0 ? (
              diagnostic.blind_spots.map((spot, i) => (
                <p
                  key={spot}
                  className="rounded-lg border-l-4 border-red-600 bg-slate-50 dark:bg-slate-800/80 p-2.5 text-xs leading-relaxed"
                >
                  {i + 1}. {spot}
                </p>
              ))
            ) : (
              <p className="rounded-lg bg-slate-50 dark:bg-slate-800 p-2.5 text-xs">
                本次決策偏向保守合規，建議聚焦標準化試點推進節奏。
              </p>
            )}
            {diagnostic.agenda_topics.length > 0 && (
              <div className="rounded-lg bg-slate-100 dark:bg-slate-800 p-2.5 text-xs">
                <span className="font-bold block mb-1">建議 20 分鐘架構會議議程：</span>
                <span>{diagnostic.agenda_topics.join(' → ')}</span>
              </div>
            )}
          </div>
        </div>
      )}

      <form onSubmit={onSubmit} className="flex flex-col sm:flex-row gap-2.5 border-t border-slate-200 dark:border-slate-700 pt-4">
        <input
          type="text"
          value={companyInput}
          onChange={(e) => onCompanyChange(e.target.value)}
          placeholder="公司名稱（選填）"
          className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-3 py-2 text-xs"
        />
        <input
          type="email"
          required
          value={emailInput}
          onChange={(e) => onEmailChange(e.target.value)}
          placeholder="輸入企業信箱領取完整體檢 PDF"
          className="flex-1 min-w-0 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-3 py-2 text-xs"
        />
        <button
          type="submit"
          disabled={pdfLoading}
          className="rounded-lg bg-slate-900 dark:bg-amber-400 text-white dark:text-slate-950 px-4 py-2 text-xs font-extrabold disabled:opacity-50"
        >
          {pdfLoading ? '產出中⋯⋯' : '產出專屬 PDF'}
        </button>
      </form>

      {pdfError && <p className="mt-2 text-xs font-semibold text-red-600">{pdfError}</p>}
      {pdfReport && (
        <div className="mt-3 flex items-center justify-between rounded-lg border border-emerald-300 bg-emerald-50 dark:bg-emerald-950/60 px-3 py-2 text-xs">
          <span className="font-semibold text-emerald-800 dark:text-emerald-200">
            ✅ 體檢簡報已就緒！
          </span>
          <button
            type="button"
            onClick={onDownload}
            className="rounded bg-emerald-700 px-3 py-1 font-bold text-white hover:bg-emerald-600"
          >
            下載 PDF（{pdfReport.filename}）
          </button>
        </div>
      )}
    </dialog>
  );
};
