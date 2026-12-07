import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ReignsTabletop } from './ReignsTabletop';
import * as reignsApi from './reignsApi';

const MOCK_DECK: reignsApi.DailyDeckResponse = {
  seed_date: '2026-12-07',
  seed_number: 42,
  config: {
    reigns_deck_size: 12,
    reigns_initial_meter_value: 50,
    reigns_meter_min: 0,
    reigns_meter_max: 100,
    reigns_warning_low: 20,
    reigns_warning_high: 85,
    reigns_fog_big_delta_threshold: 14,
    reigns_diagnostic_high_risk_max: 35,
    reigns_diagnostic_moderate_max: 65,
    reigns_bg_overlay_top_alpha: 0.38,
    reigns_bg_overlay_bottom_alpha: 0.56,
    reigns_bgm_default_volume: 0.35,
    reigns_sfx_default_volume: 0.65,
    reigns_default_bgm_track: 'bgm_cyberpunk',
  },
  cards: [
    {
      card_key: 'card-01-shadow-ai',
      act: 1,
      sort_order: 1,
      is_backlash: false,
      trigger_flag: null,
      agent_role: 'alice',
      role_label: '業務總監',
      title: '業務部偷跑的外掛',
      prompt_text: '業務私下用國外工具整理名單，簽約率多三成！',
      left_choice: {
        label: '默許繼續衝業績',
        delta: { cash: 12, trust: -50, compute: -8, buzz: 6 },
        telemetry: { speed_aggression: 15, security_discipline: -18, cost_control: 5, org_alignment: -5 },
        reaction: '業績先衝！',
        plant_flag: 'FLAG_SHADOW_AI',
        blind_spot_summary: '影子 AI 外流',
        agenda_topic: '盤點工具邊界',
      },
      right_choice: {
        label: '叫停改走合規',
        delta: { cash: -10, trust: 10, compute: 8, buzz: -6 },
        telemetry: { speed_aggression: -10, security_discipline: 15, cost_control: -5, org_alignment: 8 },
        reaction: '先守底線。',
        plant_flag: null,
        blind_spot_summary: null,
        agenda_topic: null,
      },
    },
  ],
  backlash_cards: [],
  endings: {
    trust_low: {
      title: '《全網封鎖社死》',
      tag: '客戶信任歸零 (0%)',
      quote: '省下了把關的時間。',
      unlock_relic: 'action_reranker',
    },
    victory: {
      title: '《穩健商轉》',
      tag: '第 12 季穩健落幕',
      quote: '守住黃金平衡。',
      unlock_relic: 'action_neurotoxin',
    },
  },
  relics: [
    {
      key: 'action_reranker',
      name: '品質覆核閘門',
      effect: '擋掉一次信任歸零。',
    },
  ],
};

describe('ReignsTabletop', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    });
    HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open');
    });
    HTMLMediaElement.prototype.play = vi.fn(() => Promise.resolve());
    HTMLMediaElement.prototype.pause = vi.fn();
  });

  it('renders SSOT deck, shows Information Fog dots without spoilers, and triggers ending + PDF report', async () => {
    vi.spyOn(reignsApi, 'fetchDailyDeck').mockResolvedValue(MOCK_DECK);
    vi.spyOn(reignsApi, 'submitDailyRunResult').mockResolvedValue({
      status: 'success',
      diagnostic: {
        archetype: '高速擴張型先鋒',
        axes: [
          { key: 'security_discipline', label: '資安治理紀律', score: 0, tier: 'high_risk' },
        ],
        scores: { security_discipline: 0 },
        blind_spots: ['影子 AI 外流'],
        agenda_topics: ['盤點工具邊界'],
      },
    });
    const pdfSpy = vi.spyOn(reignsApi, 'requestDiagnosticPdfReport').mockResolvedValue({
      status: 'success',
      diagnostic: {
        archetype: '高速擴張型先鋒',
        axes: [],
        scores: { security_discipline: 0 },
        blind_spots: ['影子 AI 外流'],
        agenda_topics: ['盤點工具邊界'],
      },
      pdf_base64: 'JVBERi0xLjQ=',
      filename: 'archon-ai-readiness-acme.pdf',
    });

    render(<ReignsTabletop />);

    await waitFor(() => {
      expect(screen.getByText('業務私下用國外工具整理名單，簽約率多三成！')).toBeInTheDocument();
    });

    const leftBtn = screen.getByRole('button', { name: /默許繼續衝業績/ });
    fireEvent.mouseEnter(leftBtn);

    // Information Fog dot should activate without revealing exact numeric deltas
    expect(screen.getByTestId('fog-dot-trust').className).toContain('bg-white');
    expect(screen.queryByText('-50')).not.toBeInTheDocument();

    fireEvent.click(leftBtn);

    await waitFor(() => {
      expect(screen.getByText('《全網封鎖社死》')).toBeInTheDocument();
    });

    // Unlocked relic persisted in localStorage
    expect(screen.getByText(/解鎖單槽神器：品質覆核閘門/)).toBeInTheDocument();

    // Open PDF report dialog & submit corporate email
    fireEvent.click(screen.getByRole('button', { name: /領取專屬《AI 導入風險體檢 PDF》/ }));
    expect(HTMLDialogElement.prototype.showModal).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByPlaceholderText('輸入企業信箱領取完整體檢 PDF'), {
      target: { value: 'cto@acme.tw' },
    });
    fireEvent.click(screen.getByRole('button', { name: '產出專屬 PDF' }));

    await waitFor(() => {
      expect(pdfSpy).toHaveBeenCalledWith({
        email: 'cto@acme.tw',
        company_name: undefined,
        turns_survived: 1,
        ending_key: 'trust_low',
        choices: [{ card_key: 'card-01-shadow-ai', side: 'left' }],
      });
    });
    expect(screen.getByRole('button', { name: /下載 PDF/ })).toBeInTheDocument();
  });
});
