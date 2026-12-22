import { render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import DashboardPage from './DashboardPage';
import { useAuth } from '../hooks/useAuth.tsx';
import { api } from '../services/api';

vi.mock('../hooks/useAuth.tsx', () => ({
  useAuth: vi.fn(),
}));

vi.mock('../services/api', () => ({
  api: {
    getTasks: vi.fn(),
    getProjects: vi.fn(),
    getLeads: vi.fn(),
    getVisitLogs: vi.fn(),
    getBlogPosts: vi.fn(),
    getEmployees: vi.fn(),
  },
}));

const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

const salesTask = {
  id: 't-sales-1',
  project_id: 'p1',
  title: 'Follow up ACME Corp',
  description: 'Confirm budget and timeline with CTO',
  status: 'todo',
  assignee: 'Alice',
  assignee_id: 'sales-1',
  task_order: 1,
  priority: 'high',
  feature: 'sales_followup',
  due_date: '2026-12-31T00:00:00Z',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  attachments: [],
};

const marketingTask = {
  ...salesTask,
  id: 't-mkt-1',
  title: 'Publish Q4 Case Study',
  description: 'Final executive review notes',
  assignee: 'Bob',
  assignee_id: 'mkt-1',
  feature: 'content_marketing',
};

describe('DashboardPage deferred loading (G6)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getVisitLogs).mockResolvedValue([]);
    vi.mocked(api.getProjects).mockResolvedValue([{ id: 'p1', title: 'Alpha Project' } as any]);
    vi.mocked(api.getEmployees).mockResolvedValue([]);
  });

  it('waits for sales leads before fetching tasks/projects, loads once without duplicates, and renders description', async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: 'sales-1', name: 'Alice', role: 'sales' },
      isAdmin: false,
      isAuthenticated: true,
      loading: false,
    } as any);

    const leadsDef = deferred<any[]>();
    vi.mocked(api.getLeads).mockReturnValue(leadsDef.promise);
    vi.mocked(api.getTasks).mockResolvedValue([salesTask] as any);

    render(
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(api.getLeads).toHaveBeenCalledTimes(1);
    });
    expect(api.getTasks).not.toHaveBeenCalled();
    expect(api.getProjects).not.toHaveBeenCalled();

    leadsDef.resolve([{ id: 'l1', status: 'qualified', company_name: 'ACME' }]);

    expect(await screen.findByTestId('scout-qualified')).toHaveTextContent('1');
    await waitFor(() => {
      expect(api.getTasks).toHaveBeenCalledTimes(1);
      expect(api.getProjects).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText('Follow up ACME Corp')).toBeInTheDocument();
    expect(screen.getByText('Confirm budget and timeline with CTO')).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Alpha Project' })).toBeInTheDocument();
    expect(api.getLeads).toHaveBeenCalledTimes(1);
  });

  it('still loads tasks and projects when sales leads fails with HTTP 500', async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: 'sales-1', name: 'Alice', role: 'sales' },
      isAdmin: false,
      isAuthenticated: true,
      loading: false,
    } as any);

    vi.mocked(api.getLeads).mockRejectedValue(new Error('HTTP 500'));
    vi.mocked(api.getTasks).mockResolvedValue([salesTask] as any);

    render(
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(api.getTasks).toHaveBeenCalledTimes(1);
      expect(api.getProjects).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText('Follow up ACME Corp')).toBeInTheDocument();
  });

  it('loads marketing tasks after blogs settles (including HTTP 500 fallback)', async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: 'mkt-1', name: 'Bob', role: 'marketing' },
      isAdmin: false,
      isAuthenticated: true,
      loading: false,
    } as any);

    vi.mocked(api.getBlogPosts).mockRejectedValue(new Error('HTTP 500'));
    vi.mocked(api.getTasks).mockResolvedValue([marketingTask] as any);

    render(
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(api.getBlogPosts).toHaveBeenCalledTimes(1);
      expect(api.getTasks).toHaveBeenCalledTimes(1);
      expect(api.getProjects).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText('Publish Q4 Case Study')).toBeInTheDocument();
    expect(screen.getByText('Final executive review notes')).toBeInTheDocument();
  });

  it('resets pipelineSettled when switching user/role so deferred load runs cleanly for the new user', async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: 'sales-1', name: 'Alice', role: 'sales' },
      isAdmin: false,
      isAuthenticated: true,
      loading: false,
    } as any);
    vi.mocked(api.getLeads).mockResolvedValue([{ id: 'l1', status: 'qualified' }] as any);
    vi.mocked(api.getTasks).mockResolvedValue([salesTask] as any);

    const { rerender } = render(
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    );

    expect(await screen.findByText('Follow up ACME Corp')).toBeInTheDocument();

    const blogsDef = deferred<any[]>();
    vi.mocked(api.getBlogPosts).mockReturnValue(blogsDef.promise);
    vi.mocked(api.getTasks).mockResolvedValue([marketingTask] as any);
    vi.mocked(useAuth).mockReturnValue({
      user: { id: 'mkt-1', name: 'Bob', role: 'marketing' },
      isAdmin: false,
      isAuthenticated: true,
      loading: false,
    } as any);

    rerender(
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(api.getBlogPosts).toHaveBeenCalledTimes(1);
    });
    // Still waiting for new user's primary call -> no extra tasks fetch yet
    expect(api.getTasks).toHaveBeenCalledTimes(1);

    blogsDef.resolve([{ id: 'b1', status: 'published', title: 'Post 1' }]);

    await waitFor(() => {
      expect(api.getTasks).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByText('Publish Q4 Case Study')).toBeInTheDocument();
  });

  it('does not update unmounted component when leads resolves after unmount', async () => {
    vi.mocked(useAuth).mockReturnValue({
      user: { id: 'sales-1', name: 'Alice', role: 'sales' },
      isAdmin: false,
      isAuthenticated: true,
      loading: false,
    } as any);

    const leadsDef = deferred<any[]>();
    vi.mocked(api.getLeads).mockReturnValue(leadsDef.promise);
    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    const { unmount } = render(
      <MemoryRouter>
        <DashboardPage />
      </MemoryRouter>
    );

    unmount();
    leadsDef.resolve([{ id: 'l1', status: 'qualified' }]);
    await Promise.resolve();
    await Promise.resolve();

    expect(api.getTasks).not.toHaveBeenCalled();
    expect(consoleErrorSpy).not.toHaveBeenCalled();
    consoleErrorSpy.mockRestore();
  });
});
