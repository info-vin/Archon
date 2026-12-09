import React, { useState, useEffect } from 'react';
import { 
    AlertTriangleIcon,
    ShieldCheckIcon, DatabaseIcon,
    GitCommitIcon,
    DollarSignIcon, ClockIcon,
    RefreshCwIcon
} from '../components/Icons';

import { IntegrityAnalysis } from '../features/manager/components/IntegrityAnalysis.tsx';

import { useManagerNexusStats, MetricCategory } from '../features/manager/hooks/useManagerNexusStats';
import { Skeleton } from '../components/Skeleton';
import { DetailSection } from '../features/manager/components/DetailSection';
import { ResourceAudit } from '../features/manager/components/ResourceAudit';
import { CollabMatrix } from '../features/manager/components/CollabMatrix';
import { SentinelRadar } from '../features/manager/components/SentinelRadar';
import { KnowledgeROI } from '../features/manager/components/KnowledgeROI';
import { SlaReliability } from '../features/manager/components/SlaReliability';

// Nexus Components
import { NexusHeader } from '../features/manager/components/nexus/NexusHeader';
import { NexusFooter } from '../features/manager/components/nexus/NexusFooter';
import { NexusHUD } from '../features/manager/components/nexus/NexusHUD';
import { EthicsAuditPanel } from '../features/manager/components/nexus/EthicsAuditPanel';
import { NexusSpecPanel } from '../features/manager/components/nexus/NexusSpecPanel';
import { NexusEmptyState } from '../features/manager/components/nexus/NexusEmptyState';
import { ExecutiveMonthlyBriefing } from '../features/manager/components/ExecutiveMonthlyBriefing';

// --- Components ---

