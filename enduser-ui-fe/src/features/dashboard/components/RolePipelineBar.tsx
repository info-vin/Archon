import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '@/services/api';

interface RolePipelineBarProps {
  role?: string;
  scopeFilter: 'all' | 'sales' | 'marketing';
}

interface LeadSummary {
  qualified: number;
  stalled: number;
  contacted: number;
  dormant: number;
}

interface BlogSummary {
  review: number;
  changesRequested: number;
  draft: number;
  published: number;
}

const STALLED_DAYS_MS = 7 * 24 * 60 * 60 * 1000;

export const RolePipelineBar: React.FC<RolePipelineBarProps> = ({ role, scopeFilter }) => {
  const normalizedRole = (role || '').toLowerCase();
  const isManagerOrAdmin = normalizedRole === 'manager' || normalizedRole === 'system_admin' || normalizedRole === 'admin';
  const showSales = normalizedRole === 'sales' || (isManagerOrAdmin && (scopeFilter === 'all' || scopeFilter === 'sales'));
  const showMarketing = normalizedRole === 'marketing' || (isManagerOrAdmin && (scopeFilter === 'all' || scopeFilter === 'marketing'));

  const [leadSummary, setLeadSummary] = useState<LeadSummary | null>(null);
  const [blogSummary, setBlogSummary] = useState<BlogSummary | null>(null);

  useEffect(() => {
    let active = true;

    const load = async () => {
      const tasks: Promise<void>[] = [];

      if (showSales && typeof api.getLeads === 'function') {
        tasks.push(
          api.getLeads().then((rows) => {
            if (!active || !Array.isArray(rows)) return;
            const now = Date.now();
            const summary: LeadSummary = { qualified: 0, stalled: 0, contacted: 0, dormant: 0 };
            for (const row of rows) {
              const status = String(row?.status || '').toLowerCase();
              if (status === 'qualified') {
                summary.qualified += 1;
                const ts = row?.created_at ? new Date(row.created_at).getTime() : NaN;
                if (!Number.isNaN(ts) && now - ts >= STALLED_DAYS_MS) {
                  summary.stalled += 1;
                }
              } else if (status === 'contacted') {
                summary.contacted += 1;
              } else if (status === 'dormant') {
                summary.dormant += 1;
              }
            }
            setLeadSummary(summary);
          }).catch(() => undefined)
        );
      }

      if (showMarketing && typeof api.getBlogPosts === 'function') {
        tasks.push(
          api.getBlogPosts().then((rows) => {
            if (!active || !Array.isArray(rows)) return;
            const summary: BlogSummary = { review: 0, changesRequested: 0, draft: 0, published: 0 };
            for (const row of rows) {
              const status = String(row?.status || '').toLowerCase();
              if (status === 'review') summary.review += 1;
              else if (status === 'changes_requested') summary.changesRequested += 1;
              else if (status === 'draft') summary.draft += 1;
              else if (status === 'published') summary.published += 1;
            }
            setBlogSummary(summary);
          }).catch(() => undefined)
        );
      }

      await Promise.allSettled(tasks);
    };

    void load();
    return () => {
      active = false;
    };
  }, [showSales, showMarketing]);

  if ((!showSales || !leadSummary) && (!showMarketing || !blogSummary)) {
    return null;
  }

  return (
    <section
      aria-label="角色管線即時狀態總覽"
      className="mb-4 grid grid-cols-1 md:grid-cols-2 gap-3"
      data-testid="role-pipeline-bar"
    >
      {showSales && leadSummary && (
        <div className="rounded-lg border border-border bg-card px-4 py-3 flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs font-semibold text-foreground">商機管線 (Alice)</div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="px-2 py-0.5 rounded bg-muted text-foreground">待跟進 {leadSummary.qualified}</span>
            <span
              className={`px-2 py-0.5 rounded font-medium ${
                leadSummary.stalled > 0
                  ? 'bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-300'
                  : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300'
              }`}
            >
              滯留 ≥7天 {leadSummary.stalled}
            </span>
            <span className="px-2 py-0.5 rounded bg-muted text-muted-foreground">跟進中 {leadSummary.contacted}</span>
            {leadSummary.dormant > 0 && (
              <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
                休眠 {leadSummary.dormant}
              </span>
            )}
          </div>
        </div>
      )}

      {showMarketing && blogSummary && (
        <div className="rounded-lg border border-border bg-card px-4 py-3 flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs font-semibold text-foreground">內容管線 (Bob)</div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="px-2 py-0.5 rounded bg-muted text-foreground">待審 {blogSummary.review}</span>
            <span
              className={`px-2 py-0.5 rounded font-medium ${
                blogSummary.changesRequested > 0
                  ? 'bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300'
                  : 'bg-muted text-muted-foreground'
              }`}
            >
              待修改 {blogSummary.changesRequested}
            </span>
            <span className="px-2 py-0.5 rounded bg-muted text-muted-foreground">草稿 {blogSummary.draft}</span>
            <span className="px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300">
              已發布 {blogSummary.published}
            </span>
            {isManagerOrAdmin && blogSummary.review > 0 && (
              <Link
                to="/approvals"
                className="underline text-primary hover:opacity-80 font-medium"
                aria-label="前往審核收件匣"
              >
                前往審核
              </Link>
            )}
          </div>
        </div>
      )}
    </section>
  );
};
