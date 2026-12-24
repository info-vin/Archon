/**
 * Document Service
 * Handles API calls for project documents via Archon MCP
 */

import { callAPIWithETag } from "../../../shared/api/apiClient";
import type { ProjectDocument } from "../types";

interface DocumentsResponse {
  success: boolean;
  documents: ProjectDocument[];
  count: number;
  total: number;
}

export const documentService = {
  /**
   * Get all documents for a project
   */
  async getDocumentsByProject(projectId: string): Promise<ProjectDocument[]> {
    const response = await callAPIWithETag<DocumentsResponse>(`/api/projects/${projectId}/docs?include_content=true`);
    return response.documents || [];
  },

  /**
   * Get a single document by ID
   */
  async getDocument(projectId: string, documentId: string): Promise<ProjectDocument> {
    const response = await callAPIWithETag<ProjectDocument>(`/api/projects/${projectId}/docs/${documentId}`);
    if (!response || !response.id) {
      throw new Error(`Document not found: ${documentId} in project ${projectId}`);
    }
    if (response.id !== documentId) {
      throw new Error(`Document ID mismatch: requested=${documentId} received=${response.id}`);
    }
    return response;
  },

  /**
   * Update a document
   */
  async updateDocument(
    projectId: string,
    documentId: string,
    updates: { content?: unknown; title?: string; tags?: string[] },
  ): Promise<ProjectDocument> {
    const response = await callAPIWithETag<{ success?: boolean; document?: ProjectDocument }>(
      `/api/projects/${projectId}/docs/${documentId}`,
      {
        method: "PUT",
        body: JSON.stringify(updates),
      },
    );
    if (!response?.success || !response.document?.id) {
      throw new Error(`Failed to update document: ${documentId} in project ${projectId}`);
    }
    if (response.document.id !== documentId) {
      throw new Error(
        `Updated document ID mismatch: requested=${documentId} received=${response.document.id}`,
      );
    }
    return response.document;
  },

  /**
   * Delete a document
   */
  async deleteDocument(projectId: string, documentId: string): Promise<void> {
    await callAPIWithETag<{ success: boolean; message: string }>(`/api/projects/${projectId}/docs/${documentId}`, {
      method: "DELETE",
    });
  },
};
