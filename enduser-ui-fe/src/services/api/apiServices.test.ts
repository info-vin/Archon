import { beforeEach, describe, expect, it, vi } from "vitest";

const { callAPI, signInWithPassword, signOut, getSession, maybeSingle } = vi.hoisted(() => ({
  callAPI: vi.fn(),
  signInWithPassword: vi.fn(),
  signOut: vi.fn(),
  getSession: vi.fn(),
  maybeSingle: vi.fn(),
}));

vi.mock("./apiClient", () => ({
  callAPI,
}));

vi.mock("./client", () => ({
  supabase: {
    auth: {
      signInWithPassword,
      signOut,
      getSession,
    },
    from: () => ({
      select: () => ({
        eq: () => ({
          maybeSingle,
        }),
      }),
    }),
  },
}));

import { authApi } from "./auth";
import { getHeaders, handleResponse, userState } from "./base";
import { statsApi } from "./stats";
import { tasksApi } from "./tasks";

describe("api/base", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    userState.cache = null;
    localStorage.clear();
  });

  it("getHeaders attaches X-User-Role and Bearer token when available", async () => {
    userState.cache = { id: "u1", name: "Bob", role: "admin" } as any;
    getSession.mockResolvedValueOnce({
      data: { session: { access_token: "tok-123" } },
      error: null,
    });

    const headers = await getHeaders({ "X-Custom": "1" });
    expect(headers["Content-Type"]).toBe("application/json");
    expect(headers["X-User-Role"]).toBe("admin");
    expect(headers["Authorization"]).toBe("Bearer tok-123");
    expect(headers["X-Custom"]).toBe("1");
  });

  it("handleResponse parses JSON, text, and throws descriptive errors", async () => {
    const jsonRes = new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
    expect(await handleResponse(jsonRes, "ctx")).toEqual({ ok: true });

    const textRes = new Response("plain", {
      status: 200,
      headers: { "content-type": "text/plain" },
    });
    expect(await handleResponse(textRes, "ctx")).toBe("plain");

    const errJsonRes = new Response(JSON.stringify({ detail: "Bad input" }), {
      status: 400,
      headers: { "content-type": "application/json" },
    });
    await expect(handleResponse(errJsonRes, "ctx")).rejects.toThrow("Bad input");

    const errHtmlRes = new Response("<html>502</html>", {
      status: 502,
      headers: { "content-type": "text/html" },
    });
    await expect(handleResponse(errHtmlRes, "ctx")).rejects.toThrow("Backend error (502)");
  });
});

describe("api/tasks", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("handles task and project CRUD operations", async () => {
    callAPI.mockResolvedValueOnce([{ id: "t1" }]);
    expect(await tasksApi.getTasks(true, true, "u1", 20, true)).toEqual([{ id: "t1" }]);
    expect(callAPI).toHaveBeenCalledWith(
      "/api/tasks?include_closed=true&include_unassigned=true&per_page=20&assignee_id=u1&exclude_large_fields=true",
    );

    callAPI.mockResolvedValueOnce({ tasks: [{ id: "t2" }] });
    expect(await tasksApi.getTasks()).toEqual([{ id: "t2" }]);

    callAPI.mockResolvedValueOnce({ task: { id: "t1" } });
    expect(await tasksApi.getTask("t1")).toEqual({ id: "t1" });

    callAPI.mockResolvedValueOnce(undefined);
    await tasksApi.deleteTask("t1");

    callAPI.mockResolvedValueOnce({ projects: [{ id: "p1" }] });
    expect(await tasksApi.getProjects()).toEqual([{ id: "p1" }]);

    callAPI.mockResolvedValueOnce({ project: { id: "p2" } });
    expect(await tasksApi.createProject({ title: "P2" } as any)).toEqual({ project: { id: "p2" } });

    callAPI.mockResolvedValueOnce({ id: "t3" });
    await tasksApi.createTask({ title: "T3", assigneeId: "emp-1" } as any);
    expect(callAPI).toHaveBeenLastCalledWith(
      "/api/tasks",
      expect.objectContaining({
        method: "POST",
        body: expect.stringContaining('"assignee_id":"emp-1"'),
      }),
    );

    callAPI.mockResolvedValueOnce({ id: "t3", status: "done" });
    await tasksApi.updateTask("t3", { status: "done", assigneeId: "emp-2" } as any);

    callAPI.mockResolvedValueOnce({ refined_description: "Better" });
    expect(await tasksApi.refineTaskDescription("T", "D")).toBe("Better");

    callAPI.mockResolvedValueOnce({ dispatched: true });
    await tasksApi.generateTaskFromAlert("a1", "u1");
    expect(callAPI).toHaveBeenCalledWith("/api/tasks/generate-from-alert", {
      method: "POST",
      body: JSON.stringify({ alert_id: "a1", assignee_id: "u1" }),
    });
    await tasksApi.getPendingChanges();
    await tasksApi.approveChange("c1");
    await tasksApi.rejectChange("c1");
    await tasksApi.approvePromptChange("v1");
  });
});

