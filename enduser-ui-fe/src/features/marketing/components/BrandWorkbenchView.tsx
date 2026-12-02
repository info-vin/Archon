import React, { useState } from 'react';
import { ContentSource } from './VictoryFeedList';
import { ContentWorkbench } from './ContentWorkbench';
import { MarketingIngestion } from './MarketingIngestion';
import {
    LayoutIcon, XIcon, RefreshCwIcon, SparklesIcon
} from '../../../components/Icons';

type SourceFilter = 'all' | 'blog' | 'lead';

const FILTER_PILL_CLASSES: Record<'active' | 'idle', string> = {
    active: 'bg-indigo-600 text-white border-indigo-600',
    idle: 'bg-white text-slate-600 border-slate-200 hover:border-indigo-300',
};

const SOURCE_BADGE_CLASSES: Record<string, string> = {
    lead: 'bg-emerald-100 text-emerald-700',
    blog: 'bg-blue-100 text-blue-700',
    task: 'bg-amber-100 text-amber-700',
};

interface BrandWorkbenchViewProps {
    sources: ContentSource[];
    activeSource: ContentSource | null;
    contextData: any;
    isLoadingSources: boolean;
    isLoadingContext: boolean;
    isDrafting: boolean;
    isSidebarOpen: boolean;
    setIsSidebarOpen: (val: boolean) => void;
    workbenchTitle: string;
    setWorkbenchTitle: (val: string) => void;
    workbenchContent: string;
    setWorkbenchContent: (val: string) => void;
    workbenchImageUrl?: string;
    previousContent?: string;
    dmVariant?: string;
    isGeneratingDm?: boolean;
    handleSelectSource: (source: ContentSource) => void;
    handleMagicDraft: (topic: string, config?: any) => void;
    handleRegenerateWithInstruction?: (instruction: string) => void;
    handleGenerateDmVariant?: () => void;
    handleNewPost?: () => void;
    handleSaveWorkbench: () => void;
    handlePublishWorkbench: (data: { title: string, content: string }) => void;
    handleGenerateImage: (style: string) => void;
    isGeneratingLogo: boolean;
}

