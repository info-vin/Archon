import { AiUsageStats, SystemOverview } from '../../types.ts';
import { callAPI } from './apiClient';

export const statsApi = {
  async getAgentXPStats(): Promise<any[]> {
    return await callAPI<any[]>('/api/stats/agent-xp');
  },

  async getAiUsage(): Promise<AiUsageStats> {
    return await callAPI<AiUsageStats>('/api/stats/ai-usage');
  },

  async getSystemOverview(): Promise<SystemOverview> {
    return await callAPI<SystemOverview>('/api/stats/system-overview');
  },

  async getRecentTokenUsage(limit: number = 20): Promise<any[]> {
    return await callAPI<any[]>(`/api/stats/token-usage/recent?limit=${limit}`);
  },

  async getPendingApprovals(): Promise<{ blogs: any[]; leads: any[] }> {
    const data = await callAPI<any>('/api/marketing/approvals');
    // Ensure the data has the expected structure even if backend returns an array
    if (Array.isArray(data)) {
        return {
            blogs: data.filter(item => item.type === 'blog' || item.category === 'blog'),
            leads: data.filter(item => item.type === 'lead' || item.category === 'lead')
        };
    }
    return data || { blogs: [], leads: [] };
  },

  async processApproval(type: string, id: string, action: 'approve' | 'reject', reason?: string): Promise<any> {
    return await callAPI(`/api/marketing/approvals/${type}/${id}/${action}`, {
        method: 'POST',
        body: JSON.stringify({ notes: reason })
    });
  },

  async generateRejectReason(type: string, id: string): Promise<{ notes: string }> {
    return await callAPI<{ notes: string }>(`/api/marketing/approvals/reject-suggestion`, {
        method: 'POST',
        body: JSON.stringify({ item_type: type, item_id: id })
    });
  },
};
