import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { RolePipelineBar } from './RolePipelineBar';

const mockGetLeads = vi.fn();
const mockGetBlogPosts = vi.fn();

vi.mock('@/services/api', () => ({
  api: {
    getLeads: (...args: unknown[]) => mockGetLeads(...args),
    getBlogPosts: (...args: unknown[]) => mockGetBlogPosts(...args),
  },
}));

describe('RolePipelineBar (Phase 7.1 Wave 4)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows stalled and qualified lead metrics for Alice (sales)', async () => {
    const tenDaysAgo = new Date(Date.now() - 10 * 24 * 60 * 60 * 1000).toISOString();
    mockGetLeads.mockResolvedValue([
      { id: 'l1', status: 'qualified', created_at: tenDaysAgo },
      { id: 'l2', status: 'contacted', created_at: new Date().toISOString() },
      { id: 'l3', status: 'dormant', created_at: tenDaysAgo },
    ]);

    render(
      <MemoryRouter>
        <RolePipelineBar role="sales" scopeFilter="sales" />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText('商機管線 (Alice)')).toBeInTheDocument();
    });
    expect(screen.getByText('待跟進 1')).toBeInTheDocument();
    expect(screen.getByText('滯留 ≥7天 1')).toBeInTheDocument();
    expect(screen.getByText('休眠 1')).toBeInTheDocument();
    expect(screen.queryByText('內容管線 (Bob)')).not.toBeInTheDocument();
  });

  it('shows blog pipeline metrics including changes_requested for Bob (marketing)', async () => {
    mockGetBlogPosts.mockResolvedValue([
      { id: 'b1', status: 'review' },
      { id: 'b2', status: 'changes_requested' },
      { id: 'b3', status: 'draft' },
      { id: 'b4', status: 'published' },
    ]);

    render(
      <MemoryRouter>
        <RolePipelineBar role="marketing" scopeFilter="marketing" />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText('內容管線 (Bob)')).toBeInTheDocument();
    });
    expect(screen.getByText('待審 1')).toBeInTheDocument();
    expect(screen.getByText('待修改 1')).toBeInTheDocument();
    expect(screen.getByText('草稿 1')).toBeInTheDocument();
    expect(screen.getByText('已發布 1')).toBeInTheDocument();
    expect(screen.queryByText('商機管線 (Alice)')).not.toBeInTheDocument();
  });
});
