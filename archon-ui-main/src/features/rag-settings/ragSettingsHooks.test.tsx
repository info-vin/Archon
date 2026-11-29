import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag, checkCredentialStatus } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
  checkCredentialStatus: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

vi.mock("@/services/credentialsService", () => ({
  credentialsService: { checkCredentialStatus },
}));

import { useOllamaModelFilter } from "./hooks/useOllamaModelFilter";
import { useProviderAuth } from "./hooks/useProviderAuth";
import type { ModelInfo } from "./types/ModelInterfaces";
import type { RagSettingsType } from "./types";

describe("useOllamaModelFilter", () => {
  const models: ModelInfo[] = [
    {
      name: "llama3.2",
      host: "http://host-a:11434",
      model_type: "chat",
      archon_compatibility: "partial",
      context_length: 8192,
    } as ModelInfo,
    {
      name: "qwen2.5",
      host: "http://host-a:11434",
      model_type: "chat",
      archon_compatibility: "full",
      context_length: 32768,
    } as ModelInfo,
    {
      name: "nomic-embed",
      host: "http://host-b:11434",
      model_type: "embedding",
      archon_compatibility: "full",
      context_length: 2048,
    } as ModelInfo,
  ];

  it("filters by modelType, instanceUrl, searchTerm, compatibility and sorts by compatibility then context", () => {
    const { result } = renderHook(() =>
      useOllamaModelFilter(models, "", "all", "context", "chat", "http://host-a:11434"),
    );
    expect(result.current.filteredModels.map((m) => m.name)).toEqual(["qwen2.5", "llama3.2"]);

    const searchRes = renderHook(() =>
      useOllamaModelFilter(models, "llama", "partial", "name", "chat", ""),
    );
    expect(searchRes.result.current.filteredModels.map((m) => m.name)).toEqual(["llama3.2"]);

    const embedRes = renderHook(() =>
      useOllamaModelFilter(models, "", "full", "name", "embedding", "http://host-b:11434"),
    );
    expect(embedRes.result.current.filteredModels.map((m) => m.name)).toEqual(["nomic-embed"]);
  });
});

describe("useProviderAuth", () => {
  const baseSettings = { LLM_PROVIDER: "google" } as RagSettingsType;

  beforeEach(() => {
    vi.clearAllMocks();
    checkCredentialStatus.mockResolvedValue({
      OPENAI_API_KEY: { has_value: true },
      GOOGLE_API_KEY: { has_value: false },
    });
    callAPIWithETag.mockResolvedValue({ ok: true, reason: "connected" });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("loads credentials, checks provider connections, and reacts to credentials-updated event", async () => {
    const { result } = renderHook(() => useProviderAuth(baseSettings));

    await waitFor(() => {
      expect(result.current.hasLoadedCredentialsRef.current).toBe(true);
      expect(result.current.apiCredentials.OPENAI_API_KEY).toBe(true);
      expect(result.current.apiCredentials.GOOGLE_API_KEY).toBe(false);
    });

    await waitFor(() => {
      expect(result.current.providerConnectionStatus.openai?.connected).toBe(true);
    });

    // Simulate failed provider test
    callAPIWithETag.mockRejectedValueOnce(new Error("timeout"));
    const ok = await act(async () => result.current.testProviderConnection("anthropic"));
    expect(ok).toBe(false);
    expect(result.current.providerConnectionStatus.anthropic?.connected).toBe(false);

    // Simulate external credential update event
    callAPIWithETag.mockResolvedValueOnce({ ok: true, reason: "connected" });
    act(() => {
      window.dispatchEvent(new CustomEvent("archon:credentials-updated", { detail: { keys: ["OPENAI_API_KEY"] } }));
    });
    expect(checkCredentialStatus).toHaveBeenCalled();
  });
});
