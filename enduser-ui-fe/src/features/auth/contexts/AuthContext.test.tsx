import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../../services/api/apiClient', () => ({
  getBaseUrl: () => 'http://localhost:8181',
}));

import { AuthProvider, useAuth } from './AuthContext';

function Consumer() {
  const { user, token, role, isLoading, error } = useAuth();
  if (isLoading) return <span>loading</span>;
  if (error) return <span>error:{error}</span>;
  return (
    <span>
      ok:{user?.email}:{token}:{role}
    </span>
  );
}

describe('features/auth AuthContext (#685 FE-A)', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('auto-logins via /api/auth/dev-token and stores token', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => ({
        access_token: 'dev-tok',
        user: { id: 'u1', email: 'admin@archon.com' },
      }),
    } as Response);

    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );

    expect(await screen.findByText('ok:admin@archon.com:dev-tok:system_admin')).toBeInTheDocument();
    expect(localStorage.getItem('archon_token')).toBe('dev-tok');
  });

  it('captures error when auto-login fails', async () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: false,
      statusText: 'Forbidden',
    } as Response);

    render(
      <AuthProvider>
        <Consumer />
      </AuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText('error:Auto-login failed: Forbidden')).toBeInTheDocument();
    });
    errSpy.mockRestore();
  });

  it('throws when useAuth is used outside AuthProvider', () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    function Bad() {
      useAuth();
      return null;
    }
    expect(() => render(<Bad />)).toThrow('useAuth must be used within an AuthProvider');
    errSpy.mockRestore();
  });
});
