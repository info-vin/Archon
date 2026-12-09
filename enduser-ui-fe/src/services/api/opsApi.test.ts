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
    await opsApi.searchJobs("react dev");
    expect(callAPI).toHaveBeenCalledWith("/api/marketing/jobs?keyword=react%20dev");

    await opsApi.generatePitch("Eng", "Acme", "Build");
    await opsApi.getManagerAlerts();
    await opsApi.getAlerts();
    await opsApi.dispatchAlertTask("a1", "u1");
    await opsApi.getEthicsEvents();
    await opsApi.triggerClockworkJob("j1");
    await opsApi.triggerSentinel();
    await opsApi.getLeads();
    await opsApi.createLead({ company: "Acme" });
    await opsApi.updateLead("l1", { status: "qualified" });
    await opsApi.promoteLead("l1", { notes: "ok" });
    await opsApi.resetLeads();

    callAPI.mockResolvedValueOnce({ blogs: [{ id: "b1" }] });
    expect(await opsApi.getBlogPosts()).toEqual([{ id: "b1" }]);
    callAPI.mockResolvedValueOnce([{ id: "b2" }]);
    expect(await opsApi.getBlogPosts()).toEqual([{ id: "b2" }]);

    callAPI.mockResolvedValue({});
    await opsApi.getBlogPost("b1");
    await opsApi.createBlogPost({ title: "T", content: "C" } as any);
    await opsApi.updateBlogPost("b1", { title: "T2" });
    await opsApi.deleteBlogPost("b1");
    await opsApi.draftBlogPost({ topic: "AI" });
    await opsApi.draftFromLeads(["l1"]);
    await opsApi.submitBlogPost("b1");
    expect(callAPI).toHaveBeenCalledWith("/api/marketing/blog/b1/submit", { method: "POST" });
    await opsApi.updateBlogPostStatus("b1", "published");
    await opsApi.getContentSources();
    await opsApi.getContentContext("s1", "blog");
    await opsApi.generateLogo("Tech");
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
    await opsApi.clockIn({ status: "office" });
    await opsApi.clockOut();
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
    await opsApi.getFallbackStatus();
  });

  it("seedKnowledgeBase resolves with empty summary", async () => {
    vi.useFakeTimers();
    const p = opsApi.seedKnowledgeBase();
    await vi.advanceTimersByTimeAsync(500);
    expect(await p).toEqual({ indexed_count: 0, total_files: 0 });
    vi.useRealTimers();
  });
});
