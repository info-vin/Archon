import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { RolePipelineBar } from './RolePipelineBar';

const mockGetLeads = vi.fn();
const mockUpdateLead = vi.fn();
const mockGetBlogPosts = vi.fn();

vi.mock('@/services/api', () => ({
  api: {
    getLeads: (...args: unknown[]) => mockGetLeads(...args),
    updateLead: (...args: unknown[]) => mockUpdateLead(...args),
    getBlogPosts: (...args: unknown[]) => mockGetBlogPosts(...args),
  },
}));

describe('RolePipelineBar (Phase 7.1 Wave 4)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUpdateLead.mockResolvedValue({ lead: { id: 'l1', status: 'contacted' } });
  });

  it('uses backend SSOT stalled threshold and lets Alice mark a stalled lead contacted', async () => {
    mockGetLeads.mockResolvedValue([
      {
        id: 'l1',
        company_name: '靜安健康',
        job_title: 'AI PM',
        status: 'qualified',
        is_stalled: true,
        stalled_days: 9,
        stalled_threshold_days: 5,
      },
      { id: 'l2', status: 'contacted', is_stalled: false, stalled_threshold_days: 5 },
      { id: 'l3', status: 'dormant', is_stalled: false, stalled_threshold_days: 5 },
    ]);

    render(
      <MemoryRouter>
        <RolePipelineBar role="sales" scopeFilter="sales" />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText('商機管線 (Alice)')).toBeInTheDocument();
    });
    expect(screen.getByText('滯留 ≥5天 1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '展開滯留潛客明細' }));
    expect(screen.getByText('靜安健康')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '標記 靜安健康 已聯絡' }));
    await waitFor(() => {
      expect(mockUpdateLead).toHaveBeenCalledWith('l1', { status: 'contacted' });
    });
  });

  it('lets Bob expand changes_requested blog posts with score and review_notes', async () => {
    mockGetBlogPosts.mockResolvedValue([
      { id: 'b1', title: '聲活數位研報', status: 'changes_requested', ai_score: 100, review_notes: '樣板套話過多' },
      { id: 'b2', title: '待審文章', status: 'review', ai_score: 90 },
      { id: 'b3', title: '已發布文章', status: 'published', ai_score: 95 },
    ]);

    render(
      <MemoryRouter>
        <RolePipelineBar role="marketing" scopeFilter="marketing" />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText('內容管線 (Bob)')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '展開待修改與進行中文章明細' }));
    expect(screen.getByText('聲活數位研報')).toBeInTheDocument();
    expect(screen.getByText('退修意見：樣板套話過多')).toBeInTheDocument();
  });
});
