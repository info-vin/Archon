import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { IntelligenceHud } from './IntelligenceHud';
import { api } from '@/services/api';

vi.mock('@/services/api', () => ({
  api: {
    getMarketingIntelligence: vi.fn(),
  },
}));

describe('IntelligenceHud & ConversionFunnel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('fetches 14-day funnel intelligence, supports 14d/30d/All switching, and removes hardcoded 575%', async () => {
    (api.getMarketingIntelligence as ReturnType<typeof vi.fn>).mockResolvedValue({
      total_leads: 20,
      window_days: 14,
      funnel: {
        new: 4,
        qualified: 7,
        contacted: 3,
        converted: 1,
        archived: 5,
      },
      distribution: { 'AI/ML': 5, Management: 2, Other: 13 },
      metrics: {
        avg_conversion_hours: 12.5,
        high_value_percentage: 35.0,
        qualified_to_contacted_pct: 20.0,
        archived_rate_pct: 25.0,
      },
    });

    render(<IntelligenceHud windowDays={14} />);

    await waitFor(() => {
      expect(screen.getByText('Lead Lifecycle (14d)')).toBeInTheDocument();
    });

    expect(api.getMarketingIntelligence).toHaveBeenCalledWith(14);
    expect(screen.getByText('QUALIFIED')).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
    expect(screen.getByText('20%')).toBeInTheDocument();
    expect(screen.getByText('25%')).toBeInTheDocument();
    expect(screen.queryByText(/575%/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '30d' }));
    await waitFor(() => {
      expect(api.getMarketingIntelligence).toHaveBeenCalledWith(30);
      expect(screen.getByText('Lead Lifecycle (30d)')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'All' }));
    await waitFor(() => {
      expect(api.getMarketingIntelligence).toHaveBeenCalledWith(undefined);
      expect(screen.getByText('Lead Lifecycle (All)')).toBeInTheDocument();
    });
  });
});
