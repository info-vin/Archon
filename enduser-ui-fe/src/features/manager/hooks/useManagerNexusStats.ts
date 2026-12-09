import { useState, useCallback, useEffect, useMemo } from 'react';
import { api } from '../../../services/api.ts';
import { SystemOverview, Employee, AlertItem } from '../../../types.ts';
import { useAuth } from '@/hooks/useAuth';

export type MetricCategory = 'integrity' | 'resources' | 'risk_ethics' | 'collab' | 'graph' | 'velocity';

export interface ScoringRule {
    key: string;
    label: string;
    weight: number;
}

export interface RulesMetadata {
    version: string;
    updated_at: string;
    updated_by: string;
}

export const useManagerNexusStats = () => {
    const { user } = useAuth();
    
    // Status
    const [loading, setLoading] = useState(true);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [processingId, setProcessingId] = useState<string | null>(null);

    // Data States
    const [overview, setOverview] = useState<SystemOverview | null>(null);
    const [healthTrend, setHealthTrend] = useState<{ trend: any[], audit: any[] }>({ trend: [], audit: [] });
    const [team, setTeam] = useState<Employee[]>([]);
    const [approvals, setApprovals] = useState<{blogs: any[], leads: any[]}>({blogs: [], leads: []});
    const [alerts, setAlerts] = useState<AlertItem[]>([]);
    const [aiStats, setAiStats] = useState<any>(null);
    const [commanderTrends, setCommanderTrends] = useState<any[]>([]);
    const [forceReadiness, setForceReadiness] = useState<any>(null);
    const [businessRisks, setBusinessRisks] = useState<any[]>([]);
    const [collabSynergy, setCollabSynergy] = useState<any>(null);
    const [slaReliability, setSlaReliability] = useState<any>(null);
    const [ethicsAudit, setEthicsAudit] = useState<any>(null);
    const [knowledgeRoi, setKnowledgeRoi] = useState<any>(null);
    const [codeProposals, setCodeProposals] = useState<any[]>([]);

    // Scoring Rules State
    const [rules, setRules] = useState<ScoringRule[]>([
        { key: 'VITAL_CONTACT', label: 'Contact Info', weight: 20 },
        { key: 'FUNDING_NEWS', label: 'Funding News', weight: 30 },
        { key: 'JOB_URL', label: 'Hiring Signal', weight: 15 },
        { key: 'TECH_STACK', label: 'Tech Stack Match', weight: 35 },
    ]);
    const [rulesMeta, setRulesMeta] = useState<RulesMetadata>({
        version: 'v1.0.2',
        updated_at: new Date().toISOString(),
        updated_by: 'System Default'
    });
    const [isSavingRules, setIsSavingRules] = useState(false);

    const fetchData = useCallback(async () => {
        setLoading(true);
        setLoadError(null);
        try {
            // Initiate non-critical fetch concurrently to avoid waterfall, but don't block Promise.allSettled
            const trendPromise = api.getHealthTrend().catch(e => { console.error("Trend Load Failed", e); return null; });

            const [consolidatedSettled, employeesSettled, settingsSettled] = await Promise.allSettled([
                api.getConsolidatedNexusState(),
                api.getEmployees(),
                api.getSystemSettings('marketing_scoring')
            ]);

            if (consolidatedSettled.status !== 'fulfilled') {
                const reason: any = consolidatedSettled.reason;
                throw new Error(reason?.message || "無法載入 Nexus 核心指標，請確認連線或重新登入。");
            }

            const consolidatedRes = consolidatedSettled.value;
            const employeesRes = employeesSettled.status === 'fulfilled' ? employeesSettled.value : [];
            const settingsRes = settingsSettled.status === 'fulfilled' ? settingsSettled.value : [];
            if (employeesSettled.status === 'rejected') {
                console.warn("Nexus partial load warning (employees):", employeesSettled.reason);
            }
            if (settingsSettled.status === 'rejected') {
                console.warn("Nexus partial load warning (settings):", settingsSettled.reason);
            }

            // Map consolidated properties to legacy states to maintain 100% UI backwards compatibility
            const data = consolidatedRes.data || consolidatedRes;
            
            // Extract systems telemetry and metrics
            const systemTelemetry = data.short_term_kpis?.system_telemetry || {};
            setOverview({
                status: (data.system_status || 'healthy').toLowerCase() as any,
                integrity_score: data.health_score ?? systemTelemetry.integrity_score ?? 0,
                errors_24h: systemTelemetry.errors_24h || 0,
                cost_24h: systemTelemetry.cost_24h || 0,
                active_agents: systemTelemetry.active_agents || [],
                rag: systemTelemetry.rag || { status: 'healthy', score: 90, details: {} },
                knowledge_stats: systemTelemetry.knowledge_stats || { total_nodes: 0 },
                timestamp: new Date().toISOString()
            });

            setTeam(employeesRes || []);
            
            // Map AI Usage & ROI
            setAiStats(data.long_term_trends?.ai_token_usage_30d || null);
            setKnowledgeRoi(data.long_term_trends?.knowledge_base_roi || { roi: 0, active_nodes: 0 });
            setCollabSynergy(data.long_term_trends?.collaboration_synergy || null);
            setSlaReliability(data.long_term_trends?.sla_reliability || null);
            setForceReadiness(data.short_term_kpis?.team_readiness || null);
            setCommanderTrends(data.long_term_trends?.commander_trends || []);
            setBusinessRisks(data.long_term_trends?.business_risks || []);

            // Map Approvals & Code Proposals
            const actions = data.recommended_actions || [];
            
            // Approvals structure expected: { blogs: [], leads: [] }
            const pendingApprovals = data.short_term_kpis?.pending_approvals || [];
            setApprovals({
                blogs: pendingApprovals.filter((item: any) => item.type === 'blog' || item.category === 'blog'),
                leads: pendingApprovals.filter((item: any) => item.type === 'lead' || item.category === 'lead')
            });

            // Map code proposals
            setCodeProposals(actions.filter((action: any) => action.target?.toLowerCase() === 'devbot').map((action: any) => ({
                id: action.action_id || action.id,
                file_path: (action.reason || "").split("file: ").pop() || "system",
                new_content: "",
                summary: action.reason,
                status: "pending",
                type: "code",
                request_payload: { description: action.reason }
            })));

            // Map Alerts & Ethics
            const alertsList = data.short_term_kpis?.active_alerts || [];
            setAlerts(alertsList.map((alert: any) => ({
                id: alert.id || alert.action_id,
                level: alert.level || "WARNING",
                source: alert.source || "System",
                message: alert.message || alert.reason,
                created_at: alert.created_at || new Date().toISOString()
            })));

            setEthicsAudit(data.short_term_kpis?.ethics_audit || { violations: [], pending_versions: [], total_pending: 0, status: 'clear' });

            if (settingsRes && (settingsRes as any[]).length > 0) {
                 try {
                     const parsedRules = JSON.parse((settingsRes as any[])[0].value);
                     if (parsedRules.weights) setRules(parsedRules.weights);
                     if (parsedRules.version) setRulesMeta(prev => ({ ...prev, version: parsedRules.version, updated_by: parsedRules.updated_by }));
                 } catch (e) {
                     console.error("Failed to parse scoring rules", e);
                 }
            }
            
            // Set trend data when it arrives
            trendPromise.then(trendData => {
                if (trendData) setHealthTrend(trendData);
            });

        } catch (e: any) {
            console.error("Nexus Fatal Load Failure", e);
            setLoadError(e?.message || "無法載入 Nexus 核心指標，請確認連線或重新登入。");
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        fetchData();
    }, [fetchData]);

    const handleDispatch = async (alertId: string) => {
        setProcessingId(alertId);
        try {
            await api.generateTaskFromAlert(alertId);
            setAlerts(prev => prev.filter(a => a.id !== alertId)); 
            if (ethicsAudit?.violations.some((v: any) => v.id === alertId)) {
                fetchData();
            }
            alert(`Smart Task dispatched! Context enriched by AI.`);
        } catch (e: any) {
            alert("Dispatch failed: " + e.message);
        } finally {
            setProcessingId(null);
        }
    };

    const handleApprovePrompt = async (versionId: string) => {
        setProcessingId(versionId);
        try {
            await api.approvePromptChange(versionId);
            fetchData();
            alert("Prompt change approved and finalized.");
        } catch (e: any) {
            alert("Approval failed: " + e.message);
        } finally {
            setProcessingId(null);
        }
    };

    const handleRebuildIndex = async () => {
        if (!window.confirm("Rebuild Knowledge Base index? This consumes significant tokens.")) return;
        setProcessingId('rebuild_index');
        try {
            const res = await api.seedKnowledgeBase();
            alert(`Rebuild Complete! Indexed: ${res.indexed_count} docs.`);
        } catch (e: any) {
            alert("Rebuild failed: " + e.message);
        } finally {
            setProcessingId(null);
        }
    };

    const handleApproveContent = async (id: string, type: 'blog' | 'lead') => {
        setProcessingId(id);
        try {
            await api.processApproval(type, id, 'approve');
            fetchData();
        } catch (e: any) {
            alert("Approval failed: " + e.message);
        } finally {
            setProcessingId(null);
        }
    };

    const handleCodeAction = async (id: string, action: 'approve' | 'reject') => {
        setProcessingId(id);
        try {
            if (action === 'approve') await api.approveChange(id);
            else await api.rejectChange(id);
            alert(action === 'approve' ? 'Change Applied' : 'Change Rejected');
            fetchData();
        } catch (err: any) {
            alert("Action failed: " + err.message);
        } finally {
            setProcessingId(null);
        }
    };

    const handleRuleChange = (key: string, val: number) => {
        setRules(prev => prev.map(r => r.key === key ? { ...r, weight: val } : r));
    };

    const totalRuleWeight = useMemo(() => rules.reduce((acc, r) => acc + r.weight, 0), [rules]);

    const handleSaveRules = async () => {
        if (totalRuleWeight !== 100) return alert(`Total weight must be 100%. Current: ${totalRuleWeight}%`);
        
        const newMeta = {
            version: `v1.0.${parseInt(rulesMeta.version.split('.').pop() || '0') + 1}`,
            updated_at: new Date().toISOString(),
            updated_by: user?.name || 'Admin'
        };

        const payload = {
            weights: rules,
            ...newMeta
        };

        setIsSavingRules(true);
        try {
            await api.updateSystemSetting('marketing_scoring', { 
                value: JSON.stringify(payload),
                description: `Updated by ${user?.name}`
            });
            setRulesMeta(newMeta);
            alert("Scoring Rules Saved to Database!");
        } catch (e: any) {
            alert("Failed to save rules: " + e.message);
        } finally {
            setIsSavingRules(false);
        }
    };

    return {
        loading,
        loadError,
        processingId, setProcessingId,
        overview, healthTrend, team, approvals, alerts, aiStats,
        commanderTrends, forceReadiness, businessRisks, collabSynergy,
        slaReliability, ethicsAudit, knowledgeRoi, codeProposals,
        rules, setRules, rulesMeta, setRulesMeta, isSavingRules, totalRuleWeight,
        fetchData, handleDispatch, handleApprovePrompt, handleRebuildIndex,
        handleApproveContent, handleCodeAction, handleRuleChange, handleSaveRules
    };
};
