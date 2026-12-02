import React, { useState } from 'react';
import {
  EyeIcon,
  SparklesIcon
} from '@/components/Icons';

import {
  ContentWorkbenchProps,
  useWorkbenchLogic,
  WorkbenchHeader,
  SourceContextPane,
  CharlieFeedbackBanner,
  EditorBody,
  AICommandCenter
} from './workbench';

export const ContentWorkbench: React.FC<ContentWorkbenchProps> = ({
  activeSource,
  contextData,
  isLoadingContext,
  onDraft,
  onGenerateImage,
  onPublish,
  onSave,
  isDrafting,
  isGeneratingImage,
  title,
  content,
  imageUrl,
  onTitleChange,
  onContentChange,
  previousContent,
  dmVariant,
  isGeneratingDm,
  onGenerateDm,
  onRegenerateWithInstruction,
  onNewAiDraft,
  usedPrompt,
  feedback,
  aiScore
}) => {
  const [isContextOpen, setIsContextOpen] = useState(true);
  const [promptCenterOpen, setPromptCenterOpen] = useState(false);

  const {
    promptTab,
    setPromptTab,
    config,
    setConfig,
    toggleItem,
    getTempPromptPreview,
    getPreviewImage
  } = useWorkbenchLogic({
    activeSource,
    usedPrompt,
    content,
    imageUrl,
  });

  const handleDraftExecute = () => {
    if (activeSource) {
      onDraft(activeSource.title, {
        ...config,
        enable_web_research: config.enableWebSearch
      });
      // Keep panel open to show feedback if needed, or close based on UX
    }
  };

  const handleSave = () => {
    onSave();
  };

  if (!activeSource) {
    return (
      <div className="h-full flex items-center justify-center bg-slate-50 dark:bg-slate-950 text-slate-400 p-6">
        <div className="text-center font-sans space-y-4 max-w-md">
          <EyeIcon className="w-12 h-12 mx-auto opacity-30" />
          <p className="text-sm text-slate-600 dark:text-slate-300">
            請從左側選取行銷信號，或直接一鍵建立 AI 多方案資產包。
          </p>
          <button
            type="button"
            onClick={() => (onNewAiDraft ? onNewAiDraft() : setPromptCenterOpen(true))}
            className="inline-flex items-center px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold shadow-sm transition-colors"
          >
            <SparklesIcon className="w-4 h-4 mr-2" />
            AI 一鍵生成行銷方案
          </button>
        </div>
      </div>
    );
  }

  const previewUrl = getPreviewImage();

  return (
    <div className="h-full flex flex-col bg-white dark:bg-slate-900 font-sans relative overflow-hidden">
      {/* Header */}
      <WorkbenchHeader
        activeSource={activeSource}
        title={title}
        content={content}
        onSave={handleSave}
        onPublish={onPublish}
      />

      {/* Visual Feedback Banner (Charlie's Instructions) */}
      <CharlieFeedbackBanner
        feedback={feedback}
        aiScore={aiScore}
        activeSource={activeSource}
      />

      {/* Main Layout Area: Split View */}
      <div className="flex-1 min-w-0 flex overflow-hidden relative">
        
        {/* Left Pane: Source Context (Collapsible) */}
        <SourceContextPane
          isContextOpen={isContextOpen}
          isLoadingContext={isLoadingContext}
          contextData={contextData}
          onToggleContext={() => setIsContextOpen(!isContextOpen)}
        />

        {/* Right Pane: Editor战場 */}
        <div className="flex-1 min-w-0 flex flex-col relative bg-white dark:bg-slate-900 overflow-y-auto custom-scrollbar">
          
          <EditorBody
            activeSource={activeSource}
            previewUrl={previewUrl}
            isGeneratingImage={isGeneratingImage}
            title={title}
            content={content}
            onGenerateImage={onGenerateImage}
            onTitleChange={onTitleChange}
            onContentChange={onContentChange}
            previousContent={previousContent}
            dmVariant={dmVariant}
            isGeneratingDm={isGeneratingDm}
            isDrafting={isDrafting}
            onGenerateDm={onGenerateDm}
            onRegenerateWithInstruction={onRegenerateWithInstruction}
          />

          {/* Floating AI Command Center Trigger */}
          <div className="fixed bottom-8 right-8 flex flex-col gap-4 z-50">
            <button
              type="button"
              onClick={() => setPromptCenterOpen(true)}
              className="w-16 h-16 bg-indigo-600 hover:bg-indigo-700 text-white rounded-2xl shadow-2xl flex items-center justify-center transition-all hover:scale-110 active:scale-95 group relative"
              aria-label="Open AI Command Center"
              title="Open AI Command Center"
            >
              <SparklesIcon className="w-8 h-8 group-hover:rotate-12 transition-transform" />
              <div className="absolute -top-2 -right-2 w-5 h-5 bg-red-500 rounded-full border-2 border-white flex items-center justify-center text-[10px] font-black" aria-hidden="true">!</div>
            </button>
          </div>

          {/* UNIFIED PROMPT CENTER (Drawer/Overlay) */}
          <AICommandCenter
            promptCenterOpen={promptCenterOpen}
            setPromptCenterOpen={setPromptCenterOpen}
            promptTab={promptTab}
            setPromptTab={setPromptTab}
            config={config}
            setConfig={setConfig}
            toggleItem={toggleItem}
            usedPrompt={usedPrompt}
            getTempPromptPreview={getTempPromptPreview}
            handleDraftExecute={handleDraftExecute}
            isDrafting={isDrafting}
          />
        </div>
      </div>
    </div>
  );
};
