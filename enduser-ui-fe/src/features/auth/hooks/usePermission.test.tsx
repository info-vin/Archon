import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { mockUseAuth } = vi.hoisted(() => ({
  mockUseAuth: vi.fn(),
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => mockUseAuth(),
}));

import { EmployeeRole } from '../types';
import { usePermission } from './usePermission';

describe('usePermission (#685 FE-A)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('denies all permissions when user is null', () => {
    mockUseAuth.mockReturnValue({ user: null, loading: false });
    const { result } = renderHook(() => usePermission());
    expect(result.current.hasPermission('task:create')).toBe(false);
  });

  it('grants wildcard permissions for admin and system_admin', () => {
    mockUseAuth.mockReturnValue({
      user: { id: '1', email: 'a@x.com', role: EmployeeRole.SYSTEM_ADMIN },
      loading: false,
    });
    const { result } = renderHook(() => usePermission());
    expect(result.current.hasPermission('user:manage')).toBe(true);
    expect(result.current.hasPermission('mcp:manage')).toBe(true);
  });

  it('merges static role permissions with dynamic user permissions/scopes case-insensitively', () => {
    mockUseAuth.mockReturnValue({
      user: {
        id: '2',
        email: 's@x.com',
        role: 'sales',
        permissions: ['CONTENT:PUBLISH'],
      },
      loading: false,
    });
    const { result } = renderHook(() => usePermission());
    expect(result.current.hasPermission('leads:view:all')).toBe(true);
    expect(result.current.hasPermission('content:publish')).toBe(true);
    expect(result.current.hasPermission('user:manage')).toBe(false);
  });
});
