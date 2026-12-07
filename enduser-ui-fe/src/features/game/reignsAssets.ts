/**
 * Single typed asset manifest and static Tailwind v4 lookup classes for Archon: AI Readiness Tabletop.
 * Zero scattered /games/reigns/... path strings or dynamic Tailwind class interpolation.
 */

export type AgentRole = 'alice' | 'bob' | 'charlie' | 'david';
export type MeterKey = 'cash' | 'trust' | 'compute' | 'buzz';
export type RiskTier = 'high_risk' | 'moderate' | 'strong' | 'high_pressure' | 'balanced';

export const REIGNS_ASSETS = {
  images: {
    backdrop: '/games/reigns/images/bg_main_menu.webp',
    cardFrame: '/games/reigns/images/card_frame_blank.webp',
    avatars: {
      alice: '/games/reigns/images/avatar_alice.webp',
      bob: '/games/reigns/images/avatar_bob.webp',
      charlie: '/games/reigns/images/avatar_charlie.webp',
      david: '/games/reigns/images/avatar_default.webp',
    } as Record<AgentRole, string>,
    relics: {
      action_dense: '/games/reigns/images/action_dense.webp',
      action_emp: '/games/reigns/images/action_emp.webp',
      action_graphrag: '/games/reigns/images/action_graphrag.webp',
      action_keyword: '/games/reigns/images/action_keyword.webp',
      action_leech: '/games/reigns/images/action_leech.webp',
      action_neurotoxin: '/games/reigns/images/action_neurotoxin.webp',
      action_overclock: '/games/reigns/images/action_overclock.webp',
      action_reranker: '/games/reigns/images/action_reranker.webp',
      action_trojan: '/games/reigns/images/action_trojan.webp',
      action_xray: '/games/reigns/images/action_xray.webp',
    } as Record<string, string>,
  },
  audio: {
    bgm_cyberpunk: '/games/reigns/audio/bgm_cyberpunk.mp3',
    bgm_hacking: '/games/reigns/audio/bgm_hacking.mp3',
    bgm_neon_city: '/games/reigns/audio/bgm_neon_city.mp3',
    sfx_alarm: '/games/reigns/audio/sfx_alarm.mp3',
    sfx_coin: '/games/reigns/audio/sfx_coin.mp3',
    sfx_sigh: '/games/reigns/audio/sfx_sigh.mp3',
    sfx_card_flip: '/games/reigns/audio/sfx_card_flip.ogg',
    sfx_card_deal: '/games/reigns/audio/sfx_card_deal.ogg',
    sfx_metal_clank: '/games/reigns/audio/sfx_metal_clank.ogg',
  } as Record<string, string>,
} as const;

export const METER_META: ReadonlyArray<{ key: MeterKey; label: string }> = [
  { key: 'cash', label: '現金流' },
  { key: 'trust', label: '客戶信任' },
  { key: 'compute', label: 'AI 穩定度' },
  { key: 'buzz', label: '品牌聲量' },
];

export const METER_BOX_CLASSES = {
  normal: 'border-emerald-400/25 bg-slate-950/70',
  danger: 'border-red-400/80 bg-red-950/55 shadow-[0_0_16px_rgba(239,68,68,0.35)]',
} as const;

export const METER_FILL_CLASSES = {
  normal: 'bg-gradient-to-r from-teal-400 to-emerald-400',
  danger: 'bg-gradient-to-r from-rose-400 to-red-500',
} as const;

export const FOG_DOT_CLASSES = {
  none: 'bg-transparent scale-0',
  small: 'bg-amber-200 scale-90 shadow-[0_0_6px_rgba(253,230,138,0.75)]',
  big: 'bg-white scale-125 shadow-[0_0_10px_rgba(255,255,255,0.92)]',
} as const;

export const RISK_TIER_CLASSES: Record<RiskTier, string> = {
  high_risk: 'bg-red-100 text-red-800 border-red-300 dark:bg-red-950 dark:text-red-200 dark:border-red-800',
  moderate: 'bg-amber-100 text-amber-800 border-amber-300 dark:bg-amber-950 dark:text-amber-200 dark:border-amber-800',
  strong: 'bg-emerald-100 text-emerald-800 border-emerald-300 dark:bg-emerald-950 dark:text-emerald-200 dark:border-emerald-800',
  high_pressure: 'bg-orange-100 text-orange-800 border-orange-300 dark:bg-orange-950 dark:text-orange-200 dark:border-orange-800',
  balanced: 'bg-sky-100 text-sky-800 border-sky-300 dark:bg-sky-950 dark:text-sky-200 dark:border-sky-800',
};
