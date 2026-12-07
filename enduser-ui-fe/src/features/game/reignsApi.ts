import { callAPI } from '@/services/api/apiClient';
import type { AgentRole, MeterKey, RiskTier } from './reignsAssets';

export interface ReignsGameConfig {
  reigns_deck_size: number;
  reigns_initial_meter_value: number;
  reigns_meter_min: number;
  reigns_meter_max: number;
  reigns_warning_low: number;
  reigns_warning_high: number;
  reigns_fog_big_delta_threshold: number;
  reigns_diagnostic_high_risk_max: number;
  reigns_diagnostic_moderate_max: number;
  reigns_bg_overlay_top_alpha: number;
  reigns_bg_overlay_bottom_alpha: number;
  reigns_bgm_default_volume: number;
  reigns_sfx_default_volume: number;
  reigns_default_bgm_track: string;
}

export interface ReignsChoiceOption {
  label: string;
  delta: Record<MeterKey, number>;
  telemetry: Record<string, number>;
  reaction: string;
  plant_flag: string | null;
  blind_spot_summary: string | null;
  agenda_topic: string | null;
}

export interface ReignsCard {
  card_key: string;
  act: 1 | 2 | 3;
  sort_order: number;
  is_backlash: boolean;
  trigger_flag: string | null;
  agent_role: AgentRole;
  role_label: string;
  title: string;
  prompt_text: string;
  left_choice: ReignsChoiceOption;
  right_choice: ReignsChoiceOption;
}

export interface ReignsEndingInfo {
  title: string;
  tag: string;
  quote: string;
  unlock_relic: string;
}

export interface ReignsRelicInfo {
  key: string;
  name: string;
  effect: string;
}

export interface DailyDeckResponse {
  seed_date: string;
  seed_number: number;
  config: ReignsGameConfig;
  cards: ReignsCard[];
  backlash_cards: ReignsCard[];
  endings: Record<string, ReignsEndingInfo>;
  relics: ReignsRelicInfo[];
}

export interface ChoiceRecordPayload {
  card_key: string;
  side: 'left' | 'right';
}

export interface DiagnosticAxisResult {
  key: string;
  label: string;
  score: number;
  tier: RiskTier;
}

export interface DynamicDiagnostic {
  archetype: string;
  axes: DiagnosticAxisResult[];
  scores: Record<string, number>;
  blind_spots: string[];
  agenda_topics: string[];
}

export interface DiagnosticReportResponse {
  status: string;
  diagnostic: DynamicDiagnostic;
  pdf_base64: string;
  filename: string;
}

export function fetchDailyDeck(): Promise<DailyDeckResponse> {
  return callAPI<DailyDeckResponse>('/api/game/public/daily-deck', { method: 'GET' });
}

export function submitDailyRunResult(payload: {
  seed_date: string;
  player_key: string;
  turns_survived: number;
  ending_key: string;
  choices: ChoiceRecordPayload[];
}): Promise<{ status: string; diagnostic: DynamicDiagnostic }> {
  return callAPI<{ status: string; diagnostic: DynamicDiagnostic }>('/api/game/public/run-result', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function requestDiagnosticPdfReport(payload: {
  email: string;
  company_name?: string;
  turns_survived: number;
  ending_key: string;
  choices: ChoiceRecordPayload[];
}): Promise<DiagnosticReportResponse> {
  return callAPI<DiagnosticReportResponse>('/api/game/public/diagnostic-report', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}
