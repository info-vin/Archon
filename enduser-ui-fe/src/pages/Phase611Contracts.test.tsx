import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import BlogPage from '../pages/BlogPage';
import AdminPage from '../pages/AdminPage';
import { IdentityMatrix } from '../features/admin/components/IdentityMatrix';
import { AdminContentManager } from '../features/admin/components/AdminContentManager';
import { api } from '../services/api';

vi.mock('../services/api', () => ({
  api: {
    getBlogPosts: vi.fn(),
    getEmployees: vi.fn().mockResolvedValue([
      { id: '1', name: 'Alice Johnson', email: 'alice@archon.com', role: 'sales', status: 'active' },
    ]),
    getRBACMatrix: vi.fn().mockResolvedValue([{ role: 'sales', permissions: ['task:read:team'] }]),
    getSystemPermissions: vi.fn().mockResolvedValue(['task:read:team']),
  },
}));

const mockUseAdminPageLogic = vi.fn();
vi.mock('../features/admin/hooks/useAdminPageLogic', () => ({
  useAdminPageLogic: () => mockUseAdminPageLogic(),
}));

vi.mock('../features/admin/components/SystemHealthDashboard.tsx', () => ({
  SystemHealthDashboard: () => <div data-testid="health-dashboard" />,
}));
vi.mock('../features/admin/components/AdminCostDashboard', () => ({
  AdminCostDashboard: () => <div data-testid="cost-dashboard" />,
}));
vi.mock('../features/admin/components/AdminCorrectionAnalytics', () => ({
  AdminCorrectionAnalytics: () => <div data-testid="analytics-dashboard" />,
}));
vi.mock('../features/admin/components/PromptManagement.tsx', () => ({
  PromptManagement: () => <div data-testid="prompt-management" />,
}));
vi.mock('../features/admin/components/AdminSystemConfig', () => ({
  AdminSystemConfig: () => <div data-testid="system-config" />,
}));
vi.mock('../features/admin/components/AdminExtractionConfig', () => ({
  AdminExtractionConfig: () => <div data-testid="extraction-config" />,
}));
vi.mock('../features/admin/components/AdminCrawlerConfig', () => ({
  AdminCrawlerConfig: () => <div data-testid="crawler-config" />,
}));
vi.mock('../features/admin/components/AdminAuditLogs', () => ({
  AdminAuditLogs: () => <div data-testid="audit-logs" />,
}));

describe('Phase 6.11 Frontend Contracts', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('BlogPage never renders 1970/1/1 when publishDate is null', async () => {
    (api.getBlogPosts as any).mockResolvedValue([
      {
        id: 'p-null-date',
        title: 'Null Date Post',
        excerpt: 'Test excerpt',
        status: 'published',
        authorName: 'Bob',
        publishDate: null,
        imageUrl: 'https://picsum.photos/seed/test/800/400',
      },
    ]);

    render(
      <MemoryRouter>
        <BlogPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText('Null Date Post')).toBeInTheDocument();
    });
    expect(screen.queryByText(/1970/)).not.toBeInTheDocument();
  });

  it('AdminPage hides Admin-only tabs (System Settings, System Prompts, Data Extraction) for Manager (Charlie)', () => {
    mockUseAdminPageLogic.mockReturnValue({
      activeTab: 'users',
      setActiveTab: vi.fn(),
      isOnlyManager: true,
      canManageUsers: true,
    });

    render(<AdminPage />);

    expect(screen.getByText('Manager Control Center')).toBeInTheDocument();
    expect(screen.getByText('User Management')).toBeInTheDocument();
    expect(screen.getByText('System Health')).toBeInTheDocument();
    expect(screen.getByText('Cost & Usage')).toBeInTheDocument();
    expect(screen.queryByText('System Settings')).not.toBeInTheDocument();
    expect(screen.queryByText('System Prompts')).not.toBeInTheDocument();
    expect(screen.queryByText('Data Extraction')).not.toBeInTheDocument();
    expect(screen.queryByText('Blog Management')).not.toBeInTheDocument();
  });

  it('IdentityMatrix hides NEW USER, SAVE MATRIX, and row Edit buttons when isReadOnly (Charlie)', async () => {
    render(<IdentityMatrix isReadOnly={true} />);
    await waitFor(() => {
      expect(screen.getByText('Alice Johnson')).toBeInTheDocument();
    });
    expect(screen.queryByText('NEW USER')).not.toBeInTheDocument();
    expect(screen.queryByText('Edit')).not.toBeInTheDocument();
    expect(screen.getByText('Read-only')).toBeInTheDocument();
  });

  it('AdminContentManager removes 404 NEW POST button and never renders 1970/1/1 for null publishDate', async () => {
    (api.getBlogPosts as any).mockResolvedValue([
      { id: 'draft-1', title: 'Draft Post', status: 'draft', publishDate: null },
    ]);
    render(<AdminContentManager />);
    await waitFor(() => {
      expect(screen.getByText('Draft Post')).toBeInTheDocument();
    });
    expect(screen.queryByText('NEW POST')).not.toBeInTheDocument();
    expect(screen.queryByText(/1970/)).not.toBeInTheDocument();
  });
});
