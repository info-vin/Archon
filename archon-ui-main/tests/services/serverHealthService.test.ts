import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag, getCredential, createCredential } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
  getCredential: vi.fn(),
  createCredential: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

vi.mock("@/services/credentialsService", () => ({
  credentialsService: {
    getCredential,
    createCredential,
  },
}));

import { serverHealthService } from "@/services/serverHealthService";

describe("serverHealthService", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    getCredential.mockResolvedValue({ value: "true" });
    serverHealthService.stopMonitoring();
    serverHealthService.handleConnectionReconnect();
  });

  afterEach(() => {
    serverHealthService.stopMonitoring();
    vi.useRealTimers();
  });

  it("checkHealth returns true for healthy/online/initializing and false on error", async () => {
    callAPIWithETag.mockResolvedValueOnce({ status: "healthy" });
    expect(await serverHealthService.checkHealth()).toBe(true);

    callAPIWithETag.mockResolvedValueOnce({ status: "initializing" });
    expect(await serverHealthService.checkHealth()).toBe(true);

    callAPIWithETag.mockResolvedValueOnce({ status: "down" });
    expect(await serverHealthService.checkHealth()).toBe(false);

    callAPIWithETag.mockRejectedValueOnce(new Error("timeout"));
    expect(await serverHealthService.checkHealth()).toBe(false);
  });

  it("triggers onDisconnected after missed checks and onReconnected when healthy", async () => {
    const onDisconnected = vi.fn();
    const onReconnected = vi.fn();

    callAPIWithETag.mockResolvedValue({ status: "healthy" });
    serverHealthService.startMonitoring({ onDisconnected, onReconnected });
    await vi.advanceTimersByTimeAsync(0);

    // Fail 2 consecutive checks (30s each)
    callAPIWithETag.mockRejectedValue(new Error("down"));
    await vi.advanceTimersByTimeAsync(30000);
    expect(onDisconnected).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(30000);
    expect(onDisconnected).toHaveBeenCalledTimes(1);
    expect(serverHealthService.isServerConnected()).toBe(false);

    // Recover on next check
    callAPIWithETag.mockResolvedValue({ status: "healthy" });
    await vi.advanceTimersByTimeAsync(30000);
    expect(onReconnected).toHaveBeenCalledTimes(1);
    expect(serverHealthService.isServerConnected()).toBe(true);
  });

  it("supports immediate disconnect and settings update", async () => {
    const onDisconnected = vi.fn();
    callAPIWithETag.mockResolvedValue({ status: "healthy" });
    serverHealthService.startMonitoring({ onDisconnected, onReconnected: vi.fn() });

    serverHealthService.handleImmediateDisconnect();
    expect(serverHealthService.isServerConnected()).toBe(false);
    expect(onDisconnected).toHaveBeenCalledTimes(1);

    await serverHealthService.updateSettings({ enabled: false });
    expect(createCredential).toHaveBeenCalledWith(
      expect.objectContaining({ key: "DISCONNECT_SCREEN_ENABLED", value: "false" }),
    );
    expect(serverHealthService.getSettings().enabled).toBe(false);

    // Re-enable for clean state
    await serverHealthService.updateSettings({ enabled: true });
  });
});
