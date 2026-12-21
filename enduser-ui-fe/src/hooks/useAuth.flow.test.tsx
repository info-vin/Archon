import { act, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { getSession, authState, apiMock } = vi.hoisted(() => ({
  getSession: vi.fn(),
  authState: {
    callback: null as ((event: string, session: { access_token?: string } | null) => void) | null,
  },
  apiMock: {
    getCurrentUser: vi.fn(),
    login: vi.fn(),
    logout: vi.fn(),
  },
}));

vi.mock('../services/api', () => ({
  api: apiMock,
  supabase: {
    auth: {
      getSession: (...args: unknown[]) => getSession(...args),
      onAuthStateChange: (cb: (event: string, session: { access_token?: string } | null) => void) => {
        authState.callback = cb;
        return { data: { subscription: { unsubscribe: vi.fn() } } };
      },
    },
  },
}));

import { AuthProvider, useAuth } from './useAuth';

function Probe() {
  const { user, isAuthenticated, isAdmin, login, logout } = useAuth();
  return (
    <div>
      <span data-testid="state">
        {isAuthenticated ? `${user?.name}:${isAdmin}` : 'anon'}
      </span>
      <button onClick={() => login({ email: 'a@x.com', password: 'pw' })}>login</button>
      <button onClick={() => logout()}>logout</button>
    </div>
  );
}

describe('hooks/useAuth full flows (#685 FE-A)', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    authState.callback = null;
  });

  it('initializes from active supabase session and supports login/logout', async () => {
    getSession.mockResolvedValue({ data: { session: { access_token: 'sess-tok' } } });
    apiMock.getCurrentUser.mockResolvedValue({ id: '1', name: 'Boss', role: 'system_admin' });
    apiMock.login.mockResolvedValue({ id: '2', name: 'Bob', role: 'marketing' });
    apiMock.logout.mockResolvedValue(undefined);

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    expect(await screen.findByText('Boss:true')).toBeInTheDocument();
    expect(localStorage.getItem('archon_token')).toBe('sess-tok');

    await act(async () => {
      screen.getByText('login').click();
    });
    await waitFor(() => expect(screen.getByText('Bob:false')).toBeInTheDocument());

    await act(async () => {
      screen.getByText('logout').click();
    });
    await waitFor(() => expect(screen.getByText('anon')).toBeInTheDocument());
  });

  it('falls back to legacy archon_token and handles syncIdentity error and SIGNED_IN', async () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    localStorage.setItem('archon_token', 'legacy-tok');
    getSession.mockResolvedValue({ data: { session: null } });
    apiMock.getCurrentUser.mockRejectedValueOnce(new Error('net err')).mockResolvedValueOnce({
      id: '3',
      name: 'Alice',
      role: 'sales',
    });

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    expect(await screen.findByText('anon')).toBeInTheDocument();

    act(() => {
      authState.callback?.('SIGNED_IN', { access_token: 'new-tok' });
    });
    expect(await screen.findByText('Alice:false')).toBeInTheDocument();
    expect(localStorage.getItem('archon_token')).toBe('new-tok');
    errSpy.mockRestore();
  });

  it('deduplicates SIGNED_IN emitted during login and keeps children mounted', async () => {
    getSession.mockResolvedValue({ data: { session: null } });
    let resolveLogin!: (u: { id: string; name: string; role: string }) => void;
    apiMock.login.mockImplementation(
      () =>
        new Promise((resolve) => {
          authState.callback?.('SIGNED_IN', { access_token: 'login-tok' });
          resolveLogin = resolve;
        }),
    );

    const mountSpy = vi.fn();
    function MountedProbe() {
      const { login, user } = useAuth();
      mountSpy();
      return (
        <div>
          <span data-testid="name">{user?.name ?? 'anon'}</span>
          <button onClick={() => login({ email: 'a@x.com', password: 'pw' })}>go</button>
        </div>
      );
    }

    render(
      <AuthProvider>
        <MountedProbe />
      </AuthProvider>,
    );

    expect(await screen.findByText('anon')).toBeInTheDocument();
    const callsBefore = apiMock.getCurrentUser.mock.calls.length;

    await act(async () => {
      screen.getByText('go').click();
    });
    expect(screen.queryByText(/Syncing HUD/i)).not.toBeInTheDocument();
    expect(apiMock.getCurrentUser.mock.calls.length).toBe(callsBefore);

    await act(async () => {
      resolveLogin({ id: '4', name: 'Alice', role: 'sales' });
    });
    expect(await screen.findByText('Alice')).toBeInTheDocument();
    expect(localStorage.getItem('archon_token')).toBe('login-tok');
    expect(apiMock.getCurrentUser.mock.calls.length).toBe(callsBefore);
  });

  it('throws when useAuth is called outside AuthProvider', () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    function Bad() {
      useAuth();
      return null;
    }
    expect(() => render(<Bad />)).toThrow('useAuth missing provider');
    errSpy.mockRestore();
  });
});
