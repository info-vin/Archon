import React from 'react';
import type { ReignsCard, ReignsChoiceOption, ReignsGameConfig } from './reignsApi';
import {
  FOG_DOT_CLASSES,
  METER_BOX_CLASSES,
  METER_FILL_CLASSES,
  METER_META,
  REIGNS_ASSETS,
  type MeterKey,
} from './reignsAssets';

interface ReignsCardStageProps {
  cfg: ReignsGameConfig;
  meters: Record<MeterKey, number>;
  currentCard: ReignsCard | null;
  previewChoice: ReignsChoiceOption | null;
  equippedRelic: string | null;
  onHoverSide: (side: 'left' | 'right' | null) => void;
  onChoose: (side: 'left' | 'right') => void;
}

export const ReignsCardStage: React.FC<ReignsCardStageProps> = ({
  cfg,
  meters,
  currentCard,
  previewChoice,
  equippedRelic,
  onHoverSide,
  onChoose,
}) => {
  return (
    <>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {METER_META.map(({ key, label }) => {
          const val = meters[key];
          const danger = val <= cfg.reigns_warning_low || val >= cfg.reigns_warning_high;
          const deltaVal = previewChoice ? Number(previewChoice.delta[key] ?? 0) : 0;
          const dotState =
            deltaVal === 0
              ? 'none'
              : Math.abs(deltaVal) >= cfg.reigns_fog_big_delta_threshold
                ? 'big'
                : 'small';

          return (
            <div
              key={key}
              className={`rounded-xl border px-3.5 py-2.5 backdrop-blur-md transition-colors motion-reduce:transition-none ${
                danger ? METER_BOX_CLASSES.danger : METER_BOX_CLASSES.normal
              }`}
            >
              <div className="flex items-center justify-between text-xs font-bold mb-1.5">
                <span>{label}</span>
                <span
                  data-testid={`fog-dot-${key}`}
                  aria-hidden="true"
                  className={`inline-block h-2.5 w-2.5 rounded-full transition-transform motion-reduce:transition-none ${FOG_DOT_CLASSES[dotState]}`}
                />
              </div>
              <div className="h-2 w-full rounded-full bg-white/15 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all duration-300 motion-reduce:transition-none ${
                    danger ? METER_FILL_CLASSES.danger : METER_FILL_CLASSES.normal
                  }`}
                  style={{ width: `${val}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>

      {currentCard && (
        <div className="flex flex-col items-center gap-4 pt-2">
          {currentCard.is_backlash && (
            <div className="rounded-full border border-red-400/75 bg-red-900/85 px-4 py-1 text-xs font-bold text-red-100">
              ⚠️ 因果反噬引爆：{currentCard.title}
            </div>
          )}

          <div className="relative w-[304px] h-[442px] rounded-2xl overflow-hidden shadow-2xl transition-transform duration-200 motion-reduce:transition-none">
            <img
              src={REIGNS_ASSETS.images.cardFrame}
              alt="沙盤卡牌框"
              className="absolute inset-0 w-full h-full object-fill pointer-events-none z-10"
            />
            <div className="absolute top-[7.4%] left-[15%] right-[15%] h-[5.4%] z-20 flex items-center justify-center gap-1 text-[11px] font-bold text-emerald-50 truncate">
              <span>{currentCard.agent_role.toUpperCase()}</span>
              <span className="text-[10px] font-medium text-emerald-200">· {currentCard.role_label}</span>
            </div>
            <div
              className="absolute top-[21.1%] left-[22.9%] w-[54.2%] h-[38.6%] z-10 overflow-hidden bg-slate-950"
              style={{ clipPath: 'polygon(50% 0%, 100% 25%, 100% 75%, 50% 100%, 0% 75%, 0% 25%)' }}
            >
              <img
                src={REIGNS_ASSETS.images.avatars[currentCard.agent_role]}
                alt={currentCard.role_label}
                className="w-full h-full object-cover object-top"
              />
            </div>
            <div className="absolute top-[68.5%] left-[11.5%] right-[11.5%] bottom-[8.2%] z-20 flex flex-col items-center justify-center text-center px-2">
              <p className="text-[11.8px] leading-relaxed text-slate-100">{currentCard.prompt_text}</p>
              {equippedRelic === 'action_xray' && previewChoice?.plant_flag && (
                <span className="mt-1 rounded bg-amber-950/85 px-2 py-0.5 text-[10px] font-bold text-amber-300">
                  🔍 資安 X 光：此選項會埋下延遲伏筆
                </span>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 w-full max-w-lg">
            <button
              type="button"
              onMouseEnter={() => onHoverSide('left')}
              onMouseLeave={() => onHoverSide(null)}
              onFocus={() => onHoverSide('left')}
              onBlur={() => onHoverSide(null)}
              onClick={() => onChoose('left')}
              className="rounded-xl border border-amber-400/40 bg-slate-950/80 px-4 py-3 text-xs font-bold text-amber-100 hover:bg-amber-950/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400"
            >
              ← {currentCard.left_choice.label}
            </button>
            <button
              type="button"
              onMouseEnter={() => onHoverSide('right')}
              onMouseLeave={() => onHoverSide(null)}
              onFocus={() => onHoverSide('right')}
              onBlur={() => onHoverSide(null)}
              onClick={() => onChoose('right')}
              className="rounded-xl border border-emerald-400/40 bg-slate-950/80 px-4 py-3 text-xs font-bold text-emerald-100 hover:bg-emerald-950/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              {currentCard.right_choice.label} →
            </button>
          </div>
        </div>
      )}
    </>
  );
};