describe("api/stats", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("calls all stats and marketing endpoints and normalizes approvals", async () => {
    callAPI.mockResolvedValue([]);
    await statsApi.getAgentXPStats();
    await statsApi.getTaskDistribution();
    await statsApi.getAiUsage();
    await statsApi.getSystemOverview();
    await statsApi.getMemberPerformance();
    await statsApi.getTokenUsageDetails(14);
    await statsApi.getRecentTokenUsage(10);
    await statsApi.getHealthTrend();
    await statsApi.getCommanderTrends();
    await statsApi.getForceReadiness();
    await statsApi.getCollabSynergy();
    await statsApi.getSlaReliability();
    await statsApi.getEthicsAuditQueue();
    await statsApi.getKnowledgeRoi();
    await statsApi.getBusinessRisks();
    await statsApi.getMarketingTrends();
    await statsApi.getMarketStats();
    await statsApi.getMarketingIntelligence();
    await statsApi.getConsolidatedNexusState();
    await statsApi.processApproval("blog", "b1", "approve", "LGTM");
    await statsApi.generateRejectReason("lead", "l1");

    callAPI.mockResolvedValueOnce([
      { id: "1", type: "blog" },
      { id: "2", category: "lead" },
    ]);
    const approvals = await statsApi.getPendingApprovals();
    expect(approvals.blogs).toHaveLength(1);
    expect(approvals.leads).toHaveLength(1);
  });
});

describe("api/auth", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    userState.cache = null;
    localStorage.clear();
  });

  it("logs in, caches profile, creates admin user, and logs out", async () => {
    signInWithPassword.mockResolvedValueOnce({
      data: { user: { id: "u1" }, session: { access_token: "jwt-abc" } },
      error: null,
    });
    getSession.mockResolvedValueOnce({
      data: { session: { user: { id: "u1" } } },
      error: null,
    });
    maybeSingle.mockResolvedValueOnce({
      data: { id: "u1", name: "Charlie", role: "manager" },
      error: null,
    });

    const user = await authApi.login({ email: "c@archon.ai", password: "pw" });
    expect(user?.name).toBe("Charlie");
    expect(localStorage.getItem("archon_token")).toBe("jwt-abc");
    expect(userState.cache?.id).toBe("u1");

    // Second getCurrentUser hits cache
    expect(await authApi.getCurrentUser()).toEqual(user);

    callAPI.mockResolvedValueOnce({ profile: { id: "u2", name: "New" } });
    expect(await authApi.adminCreateUser({ email: "n@archon.ai" } as any)).toEqual({ id: "u2", name: "New" });

    signOut.mockResolvedValueOnce({ error: null });
    await authApi.logout();
    expect(userState.cache).toBeNull();
  });

  it("throws on login error", async () => {
    signInWithPassword.mockResolvedValueOnce({
      data: { user: null, session: null },
      error: { message: "Invalid credentials" },
    });
    await expect(authApi.login({ email: "bad@archon.ai", password: "x" })).rejects.toThrow("Invalid credentials");
  });
});
