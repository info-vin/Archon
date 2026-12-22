import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '@/services/api';
import { SystemOverview, AiUsageStats } from '@/types';
import { XIcon, RefreshCwIcon, AlertTriangleIcon, ListIcon } from '@/components/Icons';
import TokenUsageTable, { TokenUsageDetail } from './TokenUsageTable';
import { ROIAnalyticsBadge } from './ROIAnalyticsBadge';
import { RAGPlayground } from './RAGPlayground';
import { AiResilienceWidget } from './AiResilienceWidget';
import { StatusCard } from './StatusCard';
import { AgentRow } from './AgentRow';
import { ClockworkJobsTable } from './ClockworkJobsTable';

const dateFormatter = new Intl.DateTimeFormat(undefined, {
    year: 'numeric', month: 'numeric', day: 'numeric',
    hour: 'numeric', minute: 'numeric', second: 'numeric'
});

const formatDateTime = (dateStr: string) => {
    const d = new Date(dateStr);
    return isNaN(d.getTime()) ? 'Invalid Date' : dateFormatter.format(d);
};

type PanelKey = 'aiCost' | 'agentXp' | 'recentUsage' | 'connectivity';

interface PanelState<T> {
    data: T | null;
    loading: boolean;
    error: string | null;
    loaded: boolean;
}

const initialPanel = <T,>(): PanelState<T> => ({ data: null, loading: false, error: null, loaded: false });

