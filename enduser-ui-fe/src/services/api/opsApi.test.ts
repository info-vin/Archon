import { beforeEach, describe, expect, it, vi } from "vitest";

const { callAPI } = vi.hoisted(() => ({
  callAPI: vi.fn(),
}));

vi.mock("./apiClient", () => ({
  callAPI,
}));

import { opsApi } from "./ops";

describe("api/ops", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("handles marketing, jobs, leads, and blogs endpoints", async () => {
    callAPI.mockResolvedValue([]);
    await opsApi.getManagerAlerts();
    await opsApi.getAlerts();
    await opsApi.dispatchAlertTask("a1", "u1");
    await opsApi.getEthicsEvents();
    await opsApi.triggerClockworkJob("j1");
    await opsApi.triggerSentinel();
    await opsApi.getLeads();
    expect(callAPI).toHaveBeenLastCalledWith("/api/marketing/leads", expect.any(Object));
    await opsApi.getLeads({ pipeline: true });
    expect(callAPI).toHaveBeenLastCalledWith("/api/marketing/leads?pipeline=true", expect.any(Object));
    await opsApi.createLead({ company: "Acme" });
    await opsApi.updateLead("l1", { status: "qualified" });

    callAPI.mockResolvedValueOnce({ blogs: [{ id: "b1" }] });
    expect(await opsApi.getBlogPosts()).toEqual([{ id: "b1" }]);
    callAPI.mockResolvedValueOnce([{ id: "b2" }]);
    expect(await opsApi.getBlogPosts()).toEqual([{ id: "b2" }]);

    callAPI.mockResolvedValue({});
    await opsApi.getBlogPost("b1");
    await opsApi.createBlogPost({ title: "T", content: "C" } as any);
    await opsApi.updateBlogPost("b1", { title: "T2" });
    await opsApi.deleteBlogPost("b1");
    await opsApi.updateBlogPostStatus("b1", "published");
    await opsApi.getContentSources();
    await opsApi.getContentContext("s1", "blog");
  });

  it("handles system, extraction, attendance, knowledge, and admin endpoints", async () => {
    callAPI.mockResolvedValue({});
    await opsApi.getSystemPrompts();
    await opsApi.updateSystemPrompt("p1", { content: "hi", description: "d" });
    await opsApi.getSystemSettings("rag");
    await opsApi.getSystemSettings();
    await opsApi.updateSystemSetting("k1", { value: "v1" });
    await opsApi.analyzeExtractionUrl("https://example.com");
    await opsApi.getExtractionSchemas();
    await opsApi.createExtractionSchema({ name: "S1" });
    await opsApi.deleteExtractionSchema("s1");
    await opsApi.runExtraction("https://example.com", "s1");
    await opsApi.getAiHealth();
    await opsApi.getVisitLogs("u1");
    await opsApi.getVisitLogs();
    await opsApi.createVisitLog(new FormData());
    await opsApi.getAttendanceStatus();
    await opsApi.uploadFile(new File(["data"], "a.txt"));

    callAPI.mockResolvedValueOnce({ items: [{ id: "k1" }] });
    expect(await opsApi.getKnowledgeItems()).toEqual([{ id: "k1" }]);

    callAPI.mockResolvedValueOnce({ targets: [{ id: "c1" }] });
    expect(await opsApi.getCrawlerTargets()).toEqual([{ id: "c1" }]);

    callAPI.mockResolvedValueOnce({ versions: [{ id: "v1" }] });
    expect(await opsApi.getDocumentVersions()).toEqual([{ id: "v1" }]);

    callAPI.mockResolvedValue({});
    await opsApi.searchKnowledgeItems("archon", 3);
    await opsApi.createCrawlerTarget({ url: "https://a.com" });
    await opsApi.deleteCrawlerTarget("c1");
    await opsApi.getConnectivityLogs();
    await opsApi.getConnectivityLogsByType("openai");
    await opsApi.diagnoseFile("src/main.py");
    await opsApi.crawlKnowledgeItem("https://a.com", "tech", ["rag"]);
    await opsApi.getPendingAgentApprovals();
    await opsApi.reviewAgentApproval("apr-1", "APPROVED", "looks good");
  });

  it("seedKnowledgeBase resolves with empty summary", async () => {
    vi.useFakeTimers();
    const p = opsApi.seedKnowledgeBase();
    await vi.advanceTimersByTimeAsync(500);
    expect(await p).toEqual({ indexed_count: 0, total_files: 0 });
    vi.useRealTimers();
  });
});
