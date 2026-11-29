import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

vi.mock("@/features/shared/hooks/useSmartPolling", () => ({
  useSmartPolling: (interval: number) => ({ refetchInterval: interval }),
}));

import {
  migrationKeys,
  useMigrationHistory,
  useMigrationStatus,
  usePendingMigrations,
} from "./migrations/hooks/useMigrationQueries";
import { migrationService } from "./migrations/services/migrationService";
import {
  useClearVersionCache,
  useCurrentVersion,
  useVersionCheck,
  versionKeys,
} from "./version/hooks/useVersionQueries";
import { versionService } from "./version/services/versionService";

const createWrapper = () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
};

describe("settings/migrations", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("calls migrationService endpoints and rethrows errors", async () => {
    callAPIWithETag
      .mockResolvedValueOnce({ pending_count: 1 })
      .mockResolvedValueOnce({ migrations: [{ id: "m1" }] })
      .mockResolvedValueOnce([{ id: "m2" }]);

    expect(await migrationService.getMigrationStatus()).toEqual({ pending_count: 1 });
    expect(await migrationService.getMigrationHistory()).toEqual({ migrations: [{ id: "m1" }] });
    expect(await migrationService.getPendingMigrations()).toEqual([{ id: "m2" }]);

    callAPIWithETag.mockRejectedValue(new Error("DB error"));
    await expect(migrationService.getMigrationStatus()).rejects.toThrow("DB error");
    await expect(migrationService.getMigrationHistory()).rejects.toThrow("DB error");
    await expect(migrationService.getPendingMigrations()).rejects.toThrow("DB error");
  });

  it("exposes migrationKeys and fetches via React Query hooks", async () => {
    expect(migrationKeys.status()).toEqual(["migrations", "status"]);
    expect(migrationKeys.history()).toEqual(["migrations", "history"]);
    expect(migrationKeys.pending()).toEqual(["migrations", "pending"]);

    callAPIWithETag.mockImplementation(async (url: string) => {
      if (url === "/api/migrations/status") return { up_to_date: true };
      if (url === "/api/migrations/history") return { migrations: [] };
      if (url === "/api/migrations/pending") return [];
      return {};
    });

    const wrapper = createWrapper();
    const s = renderHook(() => useMigrationStatus(), { wrapper });
    const h = renderHook(() => useMigrationHistory(), { wrapper });
    const p = renderHook(() => usePendingMigrations(), { wrapper });

    await waitFor(() => {
      expect(s.result.current.isSuccess).toBe(true);
      expect(h.result.current.isSuccess).toBe(true);
      expect(p.result.current.isSuccess).toBe(true);
    });
  });
});

describe("settings/version", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("calls versionService endpoints and rethrows errors", async () => {
    callAPIWithETag
      .mockResolvedValueOnce({ update_available: false, latest_version: "0.2.2" })
      .mockResolvedValueOnce({ version: "0.2.2" })
      .mockResolvedValueOnce({ message: "cleared", success: true });

    expect(await versionService.checkVersion()).toEqual({ update_available: false, latest_version: "0.2.2" });
    expect(await versionService.getCurrentVersion()).toEqual({ version: "0.2.2" });
    expect(await versionService.clearCache()).toEqual({ message: "cleared", success: true });

    callAPIWithETag.mockRejectedValue(new Error("Network down"));
    await expect(versionService.checkVersion()).rejects.toThrow("Network down");
    await expect(versionService.getCurrentVersion()).rejects.toThrow("Network down");
    await expect(versionService.clearCache()).rejects.toThrow("Network down");
  });

  it("exposes versionKeys and executes query and mutation hooks", async () => {
    expect(versionKeys.check()).toEqual(["version", "check"]);
    expect(versionKeys.current()).toEqual(["version", "current"]);

    callAPIWithETag.mockImplementation(async (url: string) => {
      if (url === "/api/version/check") return { update_available: true };
      if (url === "/api/version/current") return { version: "0.2.2" };
      if (url === "/api/version/clear-cache") return { message: "ok", success: true };
      return {};
    });

    const wrapper = createWrapper();
    const checkHook = renderHook(() => useVersionCheck(), { wrapper });
    const curHook = renderHook(() => useCurrentVersion(), { wrapper });
    const clearHook = renderHook(() => useClearVersionCache(), { wrapper });

    await waitFor(() => {
      expect(checkHook.result.current.isSuccess).toBe(true);
      expect(curHook.result.current.isSuccess).toBe(true);
    });

    await act(async () => {
      await clearHook.result.current.mutateAsync();
    });
    expect(callAPIWithETag).toHaveBeenCalledWith("/api/version/clear-cache", { method: "POST" });
  });
});
