import { beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

import { credentialsService } from "@/services/credentialsService";

describe("credentialsService", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    if (typeof localStorage !== "undefined" && typeof localStorage.clear === "function") {
      localStorage.clear();
    }
  });

  it("fetches all credentials, by category, single credential, and status check", async () => {
    callAPIWithETag.mockResolvedValueOnce([{ key: "K1", is_encrypted: false, category: "api_keys" }]);
    expect(await credentialsService.getAllCredentials()).toHaveLength(1);

    callAPIWithETag.mockResolvedValueOnce({
      credentials: {
        OPENAI_API_KEY: { value: "sk-***", is_encrypted: true, description: "OpenAI" },
        RAW_KEY: "plain",
      },
    });
    const byCat = await credentialsService.getCredentialsByCategory("api_keys");
    expect(byCat).toHaveLength(2);
    expect(byCat[0]).toMatchObject({ key: "OPENAI_API_KEY", is_encrypted: true });
    expect(byCat[1]).toMatchObject({ key: "RAW_KEY", value: "plain" });

    callAPIWithETag.mockRejectedValueOnce(new Error("404 Not Found"));
    expect(await credentialsService.getCredential("MISSING")).toEqual({ key: "MISSING", value: undefined });

    callAPIWithETag.mockResolvedValueOnce({ K1: true });
    expect(await credentialsService.checkCredentialStatus(["K1"])).toEqual({ K1: true });
  });

  it("parses and updates RAG and Code Extraction settings", async () => {
    callAPIWithETag
      .mockResolvedValueOnce({
        credentials: {
          USE_HYBRID_SEARCH: { value: "false" },
          CRAWL_BATCH_SIZE: { value: "25" },
          CRAWL_DELAY_BEFORE_HTML: { value: "1.5" },
          MODEL_CHOICE: { value: "gemini-3.6-flash" },
        },
      })
      .mockResolvedValueOnce({
        credentials: {
          HF_TOKEN: { value: "hf_123" },
        },
      });

    const rag = await credentialsService.getRagSettings();
    expect(rag.USE_HYBRID_SEARCH).toBe(false);
    expect(rag.CRAWL_BATCH_SIZE).toBe(25);
    expect(rag.CRAWL_DELAY_BEFORE_HTML).toBe(1.5);
    expect(rag.MODEL_CHOICE).toBe("gemini-3.6-flash");
    expect(rag.HF_TOKEN).toBe("hf_123");

    callAPIWithETag.mockResolvedValue({});
    await credentialsService.updateRagSettings(rag);
    expect(callAPIWithETag).toHaveBeenCalledWith(
      "/credentials/HF_TOKEN",
      expect.objectContaining({ method: "PUT" }),
    );

    callAPIWithETag.mockResolvedValueOnce({
      credentials: {
        MIN_CODE_BLOCK_LENGTH: { value: "300" },
        MAX_PROSE_RATIO: { value: "0.2" },
        ENABLE_CODE_SUMMARIES: { value: "false" },
      },
    });
    const codeSettings = await credentialsService.getCodeExtractionSettings();
    expect(codeSettings.MIN_CODE_BLOCK_LENGTH).toBe(300);
    expect(codeSettings.MAX_PROSE_RATIO).toBe(0.2);
    expect(codeSettings.ENABLE_CODE_SUMMARIES).toBe(false);

    callAPIWithETag.mockResolvedValue({});
    await credentialsService.updateCodeExtractionSettings(codeSettings);
  });

  it("manages Ollama instances and CRUD notifications", async () => {
    const dispatchSpy = vi.spyOn(window, "dispatchEvent");
    callAPIWithETag.mockResolvedValueOnce({
      credentials: {
        ollama_instance_1_name: { value: "Local" },
        ollama_instance_1_baseUrl: { value: "http://localhost:11434" },
        ollama_instance_1_isEnabled: { value: "true" },
        ollama_instance_1_isPrimary: { value: "true" },
        ollama_instance_1_loadBalancingWeight: { value: "100" },
      },
    });

    const instances = await credentialsService.getOllamaInstances();
    expect(instances).toHaveLength(1);
    expect(instances[0]).toMatchObject({ id: "1", name: "Local", isEnabled: true, loadBalancingWeight: 100 });

    callAPIWithETag.mockResolvedValue({});
    await credentialsService.createCredential({ key: "X", value: "1", is_encrypted: false, category: "test" });
    await credentialsService.deleteCredential("X");
    expect(dispatchSpy).toHaveBeenCalled();

    // Test add/update/remove Ollama instance
    callAPIWithETag.mockResolvedValue([]);
    await credentialsService.addOllamaInstance({
      id: "2",
      name: "Remote",
      baseUrl: "http://remote:11434",
      isEnabled: true,
      isPrimary: false,
    });
  });
});