export const SystemHealthDashboard: React.FC = () => {
    const [overview, setOverview] = useState<SystemOverview | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const [expanded, setExpanded] = useState<Record<PanelKey, boolean>>({
        aiCost: false,
        agentXp: false,
        recentUsage: false,
        connectivity: false,
    });
    const [aiCostState, setAiCostState] = useState<PanelState<AiUsageStats>>(initialPanel);
    const [agentXpState, setAgentXpState] = useState<PanelState<any[]>>(initialPanel);
    const [recentUsageState, setRecentUsageState] = useState<PanelState<TokenUsageDetail[]>>(initialPanel);
    const [connectivityState, setConnectivityState] = useState<PanelState<any[]>>(initialPanel);

    const isMountedRef = useRef(true);
    const inFlightRef = useRef<Partial<Record<PanelKey | 'overview', boolean>>>({});

    useEffect(() => {
        isMountedRef.current = true;
        return () => {
            isMountedRef.current = false;
        };
    }, []);

    const fetchOverview = useCallback(async () => {
        if (inFlightRef.current.overview) return;
        inFlightRef.current.overview = true;
        setLoading(true);
        setError(null);
        try {
            const ov = await api.getSystemOverview();
            if (!isMountedRef.current) return;
            if (!ov) throw new Error('Core health services are currently unreachable.');
            setOverview(ov);
        } catch (err: any) {
            if (isMountedRef.current) {
                setError(err?.message || 'Failed to load system health data');
            }
        } finally {
            inFlightRef.current.overview = false;
            if (isMountedRef.current) setLoading(false);
        }
    }, []);

    useEffect(() => {
        void fetchOverview();
    }, [fetchOverview]);

    const loadPanel = useCallback(async <T,>(
        key: PanelKey,
        fetcher: () => Promise<T>,
        setter: React.Dispatch<React.SetStateAction<PanelState<T>>>,
        fallbackMsg: string,
    ) => {
        if (inFlightRef.current[key]) return;
        inFlightRef.current[key] = true;
        setter((prev) => ({ ...prev, loading: true, error: null }));
        try {
            const data = await fetcher();
            if (!isMountedRef.current) return;
            setter({ data, loading: false, error: null, loaded: true });
        } catch (err: any) {
            if (!isMountedRef.current) return;
            setter((prev) => ({ ...prev, loading: false, error: err?.message || fallbackMsg, loaded: false }));
        } finally {
            inFlightRef.current[key] = false;
        }
    }, []);

    const loadAiCost = useCallback(
        () => loadPanel('aiCost', () => api.getAiUsage(), setAiCostState, 'Failed to load AI cost data'),
        [loadPanel]
    );
    const loadAgentXp = useCallback(
        () => loadPanel('agentXp', () => api.getAgentXPStats(), setAgentXpState, 'Failed to load agent XP stats'),
        [loadPanel]
    );
    const loadRecentUsage = useCallback(
        () => loadPanel('recentUsage', () => api.getRecentTokenUsage(), setRecentUsageState, 'Failed to load recent token usage'),
        [loadPanel]
    );
    const loadConnectivity = useCallback(
        () => loadPanel('connectivity', () => api.getConnectivityLogs(), setConnectivityState, 'Failed to load connectivity logs'),
        [loadPanel]
    );

    const togglePanel = (key: PanelKey, isLoaded: boolean, isLoading: boolean, loader: () => Promise<void>) => {
        const next = !expanded[key];
        setExpanded((prev) => ({ ...prev, [key]: next }));
        if (next && !isLoaded && !isLoading) {
            void loader();
        }
    };

    const agentXp = agentXpState.data || [];
    const searchableAgentXpNames = useMemo(() => agentXp.map((x: any) => (x.name || '').toLowerCase()), [agentXp]);
    const agentXpMap = useMemo(() => {
        const map = new Map<string, any>();
        agentXp.forEach((x: any, i: number) => {
            const nameLower = searchableAgentXpNames[i];
            if (!map.has(nameLower)) map.set(nameLower, x);
        });
        return map;
    }, [agentXp, searchableAgentXpNames]);

    if (loading) return (
        <div className="flex justify-center items-center h-64">
            <RefreshCwIcon className="animate-spin w-8 h-8 text-indigo-500" />
            <span className="ml-2 text-indigo-500 font-medium">Running Diagnostics...</span>
        </div>
    );

    if (error) return (
        <div className="p-6 bg-red-50 text-red-700 rounded-xl border border-red-200 flex items-center">
            <XIcon className="w-6 h-6 mr-3" />
            <div>
                <h3 className="font-bold">System Probe Failed</h3>
                <p className="text-sm">{error}</p>
                <button type="button" onClick={() => void fetchOverview()} className="mt-2 text-xs font-bold underline hover:text-red-900">Retry</button>
            </div>
        </div>
    );

    const aiStats = aiCostState.data;
    const recentUsage = recentUsageState.data || [];
    const connectivityLogs = connectivityState.data || [];

    return (
        <div className="space-y-6">
            {aiStats && <ROIAnalyticsBadge data={aiStats as any} />}

            {/* Top Core Cards (loaded on mount via single /api/stats/system-overview call) */}
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
                <StatusCard
                    title="RAG Health"
                    status={overview?.status === 'healthy' ? 'good' : 'bad'}
                    value={overview?.rag?.status?.toUpperCase() || 'UNKNOWN'}
                    subtext={overview?.rag?.details?.errors ? `${overview.rag.details.errors.length} errors` : 'All systems nominal'}
                />
                <StatusCard
                    title="Error Rate (24h)"
                    status={(overview?.errors_24h || 0) > 0 ? 'warning' : 'good'}
                    value={(overview?.errors_24h || 0).toString()}
                    subtext="Critical backend exceptions"
                />
                <StatusCard
                    title="Active Agents"
                    status="neutral"
                    value={(overview?.active_agents || []).filter((a: any) => a.status === 'active').length.toString()}
                    subtext={`${(overview?.active_agents || []).length} registered system entities`}
                    valueTestId="scout-active-agents"
                />
                <StatusCard
                    title="Token Cost (24h)"
                    status={(overview?.cost_24h || 0) > 10 ? 'warning' : 'neutral'}
                    value={`$${(overview?.cost_24h || 0).toFixed(4)}`}
                    subtext={aiStats?.is_real_data ? 'Real-time usage' : 'Estimated'}
                />
            </div>

            {/* Detailed Sections */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                {/* On-demand AI Cost Analysis */}
                <div className="bg-card p-6 rounded-2xl border border-border shadow-sm">
                    <div className="flex items-center justify-between gap-2">
                        <h3 className="text-lg font-bold">AI Cost Analysis (30 Days)</h3>
                        <button
                            type="button"
                            aria-expanded={expanded.aiCost}
                            onClick={() => togglePanel('aiCost', aiCostState.loaded, aiCostState.loading, loadAiCost)}
                            className="text-xs font-bold px-3 py-1.5 rounded-md bg-muted text-foreground hover:opacity-80"
                        >
                            {expanded.aiCost ? 'Hide Details' : 'Load Cost Analysis'}
                        </button>
                    </div>
                    {expanded.aiCost && (
                        <div className="mt-4">
                            {aiCostState.loading && <p className="text-sm text-muted-foreground">Loading cost analysis...</p>}
                            {!aiCostState.loading && aiCostState.error && (
                                <div role="alert" className="text-sm text-red-700 dark:text-red-300 flex items-center gap-3">
                                    <span>{aiCostState.error}</span>
                                    <button type="button" onClick={() => void loadAiCost()} className="underline font-bold">Retry</button>
                                </div>
                            )}
                            {!aiCostState.loading && !aiCostState.error && ((aiStats?.daily_costs || []).length > 0 ? (
                                <div className="space-y-3">
                                    {aiStats?.daily_costs?.slice(0, 5).map(day => (
                                        <div key={day.date} className="flex justify-between items-center text-sm border-b border-border pb-2 last:border-0">
                                            <span className="font-mono text-muted-foreground">{day.date}</span>
                                            <div className="flex flex-col items-end">
                                                <span className="font-bold">${day.cost.toFixed(4)}</span>
                                                <span className="text-xs text-muted-foreground">{day.request_count} reqs • {(day.models || []).length} models</span>
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            ) : (
                                <div className="text-center py-8 text-muted-foreground italic">
                                    No cost data recorded yet.
                                </div>
                            ))}
                        </div>
                    )}
                </div>

                {/* Agent Status (overview manifest) + on-demand XP/ROI metrics */}
                <div className="space-y-6">
                    <div className="bg-card p-6 rounded-2xl border border-border shadow-sm">
                        <div className="flex justify-between items-center mb-4 gap-2">
                            <h3 className="text-lg font-bold">Agent Status & XP</h3>
                            <button
                                type="button"
                                aria-expanded={expanded.agentXp}
                                onClick={() => togglePanel('agentXp', agentXpState.loaded, agentXpState.loading, loadAgentXp)}
                                className="text-xs font-bold px-3 py-1.5 rounded-md bg-muted text-foreground hover:opacity-80"
                            >
                                {expanded.agentXp ? 'Hide XP Details' : 'Load XP / ROI'}
                            </button>
                        </div>
                        {expanded.agentXp && agentXpState.loading && (
                            <p className="text-xs text-muted-foreground mb-3">Loading agent XP & ROI...</p>
                        )}
                        {expanded.agentXp && !agentXpState.loading && agentXpState.error && (
                            <div role="alert" className="text-xs text-red-700 dark:text-red-300 flex items-center gap-3 mb-3">
                                <span>{agentXpState.error}</span>
                                <button type="button" onClick={() => void loadAgentXp()} className="underline font-bold">Retry</button>
                            </div>
                        )}
                        <div className="space-y-4">
                            {(overview?.active_agents || []).map((agent: any) => {
                                const agentNameLower = (agent.name || '').toLowerCase();
                                const agentIdLower = (agent.id || '').toLowerCase();
                                let xpData = agentXpMap.get(agentNameLower);
                                if (!xpData) {
                                    xpData = agentXp.find((_, i) => searchableAgentXpNames[i].includes(agentIdLower));
                                }
                                xpData = xpData || { total_xp: 0, total_cost: 0, roi_ratio: 0, level: 'Intern' };
                                return (
                                    <div key={agent.id} className="flex flex-col gap-2">
                                        <AgentRow
                                            name={agent.name}
                                            role={agent.role}
                                            status={agent.status}
                                            xpData={xpData}
                                            cost={xpData.total_cost}
                                            roi={xpData.roi_ratio.toString()}
                                            isActive={agent.status === 'active'}
                                        />
                                        {agent.id.toLowerCase() === 'clockwork' && agent.jobs_snapshot && (
                                            <ClockworkJobsTable
                                                jobs={agent.jobs_snapshot}
                                                onJobTriggered={fetchOverview}
                                            />
                                        )}
                                    </div>
                                );
                            })}
                        </div>
                    </div>

                    <AiResilienceWidget autoLoad={false} />
                </div>
            </div>

            <RAGPlayground />

            {/* On-demand Recent Token Transactions */}
            <div className="bg-card p-6 rounded-2xl border border-border shadow-sm">
                <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                        <ListIcon className="w-5 h-5 text-indigo-500" />
                        <h3 className="text-lg font-bold">Recent Token Transactions</h3>
                    </div>
                    <button
                        type="button"
                        aria-expanded={expanded.recentUsage}
                        onClick={() => togglePanel('recentUsage', recentUsageState.loaded, recentUsageState.loading, loadRecentUsage)}
                        className="text-xs font-bold px-3 py-1.5 rounded-md bg-muted text-foreground hover:opacity-80"
                    >
                        {expanded.recentUsage ? 'Hide Transactions' : 'Load Transactions'}
                    </button>
                </div>
                {expanded.recentUsage && (
                    <div className="mt-4">
                        {recentUsageState.loading && <p className="text-sm text-muted-foreground">Loading recent transactions...</p>}
                        {!recentUsageState.loading && recentUsageState.error && (
                            <div role="alert" className="text-sm text-red-700 dark:text-red-300 flex items-center gap-3">
                                <span>{recentUsageState.error}</span>
                                <button type="button" onClick={() => void loadRecentUsage()} className="underline font-bold">Retry</button>
                            </div>
                        )}
                        {!recentUsageState.loading && !recentUsageState.error && (recentUsage.length > 0 ? (
                            <TokenUsageTable details={recentUsage} />
                        ) : (
                            <div className="text-center py-12 text-muted-foreground italic border-2 border-dashed border-border rounded-xl">
                                No recent transactions found in token_usage table.
                            </div>
                        ))}
                    </div>
                )}
            </div>

            {/* On-demand AI Connectivity Exceptions */}
            <div className="bg-card p-6 rounded-2xl border border-red-100 shadow-sm border-l-4 border-l-red-500">
                <div className="flex items-center justify-between gap-2">
                    <h3 className="text-lg font-bold text-red-700 flex items-center gap-2">
                        <AlertTriangleIcon className="w-5 h-5" />
                        AI Connectivity Exception Log
                    </h3>
                    <button
                        type="button"
                        aria-expanded={expanded.connectivity}
                        onClick={() => togglePanel('connectivity', connectivityState.loaded, connectivityState.loading, loadConnectivity)}
                        className="text-xs font-bold px-3 py-1.5 rounded-md bg-muted text-foreground hover:opacity-80"
                    >
                        {expanded.connectivity ? 'Hide Logs' : 'Load Exception Logs'}
                    </button>
                </div>
                {expanded.connectivity && (
                    <div className="mt-4 space-y-2">
                        {connectivityState.loading && <p className="text-sm text-muted-foreground">Loading connectivity exceptions...</p>}
                        {!connectivityState.loading && connectivityState.error && (
                            <div role="alert" className="text-sm text-red-700 dark:text-red-300 flex items-center gap-3">
                                <span>{connectivityState.error}</span>
                                <button type="button" onClick={() => void loadConnectivity()} className="underline font-bold">Retry</button>
                            </div>
                        )}
                        {!connectivityState.loading && !connectivityState.error && connectivityLogs.map((log: any) => (
                            <div key={log.id} className="p-3 bg-red-50/50 rounded-xl border border-red-100 flex justify-between items-center text-xs group hover:bg-red-50 transition-colors">
                                <div className="flex-1">
                                    <div className="flex items-center gap-2 mb-1">
                                        <span className="font-black text-red-600 uppercase tracking-tighter bg-red-100 px-1.5 py-0.5 rounded">{log.source}</span>
                                        <span className="text-[10px] text-gray-400 font-mono">{formatDateTime(log.created_at)}</span>
                                    </div>
                                    <p className="text-gray-700 font-medium">{log.message}</p>
                                    {log.details?.model && <p className="text-[10px] text-red-400 mt-1 font-mono">Target Model: {log.details.model}</p>}
                                </div>
                                <div className="opacity-0 group-hover:opacity-100 transition-opacity">
                                    <button type="button" className="text-red-600 font-bold hover:underline" onClick={() => alert(JSON.stringify(log.details, null, 2))}>Inspect</button>
                                </div>
                            </div>
                        ))}
                        {!connectivityState.loading && !connectivityState.error && connectivityLogs.length === 0 && (
                            <div className="text-center py-12 text-gray-400 italic text-sm">
                                No connectivity exceptions detected in the last window.
                            </div>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
};
