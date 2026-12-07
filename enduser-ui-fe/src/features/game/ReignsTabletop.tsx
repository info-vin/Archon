import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  fetchDailyDeck,
  requestDiagnosticPdfReport,
  submitDailyRunResult,
  type ChoiceRecordPayload,
  type DailyDeckResponse,
  type DiagnosticReportResponse,
  type DynamicDiagnostic,
  type ReignsCard,
} from './reignsApi';
import {
  FOG_DOT_CLASSES,
  METER_BOX_CLASSES,
  METER_FILL_CLASSES,
  METER_META,
  REIGNS_ASSETS,
  RISK_TIER_CLASSES,
  type MeterKey,
} from './reignsAssets';
import { useReignsAudio } from './useReignsAudio';

const RELICS_STORAGE_KEY = 'archon_reigns_unlocked_relics';
const PLAYER_KEY_STORAGE = 'archon_reigns_player_key';

function getOrCreatePlayerKey(): string {
  try {
    const existing = localStorage.getItem(PLAYER_KEY_STORAGE);
    if (existing) return existing;
    const created = `guest-${Math.random().toString(36).slice(2, 10)}`;
    localStorage.setItem(PLAYER_KEY_STORAGE, created);
    return created;
  } catch {
    return 'guest-anon';
  }
}

function loadUnlockedRelics(): string[] {
  try {
    const raw = localStorage.getItem(RELICS_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as string[]) : [];
  } catch {
    return [];
  }
}

