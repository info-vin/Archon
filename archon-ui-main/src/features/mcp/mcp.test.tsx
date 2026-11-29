import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

vi.mock("@/features/shared/hooks", () => ({
  useSmartPolling: (interval: number) => ({ refetchInterval: interval }),
}));

import { mcpKeys, useMcpClients, useMcpConfig, useMcpSessionInfo, useMcpStatus } from "./hooks/useMcpQueries";
import { mcpApi } from "./services/mcpApi";

const createWrapper = () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
};

describe("mcpApi", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("fetches status, config, sessions, and clients", async () => {
    callAPIWithETag
      .mockResolvedValueOnce({ status: "running", port: 8051 })
      .mockResolvedValueOnce({ host: "0.0.0.0", port: 8051 })
      .mockResolvedValueOnce({ active_sessions: 2 })
      .mockResolvedValueOnce({ clients: [{ id: "c1", name: "Cursor" }] });

    expect(await mcpApi.getStatus()).toEqual({ status: "running", port: 8051 });
    expect(await mcpApi.getConfig()).toEqual({ host: "0.0.0.0", port: 8051 });
    expect(await mcpApi.getSessionInfo()).toEqual({ active_sessions: 2 });
    expect(await mcpApi.getClients()).toEqual([{ id: "c1", name: "Cursor" }]);

    callAPIWithETag.mockResolvedValueOnce({});
    expect(await mcpApi.getClients()).toEqual([]);
  });

  it("rethrows errors from API calls", async () => {
    callAPIWithETag.mockRejectedValue(new Error("MCP offline"));
    await expect(mcpApi.getStatus()).rejects.toThrow("MCP offline");
    await expect(mcpApi.getConfig()).rejects.toThrow("MCP offline");
    await expect(mcpApi.getSessionInfo()).rejects.toThrow("MCP offline");
    await expect(mcpApi.getClients()).rejects.toThrow("MCP offline");
  });
});

describe("useMcpQueries", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("exposes consistent query keys", () => {
    expect(mcpKeys.status()).toEqual(["mcp", "status"]);
    expect(mcpKeys.config()).toEqual(["mcp", "config"]);
    expect(mcpKeys.sessions()).toEqual(["mcp", "sessions"]);
    expect(mcpKeys.clients()).toEqual(["mcp", "clients"]);
  });

  it("queries status, config, clients, and sessions via hooks", async () => {
    callAPIWithETag.mockImplementation(async (url: string) => {
      if (url === "/api/mcp/status") return { status: "running" };
      if (url === "/api/mcp/config") return { port: 8051 };
      if (url === "/api/mcp/clients") return { clients: [{ id: "1" }] };
      if (url === "/api/mcp/sessions") return { active_sessions: 3 };
      return {};
    });

    const wrapper = createWrapper();
    const statusHook = renderHook(() => useMcpStatus(), { wrapper });
    const configHook = renderHook(() => useMcpConfig(), { wrapper });
    const clientsHook = renderHook(() => useMcpClients(), { wrapper });
    const sessionsHook = renderHook(() => useMcpSessionInfo(), { wrapper });

    await waitFor(() => {
      expect(statusHook.result.current.isSuccess).toBe(true);
      expect(configHook.result.current.isSuccess).toBe(true);
      expect(clientsHook.result.current.isSuccess).toBe(true);
      expect(sessionsHook.result.current.isSuccess).toBe(true);
    });

    expect(statusHook.result.current.data).toEqual({ status: "running" });
    expect(configHook.result.current.data).toEqual({ port: 8051 });
    expect(clientsHook.result.current.data).toEqual([{ id: "1" }]);
    expect(sessionsHook.result.current.data).toEqual({ active_sessions: 3 });
  });
});
