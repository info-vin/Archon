import React, { useState } from 'react';
import {
  SparklesIcon,
  FileEditIcon,
  CopyIcon,
  CheckCircleIcon,
} from '@/components/Icons';
import { ContentSource } from '../VictoryFeedList';
import { AudioMarkdownRenderer } from '@/components/AudioMarkdownRenderer';
import DiffViewer from '@/components/DiffViewer';
import { CoverAssetStrip } from './CoverAssetStrip';

type HubTab = 'preview' | 'dm' | 'diff';

const TAB_CLASSES: Record<'active' | 'idle', string> = {
  active: 'border-indigo-600 text-indigo-600 dark:text-indigo-400 bg-indigo-50/50 dark:bg-indigo-950/40',
  idle: 'border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200',
};

interface EditorBodyProps {
  activeSource: ContentSource;
  previewUrl: string | null;
  isGeneratingImage: boolean;
  title: string;
  content: string;
  onGenerateImage: (title: string) => void;
  onTitleChange: (value: string) => void;
  onContentChange: (value: string) => void;
  previousContent?: string;
  dmVariant?: string;
  isGeneratingDm?: boolean;
  isDrafting?: boolean;
  onGenerateDm?: () => void;
  onRegenerateWithInstruction?: (instruction: string) => void;
}

