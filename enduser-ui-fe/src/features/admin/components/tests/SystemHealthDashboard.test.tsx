import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SystemHealthDashboard } from '../SystemHealthDashboard';
import { api } from '@/services/api';

vi.mock('@/services/api', () => ({
  api: {
    getSystemOverview: vi.fn(),
    getAiUsage: vi.fn(),
    getConnectivityLogs: vi.fn(),
    getAgentXPStats: vi.fn(),
    getRecentTokenUsage: vi.fn(),
    getAiHealth: vi.fn(),
  },
}));

vi.mock('../RAGPlayground', () => ({ RAGPlayground: () => <div data-testid="rag-playground" /> }));
vi.mock('../ClockworkJobsTable', () => ({ ClockworkJobsTable: () => <div data-testid="clockwork-jobs" /> }));

const mockOverview = {
  status: 'healthy',
  rag: { status: 'healthy', details: { errors: [] } },
  errors_24h: 0,
  cost_24h: 0.1234,
  active_agents: [{ id: 'clockwork', name: 'Archon Clockwork', role: 'system', status: 'active', jobs_snapshot: [] }],
  timestamp: '2026-12-22T09:00:00Z',
};

describe('SystemHealthDashboard (on-demand secondary panels)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    (api.getSystemOverview as any).mockResolvedValue(mockOverview);
    (api.getAiUsage as any).mockResolvedValue({ daily_costs: [], is_real_data: true });
    (api.getAgentXPStats as any).mockResolvedValue([]);
    (api.getRecentTokenUsage as any).mockResolvedValue([]);
    (api.getConnectivityLogs as any).mockResolvedValue([]);
    (api.getAiHealth as any).mockResolvedValue({ status: 'healthy', models: [] });
  });

  it('fetches only system-overview on mount and defers all secondary panels', async () => {
    render(<SystemHealthDashboard />);
    expect(await screen.findByText('1 registered system entities')).toBeInTheDocument();
    expect(api.getSystemOverview).toHaveBeenCalledTimes(1);
    expect(api.getAiUsage).not.toHaveBeenCalled();
    expect(api.getAgentXPStats).not.toHaveBeenCalled();
    expect(api.getRecentTokenUsage).not.toHaveBeenCalled();
    expect(api.getConnectivityLogs).not.toHaveBeenCalled();
    expect(api.getAiHealth).not.toHaveBeenCalled();
  });

  it('loads each secondary panel only once when expanded and renders empty states', async () => {
    const user = userEvent.setup();
    render(<SystemHealthDashboard />);
    await screen.findByText('1 registered system entities');

    await user.click(screen.getByRole('button', { name: 'Load Cost Analysis' }));
    expect(await screen.findByText('No cost data recorded yet.')).toBeInTheDocument();
    expect(api.getAiUsage).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: 'Hide Details' }));
    await user.click(screen.getByRole('button', { name: 'Load Cost Analysis' }));
    expect(api.getAiUsage).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: 'Load XP / ROI' }));
    await waitFor(() => expect(api.getAgentXPStats).toHaveBeenCalledTimes(1));

    await user.click(screen.getByRole('button', { name: 'Load Transactions' }));
    expect(await screen.findByText('No recent transactions found in token_usage table.')).toBeInTheDocument();
    expect(api.getRecentTokenUsage).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: 'Load Exception Logs' }));
    expect(await screen.findByText('No connectivity exceptions detected in the last window.')).toBeInTheDocument();
    expect(api.getConnectivityLogs).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: 'Load Matrix' }));
    expect(await screen.findByText('No model health records reported.')).toBeInTheDocument();
    expect(api.getAiHealth).toHaveBeenCalledTimes(1);
  });

  it('preserves error and retry states for failed secondary panels', async () => {
    const user = userEvent.setup();
    (api.getConnectivityLogs as any)
      .mockRejectedValueOnce(new Error('DB timeout'))
      .mockResolvedValueOnce([{ id: 'l1', source: 'llm', message: '429 rate limit', created_at: '2026-12-22T09:00:00Z' }]);

    render(<SystemHealthDashboard />);
    await screen.findByText('1 registered system entities');

    await user.click(screen.getByRole('button', { name: 'Load Exception Logs' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('DB timeout');

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('429 rate limit')).toBeInTheDocument();
    expect(api.getConnectivityLogs).toHaveBeenCalledTimes(2);
  });
});
