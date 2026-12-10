import React, { useState, useEffect } from 'react';
import { api } from '@/services/api';
import { 
  Activity, 
  Target, 
  AlertTriangle, 
  TrendingUp, 
  Users,
  ShieldCheck,
  Clock
} from 'lucide-react';
import { motion } from 'framer-motion';
import { ConversionFunnel } from './ConversionFunnel';

interface IntelligenceHudProps {
  windowDays?: number;
}

const WINDOW_OPTIONS: ReadonlyArray<{ label: string; value: number | undefined }> = [
  { label: '14d', value: 14 },
  { label: '30d', value: 30 },
  { label: 'All', value: undefined },
];

export const IntelligenceHud: React.FC<IntelligenceHudProps> = ({ windowDays = 14 }) => {
  const [selectedDays, setSelectedDays] = useState<number | undefined>(windowDays);
  const [data, setData] = useState<any>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<any>(null);

  useEffect(() => {
    const fetchData = async () => {
      try {
        setIsLoading(true);
        const result = await api.getMarketingIntelligence(selectedDays);
        setData(result);
      } catch (err) {
        console.error("Failed to fetch marketing intelligence:", err);
        setError(err);
      } finally {
        setIsLoading(false);
      }
    };

    fetchData();
    const interval = setInterval(fetchData, 60000);
    return () => clearInterval(interval);
  }, [selectedDays]);

  if (isLoading && !data) return <div className="p-4 animate-pulse bg-gray-100 dark:bg-zinc-900/50 rounded-xl h-44 border border-gray-200 dark:border-zinc-800" />;
  if (error || !data) return null;

  const { funnel = {}, distribution = {}, metrics = {}, total_leads = 0 } = data;
  const isBottleneck = total_leads > 0 && ((funnel.new ?? 0) / total_leads) > 0.8;
  const contactedPct = metrics.qualified_to_contacted_pct ?? 0;
  const archivedPct = metrics.archived_rate_pct ?? 0;
  const windowLabel = selectedDays ? `${selectedDays}d` : 'All';

  return (
    <div className="space-y-3 mb-6">
      <div className="flex justify-end">
        <div className="inline-flex bg-gray-100 dark:bg-zinc-800 p-1 rounded-lg" role="group" aria-label="Funnel time window">
          {WINDOW_OPTIONS.map((opt) => {
            const isActive = selectedDays === opt.value;
            return (
              <button
                key={opt.label}
                type="button"
                onClick={() => setSelectedDays(opt.value)}
                aria-pressed={isActive}
                className={`px-3 py-1 rounded-md text-xs font-semibold transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 ${
                  isActive
                    ? 'bg-white dark:bg-zinc-900 text-indigo-600 dark:text-indigo-400 shadow-sm'
                    : 'text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200'
                }`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
      {/* 1. Funnel & Bottleneck Alert */}
      <motion.div 
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        className="p-4 bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800 rounded-xl shadow-sm min-w-0"
      >
        <div className="flex items-center justify-between gap-2 mb-4 text-gray-700 dark:text-zinc-300">
          <div className="flex items-center gap-2">
            <Activity size={18} className="text-emerald-600 dark:text-emerald-500" />
            <h3 className="text-xs font-bold uppercase tracking-wider">Lead Lifecycle ({windowLabel})</h3>
          </div>
        </div>
        
        <ConversionFunnel funnel={funnel} totalLeads={total_leads} />
          
        {isBottleneck && (
          <div className="mt-4 p-2 bg-amber-50 dark:bg-amber-500/10 border border-amber-200 dark:border-amber-500/20 rounded text-[11px] text-amber-700 dark:text-amber-400 flex items-start gap-2">
            <AlertTriangle size={14} className="shrink-0 mt-0.5" />
            <span>BOTTLENECK: {Math.round(((funnel.new ?? 0) / total_leads) * 100)}% of leads are stuck in "New". Review extraction filters.</span>
          </div>
        )}
      </motion.div>

      {/* 2. High-Value Intelligence */}
      <motion.div 
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.05 }}
        className="p-4 bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800 rounded-xl shadow-sm min-w-0"
      >
        <div className="flex items-center gap-2 mb-4 text-gray-700 dark:text-zinc-300">
          <ShieldCheck size={18} className="text-blue-600 dark:text-blue-500" />
          <h3 className="text-xs font-bold uppercase tracking-wider">Strategic Targets</h3>
        </div>
        
        <div className="grid grid-cols-2 gap-4">
          <div>
            <p className="text-[11px] text-gray-500 dark:text-zinc-400 mb-1">AI/ML EXPERTS</p>
            <div className="flex items-center gap-2">
              <Users size={14} className="text-blue-500" />
              <span className="text-lg font-mono font-semibold text-gray-900 dark:text-white">{distribution['AI/ML'] ?? 0}</span>
            </div>
          </div>
          <div>
            <p className="text-[11px] text-gray-500 dark:text-zinc-400 mb-1">HIGH VALUE %</p>
            <div className="flex items-center gap-2">
              <TrendingUp size={14} className="text-emerald-500" />
              <span className="text-lg font-mono font-semibold text-gray-900 dark:text-white">{metrics.high_value_percentage ?? 0}%</span>
            </div>
          </div>
        </div>
        
        <p className="mt-4 text-[11px] text-gray-500 dark:text-zinc-400 leading-tight border-t border-gray-100 dark:border-zinc-800 pt-2">
          Archived rate ({windowLabel}): <span className="font-mono font-semibold text-gray-700 dark:text-zinc-200">{archivedPct}%</span>
        </p>
      </motion.div>

      {/* 3. Operational Velocity */}
      <motion.div 
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.1 }}
        className="p-4 bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-800 rounded-xl shadow-sm min-w-0"
      >
        <div className="flex items-center gap-2 mb-4 text-gray-700 dark:text-zinc-300">
          <Clock size={18} className="text-purple-600 dark:text-purple-500" />
          <h3 className="text-xs font-bold uppercase tracking-wider">Velocity Metrics</h3>
        </div>
        
        <div className="space-y-4">
          <div>
            <div className="flex justify-between text-[11px] mb-1">
              <span className="text-gray-500 dark:text-zinc-400 font-mono">AVG CONVERSION (HRS)</span>
              <span className="text-purple-600 dark:text-purple-400 font-mono font-semibold">{metrics.avg_conversion_hours ?? 0}h</span>
            </div>
            <div className="flex justify-between text-[11px]">
              <span className="text-gray-500 dark:text-zinc-400 font-mono">TOTAL ANALYZED</span>
              <span className="text-gray-900 dark:text-white font-mono font-semibold">{total_leads} Leads</span>
            </div>
          </div>
          
          <div className="p-2.5 bg-emerald-50 dark:bg-emerald-500/10 border border-emerald-200 dark:border-emerald-500/20 rounded flex items-center gap-3">
             <Target size={18} className="text-emerald-600 dark:text-emerald-400 shrink-0" />
             <div className="text-[11px] text-gray-700 dark:text-zinc-300 tracking-tight">
               Qualified → Contacted ({windowLabel}): <span className="text-emerald-700 dark:text-emerald-400 font-mono font-bold">{contactedPct}%</span>
             </div>
          </div>
        </div>
      </motion.div>
      </div>
    </div>
  );
};