export const EditorBody: React.FC<EditorBodyProps> = ({
  activeSource,
  previewUrl,
  isGeneratingImage,
  title,
  content,
  onGenerateImage,
  onTitleChange,
  onContentChange,
  previousContent = '',
  dmVariant = '',
  isGeneratingDm = false,
  isDrafting = false,
  onGenerateDm,
  onRegenerateWithInstruction,
}) => {
  const [activeTab, setActiveTab] = useState<HubTab>('preview');
  const [isRegenOpen, setIsRegenOpen] = useState(false);
  const [isRawEscapeOpen, setIsRawEscapeOpen] = useState(false);
  const [instruction, setInstruction] = useState('');
  const [copiedDm, setCopiedDm] = useState(false);

  const handleRegenSubmit = () => {
    const trimmed = instruction.trim();
    if (!trimmed || !onRegenerateWithInstruction) return;
    onRegenerateWithInstruction(trimmed);
    setInstruction('');
    setIsRegenOpen(false);
  };

  const handleCopyDm = () => {
    if (!dmVariant || !navigator.clipboard?.writeText) return;
    navigator.clipboard.writeText(dmVariant);
    setCopiedDm(true);
    setTimeout(() => setCopiedDm(false), 1800);
  };

  const diffOldCode = previousContent || content;
  const diffNewCode = previousContent ? content : (dmVariant || content);
  const diffLabel = previousContent
    ? '比對：上次生成版本 vs 目前版本'
    : dmVariant
      ? '比對：方案 A（Blog 長文）vs 方案 B（DM / 開發信）'
      : '尚無前後版本或 DM 變體可比對';

  return (
    <div className="flex flex-col flex-1 min-w-0">
      <CoverAssetStrip
        previewUrl={previewUrl}
        isGeneratingImage={isGeneratingImage}
        sourceType={activeSource.type}
        fallbackTitle={title || activeSource.title}
        content={content}
        onGenerateImage={onGenerateImage}
      />

      {/* Variant Switcher & HITL Decision Bar */}
      <div className="px-6 border-b dark:border-slate-800 bg-white dark:bg-slate-900 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div role="tablist" aria-label="產物版本與對比模式" className="flex items-center gap-1 overflow-x-auto scrollbar-hide">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'preview'}
            onClick={() => setActiveTab('preview')}
            className={`px-4 py-3 text-xs font-bold border-b-2 transition-colors whitespace-nowrap ${
              activeTab === 'preview' ? TAB_CLASSES.active : TAB_CLASSES.idle
            }`}
          >
            方案 A：Blog 預覽
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'dm'}
            onClick={() => setActiveTab('dm')}
            className={`px-4 py-3 text-xs font-bold border-b-2 transition-colors whitespace-nowrap ${
              activeTab === 'dm' ? TAB_CLASSES.active : TAB_CLASSES.idle
            }`}
          >
            方案 B：DM / 開發信
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'diff'}
            onClick={() => setActiveTab('diff')}
            className={`px-4 py-3 text-xs font-bold border-b-2 transition-colors whitespace-nowrap ${
              activeTab === 'diff' ? TAB_CLASSES.active : TAB_CLASSES.idle
            }`}
          >
            並排 Diff 比對
          </button>
        </div>

        <div className="flex items-center gap-2 py-2 shrink-0">
          <button
            type="button"
            aria-pressed={isRegenOpen}
            onClick={() => {
              setIsRegenOpen((prev) => !prev);
              setIsRawEscapeOpen(false);
            }}
            className="flex items-center px-3 py-1.5 rounded-lg text-xs font-bold bg-indigo-50 text-indigo-700 hover:bg-indigo-100 dark:bg-indigo-950/60 dark:text-indigo-300 transition-colors"
          >
            <SparklesIcon className="w-3.5 h-3.5 mr-1.5" />
            下指令重生
          </button>

          <button
            type="button"
            aria-pressed={isRawEscapeOpen}
            onClick={() => {
              setIsRawEscapeOpen((prev) => !prev);
              setIsRegenOpen(false);
              if (activeTab !== 'preview') setActiveTab('preview');
            }}
            className="flex items-center px-3 py-1.5 rounded-lg text-xs font-bold border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800 transition-colors"
          >
            <FileEditIcon className="w-3.5 h-3.5 mr-1.5" />
            微調原文
          </button>
        </div>
      </div>

      {/* Collapsible Bar 1: Prompt-to-Regenerate */}
      {isRegenOpen && (
        <div className="px-6 py-3 bg-indigo-50/50 dark:bg-indigo-950/30 border-b dark:border-slate-800 flex flex-col sm:flex-row gap-2 items-stretch sm:items-center">
          <input
            type="text"
            aria-label="Revision instruction"
            placeholder="輸入修改指令（例：語氣更口語，補上 14 天上線案例與 ROI 表格）"
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            className="flex-1 min-w-0 px-3 py-2 text-xs rounded-lg border border-indigo-200 dark:border-slate-700 bg-white dark:bg-slate-900 dark:text-white outline-none focus:ring-2 focus:ring-indigo-500"
          />
          <button
            type="button"
            onClick={handleRegenSubmit}
            disabled={isDrafting || !instruction.trim()}
            className="px-4 py-2 rounded-lg text-xs font-bold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-50 transition-colors shrink-0"
          >
            {isDrafting ? '重生中...' : '執行重生'}
          </button>
        </div>
      )}

      {/* Collapsible Bar 2: Raw-Text Last-Mile Escape Hatch (Hidden by default) */}
      {isRawEscapeOpen && (
        <div className="px-6 py-4 bg-amber-50/40 dark:bg-slate-950 border-b dark:border-slate-800 space-y-3">
          <div className="flex items-center justify-between text-xs">
            <span className="font-bold text-amber-700 dark:text-amber-400">
              純文字微調逃生門（僅修正錯字、人名或報價）
            </span>
            <button
              type="button"
              onClick={() => setIsRawEscapeOpen(false)}
              className="text-xs font-semibold text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
            >
              收合並預覽
            </button>
          </div>
          <input
            type="text"
            placeholder="Article Title..."
            value={title}
            onChange={(e) => onTitleChange(e.target.value)}
            aria-label="Article title"
            className="w-full px-3 py-2 text-sm font-bold rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 dark:text-white outline-none focus:ring-2 focus:ring-indigo-500"
          />
          <textarea
            placeholder="Markdown content..."
            rows={10}
            value={content}
            onChange={(e) => onContentChange(e.target.value)}
            aria-label="Article content"
            className="w-full px-3 py-2 text-xs font-mono leading-relaxed rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 dark:text-slate-200 outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex-1 p-6 md:p-10 max-w-4xl mx-auto w-full min-w-0">
        {activeTab === 'preview' && (
          <article className="space-y-4">
            <h2 className="text-2xl md:text-3xl font-black text-slate-900 dark:text-white truncate">
              {title || '尚未命名行銷資產'}
            </h2>
            {content.trim() ? (
              <AudioMarkdownRenderer content={content} />
            ) : (
              <div className="p-8 rounded-2xl border border-dashed border-slate-200 dark:border-slate-700 text-center space-y-2">
                <p className="text-sm font-semibold text-slate-600 dark:text-slate-300">
                  此來源尚未生成長文草稿
                </p>
                <p className="text-xs text-slate-400">
                  請點擊右下角「AI Command Center」或上方「下指令重生」一鍵產出完整方案。
                </p>
              </div>
            )}
          </article>
        )}

        {activeTab === 'dm' && (
          <div className="space-y-4">
            {dmVariant ? (
              <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-950/50 p-6 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b dark:border-slate-800 pb-3">
                  <span className="text-xs font-bold text-indigo-600 dark:text-indigo-400">
                    配對開發信 / LinkedIn DM（SalesPitchGenerator）
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={handleCopyDm}
                      className="flex items-center px-3 py-1.5 rounded-lg text-xs font-bold border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200"
                    >
                      {copiedDm ? (
                        <CheckCircleIcon className="w-3.5 h-3.5 mr-1.5 text-emerald-500" />
                      ) : (
                        <CopyIcon className="w-3.5 h-3.5 mr-1.5" />
                      )}
                      {copiedDm ? '已複製' : '複製 DM'}
                    </button>
                    {onGenerateDm && (
                      <button
                        type="button"
                        onClick={onGenerateDm}
                        disabled={isGeneratingDm}
                        className="flex items-center px-3 py-1.5 rounded-lg text-xs font-bold bg-indigo-600 text-white disabled:opacity-50"
                      >
                        {isGeneratingDm ? '生成中...' : '重新生成 DM'}
                      </button>
                    )}
                  </div>
                </div>
                <AudioMarkdownRenderer content={dmVariant} />
              </div>
            ) : (
              <div className="p-8 rounded-2xl border border-dashed border-slate-200 dark:border-slate-700 text-center space-y-4">
                <p className="text-sm font-semibold text-slate-700 dark:text-slate-200">
                  尚未生成配對 DM / 業務開發信
                </p>
                {onGenerateDm && (
                  <button
                    type="button"
                    onClick={onGenerateDm}
                    disabled={isGeneratingDm}
                    className="inline-flex items-center px-4 py-2 rounded-xl text-xs font-bold bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-50 transition-colors"
                  >
                    <SparklesIcon className="w-4 h-4 mr-2" />
                    {isGeneratingDm ? '生成中...' : '一鍵生成配對 DM / 開發信'}
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {activeTab === 'diff' && (
          <div className="space-y-3">
            <p className="text-xs font-semibold text-slate-500 dark:text-slate-400">{diffLabel}</p>
            <DiffViewer oldCode={diffOldCode} newCode={diffNewCode} splitView={true} />
          </div>
        )}
      </div>
    </div>
  );
};
