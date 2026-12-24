import { beforeEach, describe, expect, it, vi } from "vitest";
import { callAPIWithETag } from "../../../shared/api/apiClient";
import { documentService } from "./documentService";

vi.mock("../../../shared/api/apiClient", () => ({
  callAPIWithETag: vi.fn(),
}));

const mockCall = vi.mocked(callAPIWithETag);

describe("documentService (G11 response contract)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("returns direct DocumentItemResponse when id matches", async () => {
    mockCall.mockResolvedValueOnce({ id: "doc-1", title: "Spec", content: { body: "v1" } });
    const doc = await documentService.getDocument("proj-1", "doc-1");
    expect(doc.id).toBe("doc-1");
    expect(doc.title).toBe("Spec");
  });

  it("rejects missing id or mismatched id on GET", async () => {
    mockCall.mockResolvedValueOnce({});
    await expect(documentService.getDocument("proj-1", "doc-1")).rejects.toThrow(/not found/i);

    mockCall.mockResolvedValueOnce({ id: "doc-other", title: "Wrong" });
    await expect(documentService.getDocument("proj-1", "doc-1")).rejects.toThrow(/mismatch/i);
  });

  it("rejects success=false, empty document, or mismatched id on PUT", async () => {
    mockCall.mockResolvedValueOnce({ success: false, document: { id: "doc-1" } });
    await expect(documentService.updateDocument("proj-1", "doc-1", { title: "New" })).rejects.toThrow(/failed to update/i);

    mockCall.mockResolvedValueOnce({ success: true, document: {} });
    await expect(documentService.updateDocument("proj-1", "doc-1", { title: "New" })).rejects.toThrow(/failed to update/i);

    mockCall.mockResolvedValueOnce({ success: true, document: { id: "doc-2", title: "Wrong" } });
    await expect(documentService.updateDocument("proj-1", "doc-1", { title: "New" })).rejects.toThrow(/mismatch/i);
  });

  it("returns updated document when success=true and id matches", async () => {
    mockCall.mockResolvedValueOnce({ success: true, document: { id: "doc-1", title: "Updated" } });
    const doc = await documentService.updateDocument("proj-1", "doc-1", { title: "Updated" });
    expect(doc.id).toBe("doc-1");
    expect(doc.title).toBe("Updated");
  });
});
