import React from 'react';
import { RefreshCwIcon, EyeIcon } from '@/components/Icons';
import { AudioPlayer } from '@/components/common/AudioPlayer';

interface CoverAssetStripProps {
  previewUrl: string | null;
  isGeneratingImage: boolean;
  sourceType: string;
  fallbackTitle: string;
  content: string;
  onGenerateImage: (title: string) => void;
}

export const CoverAssetStrip: React.FC<CoverAssetStripProps> = ({
  previewUrl,
  isGeneratingImage,
  sourceType,
  fallbackTitle,
  content,
  onGenerateImage,
}) => {
  const isVideo = Boolean(previewUrl && /\.(mp4|webm)(#.*)?$/i.test(previewUrl));
  const resolvedVideoUrl = previewUrl
    ? previewUrl.replace(/^file:\/\/.*\/(public|frontend_public)\//, '/').split('#')[0]
    : '';

  return (
    <div className="px-6 py-3 border-b dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/60 flex flex-wrap items-center justify-between gap-4 shrink-0">
      <div className="flex items-center gap-3 min-w-0">
        {previewUrl ? (
          <div className="w-32 h-20 rounded-xl overflow-hidden bg-slate-900 border border-slate-200 dark:border-slate-700 shrink-0 relative">
            {isVideo ? (
              <video
                src={resolvedVideoUrl}
                controls
                autoPlay
                muted
                loop
                className="w-full h-full object-cover"
                preload="metadata"
              />
            ) : (
              <img
                src={previewUrl}
                alt="AI Generated Cover"
                className="w-full h-full object-cover"
              />
            )}
          </div>
        ) : (
          <div className="w-32 h-20 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 flex items-center justify-center text-xs text-slate-400 shrink-0">
            尚無配圖
          </div>
        )}
        <div className="min-w-0">
          <p className="text-xs font-bold text-slate-700 dark:text-slate-200 truncate">
            AI 視覺封面與語音預覽
          </p>
          <p className="text-xs text-slate-500 dark:text-slate-400 truncate">
            來源類型：{sourceType.toUpperCase()}
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 shrink-0">
        <button
          type="button"
          onClick={() => onGenerateImage(fallbackTitle)}
          disabled={isGeneratingImage}
          aria-disabled={isGeneratingImage}
          aria-busy={isGeneratingImage}
          className="flex items-center px-3 py-1.5 bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200 rounded-lg text-xs font-bold hover:border-indigo-500 transition-colors disabled:opacity-50"
        >
          {isGeneratingImage ? (
            <RefreshCwIcon className="w-3.5 h-3.5 mr-1.5 animate-spin" />
          ) : (
            <EyeIcon className="w-3.5 h-3.5 mr-1.5" />
          )}
          {isGeneratingImage ? 'Generating...' : 'AI Image'}
        </button>

        <AudioPlayer
          text={content.replace(/!\[.*?\]\(.*?\)/g, '').trim().substring(0, 500) || fallbackTitle}
          scene="marketing_pitch"
          className="shrink-0"
        />
      </div>
    </div>
  );
};