export const BrandWorkbenchView: React.FC<BrandWorkbenchViewProps> = ({
    sources, activeSource, contextData,
    isLoadingSources, isLoadingContext, isDrafting,
    isSidebarOpen, setIsSidebarOpen,
    workbenchTitle, setWorkbenchTitle, workbenchContent, setWorkbenchContent,
    workbenchImageUrl, previousContent, dmVariant, isGeneratingDm,
    handleSelectSource, handleMagicDraft, handleRegenerateWithInstruction, handleGenerateDmVariant,
    handleNewPost, handleSaveWorkbench, handlePublishWorkbench,
    handleGenerateImage, isGeneratingLogo
}) => {
    const [sourceFilter, setSourceFilter] = useState<SourceFilter>('all');

    const filteredSources = sourceFilter === 'all'
        ? sources
        : sources.filter((source) => source.type === sourceFilter);

    return (
        <div className="flex h-full relative font-sans">
            {/* Workbench Side Nav */}
            <aside className={`${isSidebarOpen ? 'w-80' : 'w-0'} bg-white border-r transition-all duration-300 flex flex-col shrink-0 relative overflow-hidden`}>
                <div className="p-4 border-b shrink-0 space-y-3 bg-slate-50/50">
                    <div className="flex justify-between items-center gap-2">
                        <h2 className="font-bold text-slate-800 flex items-center gap-2 truncate">
                            <LayoutIcon className="w-4 h-4 text-indigo-600 shrink-0" />
                            <span>AI 資產庫 ({filteredSources.length})</span>
                        </h2>
                        <div className="flex items-center gap-2 shrink-0">
                            {isLoadingSources && <RefreshCwIcon className="w-4 h-4 animate-spin text-indigo-400" />}
                            {handleNewPost && (
                                <button
                                    type="button"
                                    onClick={handleNewPost}
                                    className="inline-flex items-center px-2.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold transition-colors"
                                >
                                    <SparklesIcon className="w-3.5 h-3.5 mr-1" />
                                    新增 AI 方案
                                </button>
                            )}
                        </div>
                    </div>

                    <div role="group" aria-label="篩選來源類型" className="flex items-center gap-1.5 w-full overflow-x-auto scrollbar-hide">
                        {(['all', 'blog', 'lead'] as const).map((filterKey) => (
                            <button
                                key={filterKey}
                                type="button"
                                aria-pressed={sourceFilter === filterKey}
                                onClick={() => setSourceFilter(filterKey)}
                                className={`px-2.5 py-1 rounded-md text-xs font-bold border transition-colors whitespace-nowrap ${
                                    sourceFilter === filterKey ? FILTER_PILL_CLASSES.active : FILTER_PILL_CLASSES.idle
                                }`}
                            >
                                {filterKey === 'all' ? '全部' : filterKey === 'blog' ? 'Blog' : 'Lead'}
                            </button>
                        ))}
                    </div>
                </div>
                <div className="flex-1 overflow-y-auto p-4 space-y-3">
                    <MarketingIngestion />
                    <div className="space-y-2">
                        {filteredSources.map((source) => (
                            <button
                                type="button"
                                key={`${source.type}-${source.id}`}
                                onClick={() => handleSelectSource(source)}
                                className={`w-full text-left p-4 rounded-xl border cursor-pointer transition-all ${
                                    activeSource?.id === source.id
                                        ? 'bg-indigo-50 border-indigo-200 shadow-sm ring-1 ring-indigo-100'
                                        : 'bg-white border-slate-100 hover:border-indigo-100'
                                }`}
                            >
                                <div className="flex justify-between items-start mb-1">
                                    <span className={`text-xs font-black px-1.5 py-0.5 rounded uppercase tracking-tighter ${
                                        SOURCE_BADGE_CLASSES[source.type] || SOURCE_BADGE_CLASSES.task
                                    }`}>
                                        {source.type}
                                    </span>
                                    {source.score ? <span className="text-xs font-bold text-indigo-600">AI {source.score}%</span> : null}
                                </div>
                                <h4 className="font-bold text-slate-800 text-sm line-clamp-1">{source.title}</h4>
                                <p className="text-xs text-slate-400 mt-1 line-clamp-2 leading-relaxed">{source.summary}</p>
                            </button>
                        ))}
                    </div>
                </div>
            </aside>

            {/* Main Workbench Area */}
            <section className="flex-1 min-w-0 flex flex-col bg-white overflow-hidden">
                <ContentWorkbench
                    activeSource={activeSource}
                    contextData={contextData}
                    isDrafting={isDrafting}
                    isLoadingContext={isLoadingContext}
                    onDraft={handleMagicDraft}
                    onGenerateImage={handleGenerateImage}
                    onSave={handleSaveWorkbench}
                    onPublish={handlePublishWorkbench}
                    title={workbenchTitle}
                    content={workbenchContent}
                    imageUrl={workbenchImageUrl}
                    onTitleChange={setWorkbenchTitle}
                    onContentChange={setWorkbenchContent}
                    previousContent={previousContent}
                    dmVariant={dmVariant}
                    isGeneratingDm={isGeneratingDm}
                    onGenerateDm={handleGenerateDmVariant}
                    onRegenerateWithInstruction={handleRegenerateWithInstruction}
                    onNewAiDraft={handleNewPost}
                    isGeneratingImage={isGeneratingLogo}
                />
            </section>

            {/* Sidebar Toggle */}
            <button
                type="button"
                onClick={() => setIsSidebarOpen(!isSidebarOpen)}
                className="absolute left-0 bottom-10 z-30 bg-indigo-600 text-white p-2 rounded-r-lg shadow-lg hover:bg-indigo-700 transition-all transform hover:scale-110 active:scale-95"
                aria-label={isSidebarOpen ? "Close sidebar" : "Open sidebar"}
            >
                {isSidebarOpen ? <XIcon className="w-4 h-4" /> : <LayoutIcon className="w-4 h-4" />}
            </button>
        </div>
    );
};
