import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag, checkHealth } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
  checkHealth: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

vi.mock("@/services/serverHealthService", () => ({
  serverHealthService: { checkHealth },
}));

import { agentChatService } from "@/services/agentChatService";

describe("agentChatService", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    agentChatService.cleanup();
  });

  afterEach(() => {
    agentChatService.cleanup();
    vi.useRealTimers();
  });

  it("validates, creates, sends, fetches history, and deletes sessions", async () => {
    callAPIWithETag.mockResolvedValueOnce({ ok: true });
    expect(await agentChatService.validateSession("s1")).toBe(true);

    callAPIWithETag.mockRejectedValueOnce(new Error("not found"));
    expect(await agentChatService.validateSession("bad")).toBe(false);

    callAPIWithETag.mockResolvedValueOnce({ session_id: "s1", agent_type: "rag" });
    const session = await agentChatService.createSession("rag", "p1");
    expect(session.session_id).toBe("s1");

    callAPIWithETag.mockRejectedValueOnce(new Error("HTTP 404"));
    await expect(agentChatService.createSession("rag")).rejects.toThrow("not available");

    callAPIWithETag.mockResolvedValueOnce({ id: "m1", content: "hi" });
    const msg = await agentChatService.sendMessage("s1", { message: "hello" });
    expect(msg.id).toBe("m1");

    callAPIWithETag.mockResolvedValueOnce([{ id: "m1", content: "hi" }]);
    const hist = await agentChatService.getChatHistory("s1");
    expect(hist).toHaveLength(1);

    callAPIWithETag.mockResolvedValueOnce({});
    await agentChatService.deleteSession("s1");
    expect(callAPIWithETag).toHaveBeenLastCalledWith("/agent-chat/sessions/s1", { method: "DELETE" });
  });

  it("streams messages via polling and stops on 404 or stopStreaming", async () => {
    const onMessage = vi.fn();
    const onError = vi.fn();

    await agentChatService.streamMessages("s1", onMessage, onError);

    callAPIWithETag.mockResolvedValueOnce([{ id: "m1", content: "hello" }]);
    await vi.advanceTimersByTimeAsync(1000);
    expect(onMessage).toHaveBeenCalledWith({ id: "m1", content: "hello" });

    // Next poll hits 404 -> stops polling and calls onError
    callAPIWithETag.mockRejectedValueOnce(new Error("404 Not Found"));
    await vi.advanceTimersByTimeAsync(1000);
    expect(onError).toHaveBeenCalledWith(expect.objectContaining({ message: "Agent chat service is not available" }));

    agentChatService.stopStreaming("s1");
  });

  it("checks getServerStatus via serverHealthService and chat status endpoint", async () => {
    checkHealth.mockResolvedValueOnce(false);
    expect(await agentChatService.getServerStatus()).toBe("offline");
    expect(agentChatService.status).toBe("offline");

    checkHealth.mockResolvedValueOnce(true);
    callAPIWithETag.mockResolvedValueOnce({ ok: true });
    expect(await agentChatService.getServerStatus()).toBe("online");
    expect(agentChatService.status).toBe("online");
  });
});