export const ManagerNexus: React.FC = () => {
    const [activeMetric, setActiveMetric] = useState<MetricCategory>('integrity');
    const [isMaximized, setIsMaximized] = useState(false);
    const [isSpecOpen, setIsSpecOpen] = useState(false);
    const [specContent, setSpecContent] = useState('');

    const {
        loading,
        loadError,
        processingId,
        overview, healthTrend, approvals, alerts, aiStats,
        businessRisks, collabSynergy,
        slaReliability, ethicsAudit, knowledgeRoi,
        rules, rulesMeta, isSavingRules, totalRuleWeight,
        fetchData, handleDispatch, handleApprovePrompt, handleRebuildIndex,
        handleRuleChange, handleSaveRules
    } = useManagerNexusStats();

    useEffect(() => {
        fetch('/docs/nexus-spec.md')
            .then(res => res.text())
            .then(setSpecContent)
            .catch(err => console.error("Failed to load specs:", err));
    }, []);

    // --- Renders ---

    const renderDetail = () => {
        switch (activeMetric) {
            case 'integrity':
                return (
                    <DetailSection 
                        title="System Integrity Analysis" 
                        subtitle="RAG Vector Quality & Node Alignment (30D)" 
                        icon={<ShieldCheckIcon className="w-5 h-5 text-indigo-600"/>}
                        isMaximized={isMaximized}
                        onToggleMaximize={() => setIsMaximized(!isMaximized)}
                    >
                        <IntegrityAnalysis healthTrend={healthTrend} isMaximized={isMaximized} />
                    </DetailSection>
                );

            case 'resources':
                return (
                    <DetailSection 
                        title="Synergy & Resource Audit" 
                        subtitle="Human-Bot Collaboration Window & Budget Burn-up" 
                        icon={<DollarSignIcon className="w-5 h-5 text-indigo-600"/>}
                        isMaximized={isMaximized}
                        onToggleMaximize={() => setIsMaximized(!isMaximized)}
                    >
                        <ResourceAudit aiStats={aiStats} isMaximized={isMaximized} />
                    </DetailSection>
                );

            case 'risk_ethics':
                return (
                    <DetailSection title="Risk & Ethics Radar" subtitle="Business Logic Defense & Compliance Center" icon={<AlertTriangleIcon className="w-5 h-5 text-indigo-600"/>}>
                        <div className="space-y-8">
                            <SentinelRadar 
                                businessRisks={businessRisks}
                                processingId={processingId}
                                handleDispatch={handleDispatch}
                                rules={rules}
                                rulesMeta={rulesMeta}
                                isSavingRules={isSavingRules}
                                totalRuleWeight={totalRuleWeight}
                                handleRuleChange={handleRuleChange}
                                handleSaveRules={handleSaveRules}
                            />
                            <EthicsAuditPanel
                                ethicsAudit={ethicsAudit}
                                handleDispatch={handleDispatch}
                                handleApprovePrompt={handleApprovePrompt}
                                processingId={processingId}
                            />
                        </div>
                    </DetailSection>
                );

            case 'collab':
                return (
                    <DetailSection title="Collab Synergy" subtitle="Cross-Department Momentum (9x9)" icon={<GitCommitIcon className="w-5 h-5 text-indigo-600"/>}>
                        <CollabMatrix collabSynergy={collabSynergy} />
                    </DetailSection>
                );

            case 'graph':
                return (
                    <DetailSection title="Intelligence ROI & Graph" subtitle="60-Day Conversion Analysis (Bi-weekly)" icon={<DatabaseIcon className="w-5 h-5 text-indigo-600"/>}>
                        <KnowledgeROI knowledgeRoi={knowledgeRoi} handleRebuildIndex={handleRebuildIndex} processingId={processingId} />
                    </DetailSection>
                );

            case 'velocity':
                return (
                    <DetailSection title="SLA Reliability" subtitle="6-Month Strategic Trend (Bi-weekly)" icon={<ClockIcon className="w-5 h-5 text-indigo-600"/>}>
                        <SlaReliability slaReliability={slaReliability} />
                    </DetailSection>
                );

            default:
                return <NexusEmptyState />;
        }
    };


    return (
        <div className="p-4 md:p-8 pb-32 max-w-7xl mx-auto space-y-8 h-full flex-1 overflow-y-auto bg-gray-50/50 font-sans nexus-font-scope" style={{fontFamily: "'Inter', sans-serif"}}>
             <NexusHeader 
                onOpenSpec={() => setIsSpecOpen(true)} 
                dailyData={{
                    staleLeads: alerts?.length || 0,
                    pendingApprovals: (approvals?.blogs?.length || 0) + (approvals?.leads?.length || 0)
                }}
            />
            {/* HUD Grid */}
            <NexusHUD
                activeMetric={activeMetric}
                setActiveMetric={setActiveMetric}
                loading={loading}
                overview={overview}
                alerts={alerts}
                ethicsAudit={ethicsAudit}
                collabSynergy={collabSynergy}
                knowledgeRoi={knowledgeRoi}
                slaReliability={slaReliability}
            />

            {loadError && !loading && (
                <div role="alert" className="bg-rose-50 border border-rose-200 text-rose-800 rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                    <div>
                        <p className="font-semibold">Nexus 雲端指標載入失敗</p>
                        <p className="text-sm text-rose-700">{loadError}</p>
                    </div>
                    <button
                        type="button"
                        onClick={fetchData}
                        className="px-4 py-2 rounded-xl bg-rose-600 text-white text-sm font-medium hover:bg-rose-700 transition-colors self-start sm:self-auto"
                    >
                        重新載入
                    </button>
                </div>
            )}

            {!loading && !loadError && (
                <ExecutiveMonthlyBriefing
                    overview={overview}
                    aiStats={aiStats}
                    knowledgeRoi={knowledgeRoi}
                    slaReliability={slaReliability}
                    alerts={alerts}
                    approvals={approvals}
                />
            )}

            {/* Dynamic Detail Area */}
            <div className="min-h-[400px]">
                {loading ? (
                    <DetailSection title="Loading Datacore..." subtitle="Synchronizing metrics from nodes..." icon={<RefreshCwIcon className="w-5 h-5 text-gray-400 animate-spin"/>}>
                        <div className="bg-white/80 rounded-3xl p-6 h-[400px] flex gap-4 w-full">
                            <Skeleton className="w-1/3 h-full rounded-2xl" />
                            <div className="w-2/3 flex flex-col gap-4">
                                <Skeleton className="w-full h-1/2 rounded-2xl" />
                                <Skeleton className="w-full h-1/2 rounded-2xl" />
                            </div>
                        </div>
                    </DetailSection>
                ) : (
                    renderDetail()
                )}
            </div>

            <NexusFooter />

            {/* Nexus Spec Slide-over Panel */}
            <NexusSpecPanel
                isOpen={isSpecOpen}
                onClose={() => setIsSpecOpen(false)}
                specContent={specContent}
            />
        </div>
    );
};

export default ManagerNexus;
