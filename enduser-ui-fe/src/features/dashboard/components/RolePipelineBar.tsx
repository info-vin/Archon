import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '@/services/api';

interface RolePipelineBarProps {
  role?: string;
  scopeFilter: 'all' | 'sales' | 'marketing';
  onPrimarySettled?: () => void;
}

interface LeadRow {
  id: string;
  company_name?: string;
  job_title?: string;
  status?: string;
  enrichment_score?: number;
  is_stalled?: boolean;
  stalled_days?: number | null;
  stalled_threshold_days?: number | null;
}

interface BlogRow {
  id: string;
  title?: string;
  status?: string;
  ai_score?: number | null;
  review_notes?: string | null;
}

export const RolePipelineBar: React.FC<RolePipelineBarProps> = ({ role, scopeFilter, onPrimarySettled }) => {
  const normalizedRole = (role || '').toLowerCase();
  const isManagerOrAdmin = normalizedRole === 'manager' || normalizedRole === 'system_admin' || normalizedRole === 'admin';
  const showSales = normalizedRole === 'sales' || (isManagerOrAdmin && (scopeFilter === 'all' || scopeFilter === 'sales'));
  const showMarketing = normalizedRole === 'marketing' || (isManagerOrAdmin && (scopeFilter === 'all' || scopeFilter === 'marketing'));

  const [leads, setLeads] = useState<LeadRow[] | null>(null);
  const [leadsLoading, setLeadsLoading] = useState(false);
  const [leadsError, setLeadsError] = useState<string | null>(null);
  const [blogs, setBlogs] = useState<BlogRow[] | null>(null);
  const [blogsLoading, setBlogsLoading] = useState(false);
  const [blogsError, setBlogsError] = useState<string | null>(null);
  const [visitCount, setVisitCount] = useState<number | null>(null);
  const [visitLoadError, setVisitLoadError] = useState<string | null>(null);
  const [visitError, setVisitError] = useState<string | null>(null);
  const [expandSales, setExpandSales] = useState(false);
  const [expandBlogs, setExpandBlogs] = useState(false);
  const [updatingLeadId, setUpdatingLeadId] = useState<string | null>(null);

  const loadLeads = useCallback(async (isActive: () => boolean = () => true) => {
    if (!showSales || typeof api.getLeads !== 'function') return;
    setLeadsLoading(true);
    setLeadsError(null);
    try {
      const rows = await api.getLeads({ pipeline: true });
      if (!isActive()) return;
      if (!Array.isArray(rows)) throw new Error('Invalid leads payload');
      setLeads(rows as LeadRow[]);
    } catch {
      if (!isActive()) return;
      setLeads(null);
      setLeadsError('商機資料載入失敗');
    } finally {
      if (isActive()) setLeadsLoading(false);
    }
  }, [showSales]);

  const loadVisitLogs = useCallback(async (isActive: () => boolean = () => true) => {
    if (!showSales || typeof api.getVisitLogs !== 'function') return;
    setVisitLoadError(null);
    try {
      const rows = await api.getVisitLogs();
      if (!isActive()) return;
      if (!Array.isArray(rows)) throw new Error('Invalid visit logs payload');
      setVisitCount(rows.length);
    } catch {
      if (!isActive()) return;
      setVisitCount(null);
      setVisitLoadError('拜訪紀錄載入失敗');
    }
  }, [showSales]);

  const loadBlogs = useCallback(async (isActive: () => boolean = () => true) => {
    if (!showMarketing || typeof api.getBlogPosts !== 'function') return;
    setBlogsLoading(true);
    setBlogsError(null);
    try {
      const rows = await api.getBlogPosts();
      if (!isActive()) return;
      if (!Array.isArray(rows)) throw new Error('Invalid blogs payload');
      setBlogs(rows as BlogRow[]);
    } catch {
      if (!isActive()) return;
      setBlogs(null);
      setBlogsError('內容資料載入失敗');
    } finally {
      if (isActive()) setBlogsLoading(false);
    }
  }, [showMarketing]);

  useEffect(() => {
    let active = true;
    const isActive = () => active;
    const notifyPrimary = () => {
      if (isActive()) onPrimarySettled?.();
    };
    const leadsDone = loadLeads(isActive).finally(() => {
      if (isActive()) void loadVisitLogs(isActive);
      if (showSales) notifyPrimary();
    });
    const blogsDone = loadBlogs(isActive).finally(() => {
      if (!showSales && showMarketing) notifyPrimary();
    });
    void leadsDone;
    void blogsDone;
    return () => {
      active = false;
    };
  }, [loadLeads, loadVisitLogs, loadBlogs, onPrimarySettled, showSales, showMarketing]);

  const handleLeadTransition = async (leadId: string, nextStatus: 'contacted' | 'archived') => {
    if (typeof api.updateLead !== 'function') return;
    setUpdatingLeadId(leadId);
    setVisitError(null);
    try {
      const payload =
        nextStatus === 'archived'
          ? { status: 'archived', auto_archived_reason: 'dashboard_archived' }
          : { status: 'contacted' };
      await api.updateLead(leadId, payload);
      setLeads((prev) =>
        prev ? prev.map((row) => (row.id === leadId ? { ...row, status: nextStatus, is_stalled: false } : row)) : prev
      );
    } catch {
      setVisitError('商機狀態更新失敗，請稍後再試。');
    } finally {
      setUpdatingLeadId(null);
    }
  };

  const handleLogVisit = async (lead: LeadRow) => {
    if (typeof api.createVisitLog !== 'function') return;
    setUpdatingLeadId(lead.id);
    setVisitError(null);
    try {
      const formData = new FormData();
      formData.append('lead_id', lead.id);
      if (lead.company_name) formData.append('company_name', lead.company_name);
      formData.append('summary', `與 ${lead.company_name || lead.id} 進行商務拜訪／線上會議跟進`);
      await api.createVisitLog(formData);
      setVisitCount((c) => (c ?? 0) + 1);
    } catch {
      setVisitError('拜訪紀錄寫入失敗，請稍後再試。');
    } finally {
      setUpdatingLeadId(null);
    }
  };

  if (!showSales && !showMarketing) {
    return null;
  }

  const qualifiedLeads = (leads || []).filter((r) => String(r.status || '').toLowerCase() === 'qualified');
  const stalledLeads = qualifiedLeads.filter((r) => Boolean(r.is_stalled));
  const contactedLeads = (leads || []).filter((r) => String(r.status || '').toLowerCase() === 'contacted');
  const contactedCount = contactedLeads.length;
  const dormantCount = (leads || []).filter((r) => String(r.status || '').toLowerCase() === 'dormant').length;
  const actionableSalesLeads = [...stalledLeads, ...contactedLeads];
  const thresholdDays = leads?.find((r) => typeof r.stalled_threshold_days === 'number')?.stalled_threshold_days;

  const reviewBlogs = (blogs || []).filter((b) => String(b.status || '').toLowerCase() === 'review');
  const changesBlogs = (blogs || []).filter((b) => String(b.status || '').toLowerCase() === 'changes_requested');
  const draftBlogs = (blogs || []).filter((b) => String(b.status || '').toLowerCase() === 'draft');
  const publishedCount = (blogs || []).filter((b) => String(b.status || '').toLowerCase() === 'published').length;
  const actionableBlogs = [...changesBlogs, ...reviewBlogs, ...draftBlogs];

  return (
    <section aria-label="角色管線即時狀態總覽" className="mb-4 grid grid-cols-1 md:grid-cols-2 gap-3" data-testid="role-pipeline-bar">
      {showSales && (
        <div className="rounded-lg border border-border bg-card px-4 py-3 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold text-foreground">商機管線 (Alice)</div>
            {leadsError ? (
              <div role="alert" className="flex items-center gap-2 text-xs text-red-700 dark:text-red-300">
                <span>{leadsError}</span>
                <button
                  type="button"
                  onClick={() => void loadLeads()}
                  className="px-2 py-0.5 rounded bg-muted text-foreground hover:opacity-80"
                >
                  重試
                </button>
              </div>
            ) : leadsLoading && !leads ? (
              <span className="text-xs text-muted-foreground">載入中...</span>
            ) : leads ? (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="px-2 py-0.5 rounded bg-muted text-foreground">待跟進 <span data-testid="scout-qualified">{qualifiedLeads.length}</span></span>
              <button
                type="button"
                aria-expanded={expandSales}
                aria-label="展開滯留潛客明細"
                onClick={() => setExpandSales((v) => !v)}
                className={`px-2 py-0.5 rounded font-medium cursor-pointer transition-opacity hover:opacity-80 ${
                  stalledLeads.length > 0
                    ? 'bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-300'
                    : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300'
                }`}
              >
                {thresholdDays ? `滯留 ≥${thresholdDays}天` : '滯留'} {stalledLeads.length}
              </button>
              <span className="px-2 py-0.5 rounded bg-muted text-muted-foreground">跟進中 {contactedCount}</span>
              {visitLoadError ? (
                <span role="alert" className="px-2 py-0.5 rounded bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-300 flex items-center gap-1.5">
                  <span>{visitLoadError}</span>
                  <button type="button" onClick={() => void loadVisitLogs()} className="underline">重試</button>
                </span>
              ) : (
                <span className="px-2 py-0.5 rounded bg-blue-100 text-blue-800 dark:bg-blue-900/30 dark:text-blue-300" data-testid="visit-logs-count">
                  拜訪/會議 {visitCount ?? 0}
                </span>
              )}
              {dormantCount > 0 && (
                <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
                  休眠 {dormantCount}
                </span>
              )}
            </div>
            ) : null}
          </div>

          {leads && expandSales && (
            <div className="pt-2 border-t border-border space-y-2" data-testid="stalled-leads-drawer">
              {visitError && (
                <p role="alert" className="text-xs text-red-700 dark:text-red-300">{visitError}</p>
              )}
              {actionableSalesLeads.length === 0 ? (
                <p className="text-xs text-muted-foreground">目前無滯留或跟進中高意向潛客。</p>
              ) : (
                actionableSalesLeads.slice(0, 5).map((lead) => {
                  const isContacted = String(lead.status || '').toLowerCase() === 'contacted';
                  return (
                    <div key={lead.id} className="flex flex-wrap items-center justify-between gap-2 text-xs bg-muted/40 rounded px-2.5 py-1.5">
                      <div className="min-w-0 truncate">
                        <span className="font-medium text-foreground">{lead.company_name || '未命名企業'}</span>
                        {lead.job_title && <span className="text-muted-foreground ml-1.5">{lead.job_title}</span>}
                        {typeof lead.stalled_days === 'number' && !isContacted && (
                          <span className="text-red-700 dark:text-red-300 ml-1.5">({lead.stalled_days}天)</span>
                        )}
                      </div>
                      <div className="flex items-center gap-1.5">
                        {!isContacted && (
                          <button
                            type="button"
                            disabled={updatingLeadId === lead.id}
                            aria-label={`標記 ${lead.company_name || lead.id} 已聯絡`}
                            onClick={() => void handleLeadTransition(lead.id, 'contacted')}
                            className="px-2 py-0.5 rounded bg-primary text-primary-foreground hover:opacity-90 disabled:opacity-50"
                          >
                            已聯絡
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={updatingLeadId === lead.id}
                          aria-label={`記錄 ${lead.company_name || lead.id} 拜訪`}
                          onClick={() => void handleLogVisit(lead)}
                          className="px-2 py-0.5 rounded bg-blue-600 text-white hover:opacity-90 disabled:opacity-50"
                        >
                          記錄拜訪
                        </button>
                        <button
                          type="button"
                          disabled={updatingLeadId === lead.id}
                          aria-label={`封存 ${lead.company_name || lead.id}`}
                          onClick={() => void handleLeadTransition(lead.id, 'archived')}
                          className="px-2 py-0.5 rounded bg-muted text-muted-foreground hover:text-foreground disabled:opacity-50"
                        >
                          封存
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </div>
      )}

      {showMarketing && (
        <div className="rounded-lg border border-border bg-card px-4 py-3 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold text-foreground">內容管線 (Bob)</div>
            {blogsError ? (
              <div role="alert" className="flex items-center gap-2 text-xs text-red-700 dark:text-red-300">
                <span>{blogsError}</span>
                <button
                  type="button"
                  onClick={() => void loadBlogs()}
                  className="px-2 py-0.5 rounded bg-muted text-foreground hover:opacity-80"
                >
                  重試
                </button>
              </div>
            ) : blogsLoading && !blogs ? (
              <span className="text-xs text-muted-foreground">載入中...</span>
            ) : blogs ? (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="px-2 py-0.5 rounded bg-muted text-foreground">待審 {reviewBlogs.length}</span>
              <button
                type="button"
                aria-expanded={expandBlogs}
                aria-label="展開待修改與進行中文章明細"
                onClick={() => setExpandBlogs((v) => !v)}
                className={`px-2 py-0.5 rounded font-medium cursor-pointer transition-opacity hover:opacity-80 ${
                  changesBlogs.length > 0
                    ? 'bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300'
                    : 'bg-muted text-muted-foreground'
                }`}
              >
                待修改 {changesBlogs.length}
              </button>
              <span className="px-2 py-0.5 rounded bg-muted text-muted-foreground">草稿 {draftBlogs.length}</span>
              <span className="px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300">
                已發布 <span data-testid="scout-published">{publishedCount}</span>
              </span>
              {isManagerOrAdmin && reviewBlogs.length > 0 && (
                <Link to="/approvals" className="underline text-primary hover:opacity-80 font-medium" aria-label="前往審核收件匣">
                  前往審核
                </Link>
              )}
            </div>
            ) : null}
          </div>

          {blogs && expandBlogs && (
            <div className="pt-2 border-t border-border space-y-2" data-testid="actionable-blogs-drawer">
              {actionableBlogs.length === 0 ? (
                <p className="text-xs text-muted-foreground">目前無待修改或待審文章。</p>
              ) : (
                actionableBlogs.slice(0, 5).map((post) => (
                  <div key={post.id} className="text-xs bg-muted/40 rounded px-2.5 py-1.5 space-y-0.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-foreground truncate">{post.title || 'Untitled'}</span>
                      <span className="shrink-0 text-muted-foreground">
                        {post.status} {typeof post.ai_score === 'number' ? `(${post.ai_score}分)` : ''}
                      </span>
                    </div>
                    {post.review_notes && (
                      <p className="text-amber-700 dark:text-amber-300">退修意見：{post.review_notes}</p>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
