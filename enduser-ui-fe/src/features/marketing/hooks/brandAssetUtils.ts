import { BlogPost } from '../../../types';
import { ContentSource } from '../components/VictoryFeedList';

export const PLACEHOLDER_IMAGE = '/placeholder-blog.jpg';
export const DEFAULT_DM_ROLE = 'Target Decision Maker';
export const DEFAULT_DM_COMPANY = 'Target Account';

export function resolveCoverImageUrl(content: string, fallbackUrl?: string | null): string | null {
  if (content) {
    const match = content.match(/!\[.*?\]\((.*?)\)/);
    if (match && match[1]) {
      return match[1];
    }
  }
  if (fallbackUrl && fallbackUrl !== PLACEHOLDER_IMAGE) {
    return fallbackUrl;
  }
  return null;
}

export function mapBlogPostsToSources(posts: BlogPost[]): ContentSource[] {
  return posts.map((post) => ({
    id: post.id,
    type: 'blog' as const,
    title: post.title || 'Untitled',
    score: post.ai_score || 0,
    summary: post.excerpt || '',
    date: post.publishDate || new Date().toISOString(),
    review_notes: post.review_notes,
    ai_score: post.ai_score,
    status: post.status,
  }));
}

export function cleanAIImageReference(
  content: string,
  currentImageUrl: string
): { cleanContent: string; extractedUrl: string } {
  let extractedUrl = currentImageUrl;
  const imgRegex = /!\[.*?\]\((.*?)\)/g;
  const match = imgRegex.exec(content);
  if (match && match[1]) {
    extractedUrl = match[1];
  }
  const cleanContent = content.replace(imgRegex, '').trim();
  return { cleanContent, extractedUrl };
}

export function readDraftStorage(sourceId: string): {
  title: string;
  content: string;
  imageUrl: string;
} {
  if (typeof localStorage === 'undefined') {
    return { title: '', content: '', imageUrl: PLACEHOLDER_IMAGE };
  }
  return {
    title: localStorage.getItem(`draft_title_${sourceId}`) || '',
    content: localStorage.getItem(`draft_content_${sourceId}`) || '',
    imageUrl: localStorage.getItem(`draft_image_${sourceId}`) || PLACEHOLDER_IMAGE,
  };
}

export function writeDraftStorage(
  sourceId: string,
  title: string,
  content: string,
  imageUrl: string
): void {
  if (typeof localStorage === 'undefined') return;
  localStorage.setItem(`draft_title_${sourceId}`, title);
  localStorage.setItem(`draft_content_${sourceId}`, content);
  localStorage.setItem(`draft_image_${sourceId}`, imageUrl);
}
