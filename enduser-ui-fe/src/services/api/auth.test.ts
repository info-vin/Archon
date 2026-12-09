import { beforeEach, describe, expect, it, vi } from 'vitest';

const { supabaseMock, callAPIMock } = vi.hoisted(() => ({
  supabaseMock: {
    auth: {
      signInWithPassword: vi.fn(),
      signOut: vi.fn(),
      getSession: vi.fn(),
      updateUser: vi.fn(),
    },
    from: vi.fn(),
  },
  callAPIMock: vi.fn(),
}));

vi.mock('./client', () => ({
  supabase: supabaseMock,
}));

vi.mock('./apiClient', () => ({
  callAPI: (...args: unknown[]) => callAPIMock(...args),
}));

import { authApi } from './auth';
import { userState } from './base';

describe('services/api/auth (#685 FE-A)', () => {
  beforeEach(() => {
    localStorage.clear();
    userState.cache = null;
    vi.clearAllMocks();
  });

  it('login stores token and resolves profile; logout signs out and clears cache', async () => {
    supabaseMock.auth.signInWithPassword.mockResolvedValue({
      data: { user: { id: 'u1' }, session: { access_token: 'tok-login' } },
      error: null,
    });
    supabaseMock.auth.getSession.mockResolvedValue({
      data: { session: { user: { id: 'u1', email: 'a@x.com', user_metadata: {} } } },
      error: null,
    });
    const maybeSingle = vi.fn().mockResolvedValue({
      data: { id: 'u1', email: 'a@x.com', role: 'admin', name: 'Ada' },
      error: null,
    });
    supabaseMock.from.mockReturnValue({
      select: () => ({ eq: () => ({ maybeSingle }) }),
    });

    const user = await authApi.login({ email: 'a@x.com', password: 'pw' });
    expect(user?.name).toBe('Ada');
    expect(localStorage.getItem('archon_token')).toBe('tok-login');

    // Cache hit returns immediately
    expect(await authApi.getCurrentUser()).toEqual(user);

    supabaseMock.auth.signOut.mockResolvedValue({ error: null });
    await authApi.logout();
    expect(userState.cache).toBeNull();
  });

  it('login and logout throw on supabase errors', async () => {
    supabaseMock.auth.signInWithPassword.mockResolvedValue({
      data: { user: null, session: null },
      error: { message: 'Invalid credentials' },
    });
    await expect(authApi.login({ email: 'a@x.com', password: 'bad' })).rejects.toThrow('Invalid credentials');

    supabaseMock.auth.signOut.mockResolvedValue({ error: { message: 'Signout failed' } });
    await expect(authApi.logout()).rejects.toThrow('Signout failed');
  });

  it('getCurrentUser falls back to metadata when profile is missing and returns null on session failure', async () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    supabaseMock.auth.getSession.mockResolvedValueOnce({
      data: { session: { user: { id: 'u2', email: 'bob@x.com', user_metadata: { role: 'marketing', name: 'Bob' } } } },
      error: null,
    });
    supabaseMock.from.mockReturnValue({
      select: () => ({ eq: () => ({ maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }) }) }),
    });

    const user = await authApi.getCurrentUser();
    expect(user?.name).toBe('Bob');
    expect(user?.role).toBe('marketing');

    userState.cache = null;
    supabaseMock.auth.getSession.mockRejectedValueOnce(new Error('timeout'));
    expect(await authApi.getCurrentUser()).toBeNull();
    warnSpy.mockRestore();
  });

  it('covers admin/user/RBAC API wrappers and password update', async () => {
    callAPIMock
      .mockResolvedValueOnce({ profile: { id: '1' } })
      .mockResolvedValueOnce({ permissions: ['task:create'] })
      .mockResolvedValueOnce({ profile: { id: '1', name: 'New' } })
      .mockResolvedValueOnce({ profiles: [{ id: '1' }] })
      .mockResolvedValueOnce([{ id: '1' }])
      .mockResolvedValueOnce([{ id: '1' }])
      .mockResolvedValueOnce([{ id: 'bot1' }])
      .mockResolvedValueOnce({})
      .mockResolvedValueOnce([{ role: 'admin' }])
      .mockResolvedValueOnce({ role: 'sales' });

    expect(await authApi.adminCreateUser({ email: 'x@y.com', name: 'X', role: 'sales' } as any)).toEqual({ id: '1' });
    expect(await authApi.getSystemPermissions()).toEqual(['task:create']);
    expect(await authApi.updateEmployee('1', { name: 'New' })).toEqual({ id: '1', name: 'New' });
    expect(await authApi.getEmployees()).toEqual([{ id: '1' }]);
    expect(await authApi.getEmployees()).toEqual([{ id: '1' }]);
    expect(await authApi.getAssignableUsers()).toEqual([{ id: '1' }]);
    expect(await authApi.getAssignableAgents()).toEqual([{ id: 'bot1' }]);
    await authApi.resetPassword('1', 'pw123');
    expect(await authApi.getRBACMatrix()).toEqual([{ role: 'admin' }]);
    expect(await authApi.updateRBACRole('sales', ['task:create'], 'desc')).toEqual({ role: 'sales' });

    supabaseMock.auth.updateUser.mockResolvedValueOnce({ error: null });
    await authApi.updateUserEmail('new@x.com');
    supabaseMock.auth.updateUser.mockResolvedValueOnce({ error: null });
    await authApi.updateUserPassword('new-pw');
    supabaseMock.auth.updateUser.mockResolvedValueOnce({ error: { message: 'weak pw' } });
    await expect(authApi.updateUserPassword('1')).rejects.toThrow('weak pw');
  });
});
