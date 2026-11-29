import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

import { ollamaService } from "@/services/ollamaService";

describe("ollamaService", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("discovers models, checks health, validates instance, and analyzes embedding routes", async () => {
    callAPIWithETag.mockResolvedValueOnce({ models: ["llama3"] });
    const discovered = await ollamaService.discoverModels({
      instanceUrls: ["http://localhost:11434"],
      includeCapabilities: true,
    });
    expect(discovered).toEqual({ models: ["llama3"] });

    await expect(ollamaService.discoverModels({ instanceUrls: [] })).rejects.toThrow("At least one instance URL");

    callAPIWithETag.mockResolvedValueOnce({ instance_status: {} });
    await ollamaService.checkInstanceHealth(["http://localhost:11434"], true);

    await expect(ollamaService.checkInstanceHealth([])).rejects.toThrow("At least one instance URL");

    callAPIWithETag.mockResolvedValueOnce({
      is_valid: true,
      capabilities: { chat_models: ["llama3"], embedding_models: ["nomic-embed-text"] },
    });
    await ollamaService.validateInstance({ instanceUrl: "http://localhost:11434", instanceType: "both" });

    callAPIWithETag.mockResolvedValueOnce({ dimensions: 768 });
    const route = await ollamaService.analyzeEmbeddingRoute({
      modelName: "nomic-embed-text",
      instanceUrl: "http://localhost:11434",
    });
    expect(route.dimensions).toBe(768);

    callAPIWithETag.mockResolvedValueOnce({ routes: [] });
    await ollamaService.getEmbeddingRoutes(["http://localhost:11434"], true);

    callAPIWithETag.mockResolvedValueOnce({ message: "cleared" });
    expect(await ollamaService.clearCaches()).toEqual({ message: "cleared" });
  });

  it("formats network and timeout errors cleanly", async () => {
    callAPIWithETag.mockRejectedValueOnce(new Error("Failed to fetch"));
    await expect(ollamaService.clearCaches()).rejects.toThrow("Network error while cache clearing");

    callAPIWithETag.mockRejectedValueOnce(new Error("AbortError: timeout"));
    await expect(ollamaService.clearCaches()).rejects.toThrow("Timeout error while cache clearing");
  });

  it("testConnection retries with backoff and returns final status", async () => {
    callAPIWithETag
      .mockRejectedValueOnce(new Error("refused"))
      .mockResolvedValueOnce({
        instance_status: {
          "http://localhost:11434": { is_healthy: true, response_time_ms: 12 },
        },
      });

    const promise = ollamaService.testConnection("http://localhost:11434", 2);
    await vi.advanceTimersByTimeAsync(1000);
    const res = await promise;
    expect(res).toEqual({ isHealthy: true, responseTime: 12, error: undefined });

    callAPIWithETag.mockRejectedValue(new Error("down"));
    const failPromise = ollamaService.testConnection("http://localhost:11434", 2);
    await vi.advanceTimersByTimeAsync(1000);
    const failRes = await failPromise;
    expect(failRes.isHealthy).toBe(false);
    expect(failRes.error).toContain("down");
  });

  it("getModelCapabilities combines validateInstance and analyzeEmbeddingRoute", async () => {
    callAPIWithETag
      .mockResolvedValueOnce({
        capabilities: { chat_models: ["llama3"], embedding_models: ["nomic"] },
      })
      .mockResolvedValueOnce({ dimensions: 768 });

    const caps = await ollamaService.getModelCapabilities("nomic", "http://localhost:11434");
    expect(caps).toEqual({
      supports_chat: false,
      supports_embedding: true,
      embedding_dimensions: 768,
    });

    callAPIWithETag.mockRejectedValueOnce(new Error("unreachable"));
    const errCaps = await ollamaService.getModelCapabilities("nomic", "http://localhost:11434");
    expect(errCaps.supports_chat).toBe(false);
    expect(errCaps.error).toContain("unreachable");
  });
});
