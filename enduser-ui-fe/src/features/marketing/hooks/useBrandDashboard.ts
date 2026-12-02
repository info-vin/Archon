import { useState, useCallback } from 'react';
import { api } from '../../../services/api';
import { BlogPost } from '../../../types';

export const useBrandDashboard = (authorName?: string) => {
    const [posts, setPosts] = useState<BlogPost[]>([]);
    const [trendsData, setTrendsData] = useState<any>(null);
    const [logoSvg, setLogoSvg] = useState<string | null>(null);
    const [isGeneratingLogo, setIsGeneratingLogo] = useState(false);
    const [loading, setLoading] = useState(true);

    const loadData = useCallback(async () => {
        setLoading(true);
        try {
            const results = await Promise.allSettled([
                api.getBlogPosts(),
                api.getMarketingTrends(),
            ]);
            if (typeof window !== 'undefined') {
                if (results[0].status === 'fulfilled') setPosts(results[0].value);
                if (results[1].status === 'fulfilled') setTrendsData(results[1].value);
            }
        } catch (err) {
            console.error('Failed to load brand data:', err);
        } finally {
            if (typeof window !== 'undefined') setLoading(false);
        }
    }, []);

    const handleDeletePost = async (id: string) => {
        if (!window.confirm('Are you sure you want to delete this post?')) return;
        try {
            await api.deleteBlogPost(id);
            setPosts((prev) => prev.filter((p) => p.id !== id));
        } catch (err: any) {
            alert(`Delete failed: ${err.message}`);
        }
    };

    const updatePostStatus = async (id: string, newStatus: BlogPost['status']) => {
        try {
            await api.updateBlogPostStatus(id, newStatus);
            setPosts((prev) => prev.map((p) => (p.id === id ? { ...p, status: newStatus } : p)));
        } catch {
            alert('Status update failed');
        }
    };

    const handleSavePost = async (postData: any, postId?: string) => {
        try {
            if (postId) {
                const updatedPost = await api.updateBlogPost(postId, postData);
                setPosts((prev) => prev.map((p) => (p.id === postId ? updatedPost : p)));
            } else {
                const newPostData = {
                    ...postData,
                    authorName: authorName || 'Marketing Bot',
                    publishDate: new Date().toISOString(),
                };
                const newPost = await api.createBlogPost(newPostData);
                setPosts((prev) => [newPost, ...prev]);
            }
            loadData();
        } catch (error: any) {
            alert(`Failed to save post: ${error.message}`);
        }
    };

    return {
        posts,
        trendsData,
        loading,
        logoSvg,
        setLogoSvg,
        isGeneratingLogo,
        setIsGeneratingLogo,
        loadData,
        handleDeletePost,
        updatePostStatus,
        handleSavePost,
    };
};
