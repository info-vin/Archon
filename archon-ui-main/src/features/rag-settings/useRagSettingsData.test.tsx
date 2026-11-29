import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { showToast, mockOllama, mockAuth } = vi.hoisted(() => ({
  showToast: vi.fn(),
  mockOllama: {
    ollamaManualConfirmed: false,
    ollamaServerStatus: "online",
    llmStatus: { online: false },
    embeddingStatus: { online: false },
    setLLMStatus: vi.fn(),
    setEmbeddingStatus: vi.fn(),
    manualTestConnection: vi.fn(),
    fetchOllamaMetrics: vi.fn(),
  },
  mockAuth: {
    apiCredentials: { OPENAI_API_KEY: true, GOOGLE_API_KEY: false } as Record<string, boolean>,
    providerConnectionStatus: {
      openai: { connected: true, checking: false },
    } as Record<string, { connected: boolean; checking: boolean }>,
    reloadApiCredentials: vi.fn(),
    testProviderConnection: vi.fn(),
    hasLoadedCredentialsRef: { current: true },
  },
}));

vi.mock("@/features/shared/hooks/useToast", () => ({
  useToast: () => ({ showToast }),
}));

vi.mock("./hooks/useOllamaLogic", () => ({
  useOllamaLogic: () => mockOllama,
}));

vi.mock("./hooks/useProviderAuth", () => ({
  useProviderAuth: () => mockAuth,
}));

import { useRagSettingsData } from "./hooks/useRagSettingsData";
import type { RagSettingsType } from "./types";

describe("useRagSettingsData", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockOllama.ollamaManualConfirmed = false;
    mockOllama.ollamaServerStatus = "online";
    mockOllama.llmStatus = { online: false };
    mockOllama.embeddingStatus = { online: false };
  });

  it("computes provider status, alerts, and config-driven field definitions", () => {
    const setRagSettings = vi.fn();
    const initialSettings = {
      LLM_PROVIDER: "openai",
      EMBEDDING_PROVIDER: "google",
      MODEL_CHOICE: "gpt-4o",
      EMBEDDING_MODEL: "gemini-embedding-001",
      LLM_BASE_URL: "http://localhost:11434",
      OLLAMA_EMBEDDING_URL: "http://localhost:11434",
    } as RagSettingsType;

    const { result } = renderHook(() => useRagSettingsData(initialSettings, setRagSettings));

    expect(result.current.getProviderStatus("openai")).toBe("configured");
    expect(result.current.getProviderStatus("google")).toBe("missing");
    expect(result.current.getProviderStatus("ollama")).toBe("partial");
    expect(result.current.shouldShowProviderAlert).toBe(false);

    // Switch activeSelection to embedding (google -> missing key alert)
    act(() => {
      result.current.setActiveSelection("embedding");
    });
    expect(result.current.shouldShowProviderAlert).toBe(true);
    expect(result.current.providerAlertMessage).toContain("API key not configured");

    expect(result.current.crawlingSettingsFields.length).toBeGreaterThan(0);
    expect(result.current.storageSettingsFields.length).toBeGreaterThan(0);
    expect(result.current.coreModelFields.length).toBe(4);
    expect(result.current.fallbackSettingsFields.length).toBe(2);
    expect(typeof result.current.getDisplayedChatModel("openai")).toBe("string");
    expect(typeof result.current.getDisplayedEmbeddingModel("google")).toBe("string");
  });

  it("shows offline and partial Ollama alerts appropriately", () => {
    const setRagSettings = vi.fn();
    const ollamaSettings = {
      LLM_PROVIDER: "ollama",
      EMBEDDING_PROVIDER: "ollama",
    } as RagSettingsType;

    mockOllama.ollamaServerStatus = "offline";
    const { result, rerender } = renderHook(() => useRagSettingsData(ollamaSettings, setRagSettings));
    expect(result.current.providerAlertMessage).toBe("Local Ollama service is not running.");

    mockOllama.ollamaServerStatus = "online";
    rerender();
    expect(result.current.providerAlertMessage).toBe(
      "Detected local Ollama. Test connection to confirm models.",
    );

    mockOllama.ollamaManualConfirmed = true;
    rerender();
    expect(result.current.getProviderStatus("ollama")).toBe("configured");
    expect(result.current.shouldShowProviderAlert).toBe(false);
  });
});
