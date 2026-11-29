import { beforeEach, describe, expect, it, vi } from "vitest";

const { callAPIWithETag } = vi.hoisted(() => ({
  callAPIWithETag: vi.fn(),
}));

vi.mock("@/features/shared/api/apiClient", () => ({
  callAPIWithETag,
}));

import { bugReportService } from "@/services/bugReportService";

describe("bugReportService", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("collects bug context with version and settled health checks", async () => {
    callAPIWithETag
      .mockResolvedValueOnce({ version: "1.2.3" }) // /version/current
      .mockResolvedValueOnce({ status: "ok" }) // /health
      .mockRejectedValueOnce(new Error("mcp down")) // /mcp/health
      .mockResolvedValueOnce({ status: "ok" }); // /agents/health

    const err = new Error("Boom");
    const ctx = await bugReportService.collectBugContext(err);

    expect(ctx.error.message).toBe("Boom");
    expect(ctx.app.version).toBe("1.2.3");
    expect(ctx.services).toEqual({ server: true, mcp: false, agents: true });
  });

  it("falls back to default version when version endpoint fails", async () => {
    callAPIWithETag.mockRejectedValue(new Error("network"));
    const ctx = await bugReportService.collectBugContext();
    expect(ctx.error.message).toBe("Manual bug report");
    expect(ctx.app.version).toBe("v0.2.0");
    expect(ctx.services).toEqual({ server: false, mcp: false, agents: false });
  });

  it("submits bug report and handles success and failure", async () => {
    const payload = {
      title: "Bug",
      description: "Desc",
      stepsToReproduce: "1",
      expectedBehavior: "ok",
      actualBehavior: "fail",
      severity: "high" as const,
      component: "UI",
      context: {
        error: { message: "err", name: "Error" },
        app: { version: "v0.2.0", url: "http://localhost", timestamp: "2026-01-01" },
        system: { platform: "mac", userAgent: "vitest" },
        services: { server: true, mcp: true, agents: true },
        logs: [],
      },
    };

    callAPIWithETag.mockResolvedValueOnce({ success: true, issue_url: "https://github.com/issue/1" });
    const okRes = await bugReportService.submitBugReport(payload);
    expect(okRes).toEqual({ success: true, issueUrl: "https://github.com/issue/1" });

    callAPIWithETag.mockRejectedValueOnce(new Error("forbidden"));
    const errRes = await bugReportService.submitBugReport(payload);
    expect(errRes).toEqual({ success: false, error: "forbidden" });

    const formatted = bugReportService.formatReportForClipboard(payload);
    expect(formatted).toContain("# 🐛 Bug Report");
    expect(formatted).toContain("**Severity:** high");
  });
});