function saveUnlockedRelic(relicKey: string): string[] {
  const current = loadUnlockedRelics();
  if (!relicKey || current.includes(relicKey)) return current;
  const next = [...current, relicKey];
  try {
    localStorage.setItem(RELICS_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore storage errors
  }
  return next;
}

function meterEmojiBar(val: number, minVal: number, maxVal: number): string {
  if (val <= minVal) return '🟥🟥🟥🟥';
  if (val >= maxVal) return '🟨🟨🟨🟨';
  const filled = Math.max(1, Math.min(4, Math.round(val / 25)));
  return '🟩'.repeat(filled) + '⬛'.repeat(4 - filled);
}

export const ReignsTabletop: React.FC = () => {
  const [deckData, setDeckData] = useState<DailyDeckResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [meters, setMeters] = useState<Record<MeterKey, number>>({ cash: 50, trust: 50, compute: 50, buzz: 50 });
  const [deckQueue, setDeckQueue] = useState<ReignsCard[]>([]);
  const [cardIndex, setCardIndex] = useState(0);
  const [turnsSurvived, setTurnsSurvived] = useState(0);
  const [flags, setFlags] = useState<string[]>([]);
  const [triggeredBacklash, setTriggeredBacklash] = useState<string[]>([]);
  const [choicesLog, setChoicesLog] = useState<ChoiceRecordPayload[]>([]);
  const [hoverSide, setHoverSide] = useState<'left' | 'right' | null>(null);
  const [reactionBanner, setReactionBanner] = useState<string | null>(null);
  const [endingKey, setEndingKey] = useState<string | null>(null);
  const [diagnostic, setDiagnostic] = useState<DynamicDiagnostic | null>(null);
  const [unlockedRelics, setUnlockedRelics] = useState<string[]>(loadUnlockedRelics);
  const [equippedRelic, setEquippedRelic] = useState<string | null>(null);
  const [relicUsedThisRun, setRelicUsedThisRun] = useState(false);
  const [copiedShare, setCopiedShare] = useState(false);

  const [emailInput, setEmailInput] = useState('');
  const [companyInput, setCompanyInput] = useState('');
  const [pdfLoading, setPdfLoading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [pdfReport, setPdfReport] = useState<DiagnosticReportResponse | null>(null);
  const dialogRef = useRef<HTMLDialogElement | null>(null);

  const cfg = deckData?.config;
  const isDanger = useMemo(() => {
    if (!cfg || endingKey) return false;
    return Object.values(meters).some(
      (v) => v <= cfg.reigns_warning_low || v >= cfg.reigns_warning_high,
    );
  }, [cfg, endingKey, meters]);

  const { isMuted, toggleMute, unlockAndPlay, playSfx } = useReignsAudio(
    cfg?.reigns_default_bgm_track || 'bgm_cyberpunk',
    cfg?.reigns_bgm_default_volume ?? 0.35,
    cfg?.reigns_sfx_default_volume ?? 0.65,
    isDanger,
  );

  const initRun = useCallback((data: DailyDeckResponse, relic: string | null) => {
    const initVal = data.config.reigns_initial_meter_value;
    setMeters({ cash: initVal, trust: initVal, compute: initVal, buzz: initVal });
    setDeckQueue([...data.cards]);
    setCardIndex(0);
    setTurnsSurvived(0);
    setFlags([]);
    setTriggeredBacklash([]);
    setChoicesLog([]);
    setHoverSide(null);
    setReactionBanner(null);
    setEndingKey(null);
    setDiagnostic(null);
    setEquippedRelic(relic);
    setRelicUsedThisRun(false);
    setCopiedShare(false);
    setPdfReport(null);
    setPdfError(null);
  }, []);

  useEffect(() => {
    let active = true;
    fetchDailyDeck()
      .then((data) => {
        if (!active) return;
        setDeckData(data);
        initRun(data, null);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setLoadError(err instanceof Error ? err.message : '無法載入沙盤題庫');
      });
    return () => {
      active = false;
    };
  }, [initRun]);

  const currentCard = deckQueue[cardIndex] ?? null;
  const previewChoice = hoverSide && currentCard ? currentCard[`${hoverSide}_choice`] : null;

  const finalizeRun = useCallback(
    async (finalEndingKey: string, finalTurns: number, finalChoices: ChoiceRecordPayload[]) => {
      setEndingKey(finalEndingKey);
      playSfx(finalEndingKey === 'victory' ? 'sfx_coin' : 'sfx_sigh');

      if (deckData) {
        const endingMeta = deckData.endings[finalEndingKey];
        if (endingMeta?.unlock_relic) {
          setUnlockedRelics(saveUnlockedRelic(endingMeta.unlock_relic));
        }
        try {
          const res = await submitDailyRunResult({
            seed_date: deckData.seed_date,
            player_key: getOrCreatePlayerKey(),
            turns_survived: Math.max(1, finalTurns),
            ending_key: finalEndingKey,
            choices: finalChoices,
          });
          setDiagnostic(res.diagnostic);
        } catch {
          // Keep ending UI playable even if telemetry endpoint fails transiently
        }
      }
    },
    [deckData, playSfx],
  );

  const handleChoose = useCallback(
    (side: 'left' | 'right') => {
      if (!deckData || !cfg || !currentCard || endingKey) return;
      unlockAndPlay();
      playSfx('sfx_card_flip');

      const picked = currentCard[`${side}_choice`];
      const nextMeters: Record<MeterKey, number> = { ...meters };

      for (const { key } of METER_META) {
        let deltaVal = Number(picked.delta[key] ?? 0);
        if (equippedRelic === 'action_keyword' && key === 'cash' && deltaVal < 0 && picked.telemetry.security_discipline > 0) {
          deltaVal = Math.round(deltaVal / 2);
        }
        nextMeters[key] = Math.max(
          cfg.reigns_meter_min,
          Math.min(cfg.reigns_meter_max, nextMeters[key] + deltaVal),
        );
      }

      if (equippedRelic === 'action_reranker' && !relicUsedThisRun && nextMeters.trust <= cfg.reigns_meter_min) {
        nextMeters.trust = 15;
        setRelicUsedThisRun(true);
        setReactionBanner('🛡️ 單槽神器【品質覆核閘門】發動：擋下一次信任歸零危機！');
      } else {
        setReactionBanner(picked.reaction);
      }

      const nextChoices: ChoiceRecordPayload[] = [...choicesLog, { card_key: currentCard.card_key, side }];
      const nextFlags = picked.plant_flag && !flags.includes(picked.plant_flag) ? [...flags, picked.plant_flag] : flags;
      const nextTurns = turnsSurvived + 1;

      setMeters(nextMeters);
      setChoicesLog(nextChoices);
      setFlags(nextFlags);
      setTurnsSurvived(nextTurns);
      setHoverSide(null);

      // Check dual-boundary fatal conditions (0% or 100%)
      for (const { key } of METER_META) {
        if (nextMeters[key] <= cfg.reigns_meter_min) {
          const resolvedEnding = nextFlags.includes('DAVID_RESENTMENT_HIGH') ? 'david_hidden' : `${key}_low`;
          void finalizeRun(resolvedEnding, nextTurns, nextChoices);
          return;
        }
        if (nextMeters[key] >= cfg.reigns_meter_max) {
          const resolvedEnding = nextFlags.includes('DAVID_RESENTMENT_HIGH') ? 'david_hidden' : `${key}_high`;
          void finalizeRun(resolvedEnding, nextTurns, nextChoices);
          return;
        }
      }

      // Inject delayed backlash card after Act 1 when planted flag matches
      let updatedQueue = deckQueue;
      const nextIdx = cardIndex + 1;
      if (nextTurns >= 3) {
        const pendingBacklash = deckData.backlash_cards.find(
          (b) => b.trigger_flag && nextFlags.includes(b.trigger_flag) && !triggeredBacklash.includes(b.card_key),
        );
        if (pendingBacklash) {
          updatedQueue = [...deckQueue.slice(0, nextIdx), pendingBacklash, ...deckQueue.slice(nextIdx)];
          setDeckQueue(updatedQueue);
          setTriggeredBacklash((prev) => [...prev, pendingBacklash.card_key]);
          playSfx('sfx_alarm');
        }
      }

      if (nextIdx >= updatedQueue.length) {
        void finalizeRun('victory', nextTurns, nextChoices);
        return;
      }
      setCardIndex(nextIdx);
      playSfx('sfx_card_deal');
    },
    [
      cardIndex,
      cfg,
      choicesLog,
      currentCard,
      deckData,
      deckQueue,
      endingKey,
      equippedRelic,
      finalizeRun,
      flags,
      meters,
      playSfx,
      relicUsedThisRun,
      triggeredBacklash,
      turnsSurvived,
      unlockAndPlay,
    ],
  );

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || endingKey) return;
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        handleChoose('left');
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        handleChoose('right');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [endingKey, handleChoose]);

  const openReportDialog = () => {
    dialogRef.current?.showModal();
  };

  const handleRequestPdf = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!endingKey) return;
    setPdfLoading(true);
    setPdfError(null);
    try {
      const resp = await requestDiagnosticPdfReport({
        email: emailInput.trim(),
        company_name: companyInput.trim() || undefined,
        turns_survived: Math.max(1, turnsSurvived),
        ending_key: endingKey,
        choices: choicesLog,
      });
      setPdfReport(resp);
      setDiagnostic(resp.diagnostic);
    } catch (err: unknown) {
      setPdfError(err instanceof Error ? err.message : '體檢報告產出失敗，請檢查信箱格式。');
    } finally {
      setPdfLoading(false);
    }
  };

  const handleDownloadPdf = () => {
    if (!pdfReport?.pdf_base64) return;
    const link = document.createElement('a');
    link.href = `data:application/pdf;base64,${pdfReport.pdf_base64}`;
    link.download = pdfReport.filename;
    link.click();
  };

  if (loadError) {
    return (
      <div className="min-h-[75vh] flex items-center justify-center p-6">
        <div className="max-w-md rounded-2xl border border-red-300 bg-red-50 dark:border-red-800 dark:bg-red-950/60 p-6 text-center">
          <h2 className="text-lg font-bold text-red-800 dark:text-red-200 mb-2">沙盤題庫載入失敗</h2>
          <p className="text-sm text-red-700 dark:text-red-300">{loadError}</p>
        </div>
      </div>
    );
  }

  if (!deckData || !cfg) {
    return (
      <div className="min-h-[75vh] flex items-center justify-center text-muted-foreground text-sm">
        正在載入《Archon: AI 導入決策沙盤》⋯⋯
      </div>
    );
  }

  const endingInfo = endingKey ? deckData.endings[endingKey] ?? deckData.endings.victory : null;
  const wordleSummary = endingInfo
    ? [
        `Archon AI 導入沙盤 #${deckData.seed_number}｜撐過 ${turnsSurvived} 季（${endingInfo.tag}）`,
        `💰 ${meterEmojiBar(meters.cash, cfg.reigns_meter_min, cfg.reigns_meter_max)} 🤝 ${meterEmojiBar(meters.trust, cfg.reigns_meter_min, cfg.reigns_meter_max)} ⚡ ${meterEmojiBar(meters.compute, cfg.reigns_meter_min, cfg.reigns_meter_max)} 📣 ${meterEmojiBar(meters.buzz, cfg.reigns_meter_min, cfg.reigns_meter_max)}`,
        `結局：${endingInfo.title}`,
      ].join('\n')
    : '';

  const overlayStyle = {
    '--overlay-top': String(cfg.reigns_bg_overlay_top_alpha),
    '--overlay-bottom': String(cfg.reigns_bg_overlay_bottom_alpha),
    backgroundImage: `linear-gradient(180deg, rgba(6, 13, 17, var(--overlay-top)) 0%, rgba(7, 15, 20, var(--overlay-bottom)) 100%), url('${REIGNS_ASSETS.images.backdrop}')`,
  } as React.CSSProperties;

  return (
    <section
      aria-label="Archon AI 導入決策沙盤"
      style={overlayStyle}
      className="relative min-h-[calc(100vh-3.5rem)] w-full bg-cover bg-center text-slate-100 flex flex-col items-center px-4 py-5"
    >
      <div className="w-full max-w-5xl flex flex-col gap-3">
        {/* Top bar */}
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-emerald-400/25 pb-3">
          <div className="flex flex-wrap items-center gap-2.5 min-w-0">
            <h1 className="text-xl md:text-2xl font-extrabold tracking-tight text-white truncate">
              Archon: AI 導入決策沙盤
            </h1>
            <span className="rounded-full border border-amber-400/50 bg-amber-950/75 px-3 py-0.5 text-xs font-bold text-amber-200">
              每日題組 #{deckData.seed_number}
            </span>
            <span className="rounded-full border border-emerald-400/45 bg-emerald-950/75 px-3 py-0.5 text-xs font-bold text-emerald-100">
              {endingKey
                ? `已結束 · 第 ${turnsSurvived} 季`
                : currentCard?.is_backlash
                  ? '業力反噬插隊'
                  : `第 ${currentCard?.act ?? 1} 幕 · 第 ${turnsSurvived + 1} / ${deckQueue.length} 季`}
            </span>
          </div>

          <button
            type="button"
            onClick={toggleMute}
            className="rounded-full border border-sky-400/45 bg-slate-900/80 px-3.5 py-1 text-xs font-semibold text-sky-100 hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
          >
            {isMuted ? '🔇 音效已靜音' : '🔊 音效開啟中'}
          </button>
        </header>

        {/* Banner */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-400/25 bg-slate-950/70 px-4 py-2 text-xs text-slate-200 backdrop-blur-md">
          <span className="truncate">
            {reactionBanner || '懸停或按左右方向鍵決策；指標上方僅顯示中性影響圓點，不劇透加減幅度。'}
          </span>
          {flags.length > 0 && !endingKey && (
            <span className="rounded-full border border-red-400/60 bg-red-950/75 px-2.5 py-0.5 font-semibold text-red-200">
              潛伏風險旗標：{flags.length}
            </span>
          )}
        </div>

        {/* 4 Core Meters */}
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

        {/* Main Stage */}
        {!endingKey && currentCard ? (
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
                onMouseEnter={() => setHoverSide('left')}
                onMouseLeave={() => setHoverSide(null)}
                onFocus={() => setHoverSide('left')}
                onBlur={() => setHoverSide(null)}
                onClick={() => handleChoose('left')}
                className="rounded-xl border border-amber-400/40 bg-slate-950/80 px-4 py-3 text-xs font-bold text-amber-100 hover:bg-amber-950/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400"
              >
                ← {currentCard.left_choice.label}
              </button>
              <button
                type="button"
                onMouseEnter={() => setHoverSide('right')}
                onMouseLeave={() => setHoverSide(null)}
                onFocus={() => setHoverSide('right')}
                onBlur={() => setHoverSide(null)}
                onClick={() => handleChoose('right')}
                className="rounded-xl border border-emerald-400/40 bg-slate-950/80 px-4 py-3 text-xs font-bold text-emerald-100 hover:bg-emerald-950/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              >
                {currentCard.right_choice.label} →
              </button>
            </div>
          </div>
        ) : endingInfo ? (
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
                    🔓 解鎖單槽神器：{deckData.relics.find((r) => r.key === endingInfo.unlock_relic)?.name}
                  </p>
                  <p className="text-xs text-slate-300">
                    {deckData.relics.find((r) => r.key === endingInfo.unlock_relic)?.effect}
                  </p>
                </div>
              </div>
            )}

            <pre className="whitespace-pre-wrap rounded-xl border border-slate-700 bg-slate-900/90 p-3 font-mono text-xs text-slate-200">
              {wordleSummary}
            </pre>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <button
                type="button"
                onClick={() => {
                  setCopiedShare(true);
                  navigator.clipboard?.writeText(wordleSummary).catch(() => {});
                }}
                className="rounded-xl border border-slate-600 bg-slate-800 px-4 py-2.5 text-xs font-bold text-slate-100 hover:bg-slate-700"
              >
                {copiedShare ? '✅ 已複製無雷戰績' : '📋 一鍵複製無雷戰績'}
              </button>
              <button
                type="button"
                onClick={openReportDialog}
                className="rounded-xl bg-amber-400 px-4 py-2.5 text-xs font-extrabold text-slate-950 hover:bg-amber-300"
              >
                📄 領取專屬《AI 導入風險體檢 PDF》
              </button>
            </div>

            {/* Single-Slot Relic Selector for Replay */}
            {unlockedRelics.length > 0 && (
              <div className="border-t border-slate-800 pt-3 flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-semibold text-slate-300">裝備 1 張神器重開：</span>
                  {unlockedRelics.map((rk) => {
                    const meta = deckData.relics.find((r) => r.key === rk);
                    return (
                      <button
                        key={rk}
                        type="button"
                        onClick={() => initRun(deckData, rk)}
                        className="rounded-lg border border-emerald-500/45 bg-emerald-950/60 px-2.5 py-1 text-xs font-semibold text-emerald-100 hover:bg-emerald-900"
                      >
                        {meta?.name || rk}
                      </button>
                    );
                  })}
                </div>
                <button
                  type="button"
                  onClick={() => initRun(deckData, null)}
                  className="text-xs font-semibold text-slate-300 underline hover:text-white"
                >
                  裸裝重玩本局
                </button>
              </div>
            )}
          </div>
        ) : null}
      </div>

      {/* Native <dialog> for Swiss Minimalist Diagnostic Report & Email PDF Lead Capture */}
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

        <form onSubmit={handleRequestPdf} className="flex flex-col sm:flex-row gap-2.5 border-t border-slate-200 dark:border-slate-700 pt-4">
          <input
            type="text"
            value={companyInput}
            onChange={(e) => setCompanyInput(e.target.value)}
            placeholder="公司名稱（選填）"
            className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-3 py-2 text-xs"
          />
          <input
            type="email"
            required
            value={emailInput}
            onChange={(e) => setEmailInput(e.target.value)}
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
              onClick={handleDownloadPdf}
              className="rounded bg-emerald-700 px-3 py-1 font-bold text-white hover:bg-emerald-600"
            >
              下載 PDF（{pdfReport.filename}）
            </button>
          </div>
        )}
      </dialog>
    </section>
  );
};
