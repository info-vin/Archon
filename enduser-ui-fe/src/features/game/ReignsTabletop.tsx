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
import { DiagnosticReportDialog } from './DiagnosticReportDialog';
import { ReignsCardStage } from './ReignsCardStage';
import { ReignsEndingView } from './ReignsEndingView';
import {
  getOrCreatePlayerKey,
  loadUnlockedRelics,
  METER_META,
  meterEmojiBar,
  REIGNS_ASSETS,
  saveUnlockedRelic,
  type MeterKey,
} from './reignsAssets';
import { useReignsAudio } from './useReignsAudio';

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
        nextMeters.trust = cfg.reigns_warning_low;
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

        <ReignsCardStage
          cfg={cfg}
          meters={meters}
          currentCard={endingKey ? null : currentCard}
          previewChoice={previewChoice}
          equippedRelic={equippedRelic}
          onHoverSide={setHoverSide}
          onChoose={handleChoose}
        />

        {endingInfo && (
          <ReignsEndingView
            endingInfo={endingInfo}
            relics={deckData.relics}
            unlockedRelics={unlockedRelics}
            wordleSummary={wordleSummary}
            copiedShare={copiedShare}
            onCopyShare={() => {
              setCopiedShare(true);
              navigator.clipboard?.writeText(wordleSummary).catch(() => {});
            }}
            onOpenReport={openReportDialog}
            onReplay={(relicKey) => initRun(deckData, relicKey)}
          />
        )}
      </div>

      <DiagnosticReportDialog
        dialogRef={dialogRef}
        diagnostic={diagnostic}
        companyInput={companyInput}
        emailInput={emailInput}
        pdfLoading={pdfLoading}
        pdfError={pdfError}
        pdfReport={pdfReport}
        onCompanyChange={setCompanyInput}
        onEmailChange={setEmailInput}
        onSubmit={handleRequestPdf}
        onDownload={handleDownloadPdf}
      />
    </section>
  );
};
