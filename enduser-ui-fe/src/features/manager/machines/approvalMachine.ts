import { setup, assign, fromPromise } from 'xstate';
import { api } from '@/services/api';
import { ChangeType } from '@/types';
import { UnifiedProposal } from '../hooks/useApprovalInbox';

export const approvalMachine = setup({
  types: {
    context: {} as {
      proposals: UnifiedProposal[];
      proposalMap: Map<string, UnifiedProposal>;
      selectedId: string | null;
      error: string | null;
      processingId: string | null;
      showRejectInput: boolean;
      rejectReason: string;
      generatingReason: boolean;
    },
    events: {} as
      | { type: 'FETCH' }
      | { type: 'SELECT'; id: string }
      | { type: 'APPROVE'; id: string }
      | { type: 'REJECT_INIT'; id: string }
      | { type: 'REJECT_SUBMIT'; id: string }
      | { type: 'REJECT_CANCEL' }
      | { type: 'SET_REJECT_REASON'; reason: string }
      | { type: 'GENERATE_AI_REASON' }
  },
  actors: {
    fetchData: fromPromise(async () => {
      const [devChanges, marketingApprovals, agentApprovals] = await Promise.all([
        api.getPendingChanges(),
        api.getPendingApprovals(),
        typeof api.getPendingAgentApprovals === 'function'
          ? api.getPendingAgentApprovals().catch(() => [])
          : Promise.resolve([])
      ]);
      const unifiedList: UnifiedProposal[] = [
        ...devChanges.map((c: any) => ({ ...c, is_marketing: false })),
        ...(marketingApprovals.blogs || []).map((b: any) => ({
          id: `mkt-blog-${b.id}`,
          created_at: b.created_at || b.publishDate || new Date().toISOString(),
          status: b.status,
          type: ChangeType.BLOG,
          change_summary: `Review Blog: ${b.title}`,
          request_payload: { new_content: b.content || b.excerpt },
          is_marketing: true,
          marketing_type: 'blog',
          marketing_id: b.id,
          marketing_title: b.title,
          marketing_content: b.content || b.excerpt,
          marketing_author: b.authorName
        })),
        ...(Array.isArray(agentApprovals) ? agentApprovals : []).map((a: any) => ({
          id: `agent-apr-${a.approval_id || a.id}`,
          created_at: a.created_at || new Date().toISOString(),
          status: a.status || 'PENDING',
          type: ChangeType.FILE,
          change_summary: `Agent Approval: ${a.agent_name || 'Agent'} (${a.action_type || 'action'})`,
          request_payload: { new_content: JSON.stringify(a.payload || a.action_details || {}, null, 2) },
          is_marketing: false,
          is_agent_approval: true,
          agent_approval_id: String(a.approval_id || a.id)
        }))
      ];

      // PERFORMANCE: Pre-calculate timestamps to avoid O(N log N) string-to-date parsing in sort
      // Keyed by object reference to avoid cross-collection ID collisions (BUG-054 mitigation)
      const timestamps = new Map<UnifiedProposal, number>();
      for (const item of unifiedList) {
          timestamps.set(item, new Date(item.created_at).getTime());
      }

      unifiedList.sort((a, b) => (timestamps.get(b) ?? 0) - (timestamps.get(a) ?? 0));
      return unifiedList;
    }),
    processAction: fromPromise(async ({ input }: { input: { id: string; action: 'approve' | 'reject'; proposal: UnifiedProposal; reason?: string } }) => {
      if (input.proposal.is_agent_approval && input.proposal.agent_approval_id) {
         await api.reviewAgentApproval(
             input.proposal.agent_approval_id,
             input.action === 'approve' ? 'APPROVED' : 'REJECTED',
             input.reason
         );
      } else if (input.proposal.is_marketing) {
         await api.processApproval(
             input.proposal.marketing_type || 'blog', 
             input.proposal.marketing_id!, 
             input.action, 
             input.action === 'reject' ? input.reason : undefined
         );
      } else {
         if (input.action === 'approve') {
           await api.approveChange(input.id);
         } else {
           await api.rejectChange(input.id);
         }
      }
      return input.id;
    }),
    generateAiReason: fromPromise(async ({ input }: { input: { proposal: UnifiedProposal } }) => {
      const res = await api.generateRejectReason(
          input.proposal.marketing_type || 'blog', 
          input.proposal.marketing_id!
      );
      if (res && res.notes) {
          return res.notes;
      }
      return 'The content does not align with our current brand guidelines. Please revise the tone to be more professional.';
    })
  }
}).createMachine({
  id: 'approval',
  initial: 'loading',
  context: {
    proposals: [],
    proposalMap: new Map(),
    selectedId: null,
    error: null,
    processingId: null,
    showRejectInput: false,
    rejectReason: '',
    generatingReason: false,
  },
  states: {
    loading: {
      invoke: {
        src: 'fetchData',
        onDone: {
          target: 'idle',
          actions: assign({
            proposals: ({ event }) => event.output,
            proposalMap: ({ event }) => {
              const map = new Map<string, UnifiedProposal>();
              event.output.forEach((p: UnifiedProposal) => map.set(p.id, p));
              return map;
            },
            selectedId: ({ event, context }) => context.selectedId || (event.output.length > 0 ? event.output[0].id : null),
            error: null
          })
        },
        onError: {
          target: 'error',
          actions: assign({
            error: ({ event }) => (event.error as any)?.message || 'Failed to fetch proposals'
          })
        }
      }
    },
    error: {
      on: {
        FETCH: 'loading'
      }
    },
    idle: {
      on: {
        FETCH: 'loading',
        SELECT: {
          actions: assign({
            selectedId: ({ event }) => event.id,
            showRejectInput: false,
            rejectReason: ''
          })
        },
        APPROVE: {
          target: 'processing',
          actions: assign({
            processingId: ({ event }) => event.id
          })
        },
        REJECT_INIT: {
           actions: assign({
             showRejectInput: true,
             rejectReason: ''
           })
        },
        REJECT_CANCEL: {
           actions: assign({
             showRejectInput: false,
             rejectReason: ''
           })
        },
        SET_REJECT_REASON: {
           actions: assign({
             rejectReason: ({ event }) => event.reason
           })
        },
        REJECT_SUBMIT: {
           target: 'processing',
           actions: assign({
             processingId: ({ event }) => event.id
           })
        },
        GENERATE_AI_REASON: {
           target: 'generatingReason',
           actions: assign({
             generatingReason: true
           })
        }
      }
    },
    processing: {
      invoke: {
        src: 'processAction',
        input: ({ context, event }) => {
           let action: 'approve' | 'reject' = 'approve';
           let id = context.processingId!;
           if (event.type === 'REJECT_SUBMIT') {
               action = 'reject';
               id = event.id;
           } else if (event.type === 'APPROVE') {
               action = 'approve';
               id = event.id;
           }
           const proposal = context.proposalMap.get(id)!;
           return {
               id,
               action,
               proposal,
               reason: action === 'reject' ? context.rejectReason : undefined
           };
        },
        onDone: {
          target: 'idle',
          actions: assign({
            proposals: ({ context, event }) => {
              const newProposals = context.proposals.filter(p => p.id !== event.output);
              return newProposals;
            },
            proposalMap: ({ context, event }) => {
              const nextMap = new Map(context.proposalMap);
              nextMap.delete(event.output);
              return nextMap;
            },
            selectedId: ({ context, event }) => context.selectedId === event.output ? null : context.selectedId,
            processingId: null,
            showRejectInput: false,
            rejectReason: ''
          })
        },
        onError: {
          target: 'idle',
          actions: assign({
            error: ({ event }) => `Action failed: ${(event.error as any)?.message}`,
            processingId: null
          })
        }
      }
    },
    generatingReason: {
      invoke: {
        src: 'generateAiReason',
        input: ({ context }) => {
           const proposal = context.proposalMap.get(context.selectedId!)!;
           return { proposal };
        },
        onDone: {
          target: 'idle',
          actions: assign({
            rejectReason: ({ event }) => event.output,
            generatingReason: false
          })
        },
        onError: {
          target: 'idle',
          actions: assign({
            rejectReason: () => 'Failed to generate AI reason. Please enter manually.',
            generatingReason: false
          })
        }
      }
    }
  }
});
