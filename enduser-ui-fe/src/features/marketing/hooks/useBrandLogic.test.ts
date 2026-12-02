import { renderHook, act, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useBrandDashboard } from './useBrandDashboard';
import { useBrandLogic } from './useBrandLogic';

const mockApi = vi.hoisted(() => ({
  getBlogPosts: vi.fn(),
  getMarketingTrends: vi.fn(),
  getContentSources: vi.fn(),
  getContentContext: vi.fn(),
  getBlogPost: vi.fn(),
  draftBlogPost: vi.fn(),
  generatePitch: vi.fn(),
  updateBlogPostStatus: vi.fn(),
  deleteBlogPost: vi.fn(),
  createBlogPost: vi.fn(),
  updateBlogPost: vi.fn(),
  generateLogo: vi.fn(),
}));

vi.mock('../../../services/api', () => ({
  api: mockApi,
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { id: 'u1', name: 'Bob', role: 'employee' } }),
}));

describe('useBrandDashboard & useBrandLogic', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getBlogPosts.mockResolvedValue([
      { id: 'p1', title: 'Post 1', status: 'draft', content: 'Body 1' },
    ]);
    mockApi.getMarketingTrends.mockResolvedValue({ topics: ['AI'] });
    mockApi.getContentSources.mockResolvedValue([
      { id: 's1', type: 'lead', title: 'Acme Lead', summary: 'Need RAG', metadata: { company_name: 'Acme', job_title: 'CTO' } },
    ]);
    mockApi.getContentContext.mockResolvedValue({ context: 'ctx' });
  });

  it('useBrandDashboard loads posts/trends and updates/deletes posts', async () => {
    mockApi.updateBlogPostStatus.mockResolvedValue({});
    mockApi.deleteBlogPost.mockResolvedValue({});
    vi.spyOn(window, 'confirm').mockReturnValue(true);

    const { result } = renderHook(() => useBrandDashboard('Bob'));
    await act(async () => {
      await result.current.loadData();
    });

    expect(result.current.loading).toBe(false);
    expect(result.current.posts).toHaveLength(1);
    expect(result.current.trendsData).toEqual({ topics: ['AI'] });

    await act(async () => {
      await result.current.updatePostStatus('p1', 'published');
    });
    expect(mockApi.updateBlogPostStatus).toHaveBeenCalledWith('p1', 'published');
    expect(result.current.posts[0].status).toBe('published');

    await act(async () => {
      await result.current.handleDeletePost('p1');
    });
    expect(mockApi.deleteBlogPost).toHaveBeenCalledWith('p1');
    expect(result.current.posts).toHaveLength(0);
  });

  it('useBrandLogic composes dashboard + workbench, drafts with preview_only, and generates DM variant', async () => {
    mockApi.draftBlogPost.mockResolvedValue({ title: 'AI Draft', content: 'Draft content' });
    mockApi.generatePitch.mockResolvedValue({ content: 'Hi CTO at Acme' });

    const { result } = renderHook(() => useBrandLogic());

    await waitFor(() => {
      expect(result.current.sources).toHaveLength(1);
      expect(result.current.activeSource?.id).toBe('s1');
      expect(result.current.posts).toHaveLength(1);
    });

    await act(async () => {
      await result.current.handleMagicDraft('RAG Guide');
    });
    expect(mockApi.draftBlogPost).toHaveBeenCalledWith(
      expect.objectContaining({ topic: 'RAG Guide', preview_only: true }),
    );
    expect(result.current.workbenchTitle).toBe('AI Draft');
    expect(result.current.workbenchContent).toBe('Draft content');

    await act(async () => {
      await result.current.handleGenerateDmVariant();
    });
    expect(mockApi.generatePitch).toHaveBeenCalledWith('CTO', 'Acme', 'Draft content');
    expect(result.current.dmVariant).toBe('Hi CTO at Acme');
  });
});
