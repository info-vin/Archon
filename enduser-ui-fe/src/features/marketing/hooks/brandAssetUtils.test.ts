import { describe, it, expect, beforeEach } from 'vitest';
import {
  PLACEHOLDER_IMAGE,
  resolveCoverImageUrl,
  mapBlogPostsToSources,
  cleanAIImageReference,
  readDraftStorage,
  writeDraftStorage,
} from './brandAssetUtils';

describe('brandAssetUtils', () => {
  beforeEach(() => {
    if (typeof localStorage !== 'undefined') {
      localStorage.clear();
    }
  });

  it('resolves cover image from Markdown first, then valid fallback URL, suppressing placeholder', () => {
    expect(resolveCoverImageUrl('![Hero](https://img.test/hero.png)\n\nBody', 'https://img.test/old.png')).toBe(
      'https://img.test/hero.png'
    );
    expect(resolveCoverImageUrl('Body without markdown image', 'https://img.test/saved.png')).toBe(
      'https://img.test/saved.png'
    );
    expect(resolveCoverImageUrl('Body without markdown image', PLACEHOLDER_IMAGE)).toBeNull();
    expect(resolveCoverImageUrl('', null)).toBeNull();
  });

  it('maps BlogPost items to ContentSource entries cleanly', () => {
    const sources = mapBlogPostsToSources([
      {
        id: 'b1',
        title: 'AI Audit',
        excerpt: 'Summary',
        content: 'Body',
        publishDate: '2026-12-01',
        status: 'review',
        authorName: 'Bob',
        imageUrl: '',
        ai_score: 94,
      },
    ]);

    expect(sources).toEqual([
      {
        id: 'b1',
        type: 'blog',
        title: 'AI Audit',
        score: 94,
        summary: 'Summary',
        date: '2026-12-01',
        review_notes: undefined,
        ai_score: 94,
        status: 'review',
      },
    ]);
  });

  it('extracts and strips markdown image tags in cleanAIImageReference', () => {
    const result = cleanAIImageReference('![Alt](https://cdn.test/a.png)\n\nHello world', PLACEHOLDER_IMAGE);
    expect(result.extractedUrl).toBe('https://cdn.test/a.png');
    expect(result.cleanContent).toBe('Hello world');

    const noImage = cleanAIImageReference('Plain text only', 'https://cdn.test/existing.png');
    expect(noImage.extractedUrl).toBe('https://cdn.test/existing.png');
    expect(noImage.cleanContent).toBe('Plain text only');
  });

  it('persists and reads draft fields via storage helpers', () => {
    writeDraftStorage('src-1', 'Title 1', 'Body 1', 'https://img.test/1.png');
    expect(readDraftStorage('src-1')).toEqual({
      title: 'Title 1',
      content: 'Body 1',
      imageUrl: 'https://img.test/1.png',
    });
    expect(readDraftStorage('missing-id')).toEqual({
      title: '',
      content: '',
      imageUrl: PLACEHOLDER_IMAGE,
    });
  });
});
