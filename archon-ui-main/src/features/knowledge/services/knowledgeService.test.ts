import { beforeEach, describe, expect, it, vi } from "vitest";
import { callAPIWithETag } from "../../shared/api/apiClient";
import { knowledgeService } from "./knowledgeService";

vi.mock("../../shared/api/apiClient", () => ({
  callAPIWithETag: vi.fn(),
}));

const mockCall = vi.mocked(callAPIWithETag);

describe("knowledgeService (G10 response contract)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("unwraps { item } when source_id matches", async () => {
    mockCall.mockResolvedValueOnce({ item: { source_id: "src-a", title: "Doc A", metadata: { tags: ["t1"] } } });
    const item = await knowledgeService.getKnowledgeItem("src-a");
    expect(item.source_id).toBe("src-a");
    expect(item.title).toBe("Doc A");
  });

  it("rejects missing item or mismatched source_id on GET", async () => {
    mockCall.mockResolvedValueOnce({ item: undefined });
    await expect(knowledgeService.getKnowledgeItem("src-a")).rejects.toThrow(/missing source_id/i);

    mockCall.mockResolvedValueOnce({ item: { source_id: "src-b", title: "Wrong" } });
    await expect(knowledgeService.getKnowledgeItem("src-a")).rejects.toThrow(/source_id mismatch/i);
  });

  it("refreshes requested source_id after PUT receipt matches", async () => {
    mockCall
      .mockResolvedValueOnce({ message: "Updated", source_id: "src-a" })
      .mockResolvedValueOnce({ item: { source_id: "src-a", title: "Doc A Updated", metadata: {} } });
    const updated = await knowledgeService.updateKnowledgeItem("src-a", { title: "Doc A Updated" });
    expect(updated.source_id).toBe("src-a");
    expect(updated.title).toBe("Doc A Updated");
    expect(mockCall).toHaveBeenCalledTimes(2);
    expect(mockCall).toHaveBeenNthCalledWith(2, "/api/knowledge-items/src-a");
  });

  it("rejects PUT receipt missing source_id or returning another source_id without fetching B", async () => {
    mockCall.mockResolvedValueOnce({ message: "Updated" });
    await expect(knowledgeService.updateKnowledgeItem("src-a", { title: "X" })).rejects.toThrow(/missing source_id/i);
    expect(mockCall).toHaveBeenCalledTimes(1);

    mockCall.mockReset();
    mockCall.mockResolvedValueOnce({ message: "Updated", source_id: "src-b" });
    await expect(knowledgeService.updateKnowledgeItem("src-a", { title: "X" })).rejects.toThrow(/source_id mismatch/i);
    expect(mockCall).toHaveBeenCalledTimes(1);
  });
});
