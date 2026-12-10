import React from 'react';
import { motion } from 'framer-motion';

export interface FunnelData {
  new: number;
  qualified: number;
  contacted: number;
  converted: number;
  archived: number;
}

interface ConversionFunnelProps {
  funnel: FunnelData;
  totalLeads: number;
}

export const ConversionFunnel: React.FC<ConversionFunnelProps> = ({ funnel, totalLeads }) => {
  const stages = [
    { key: 'new', label: 'NEW', color: 'bg-blue-500', value: funnel.new ?? 0 },
    { key: 'qualified', label: 'QUALIFIED', color: 'bg-indigo-500', value: funnel.qualified ?? 0 },
    { key: 'contacted', label: 'CONTACTED', color: 'bg-purple-500', value: funnel.contacted ?? 0 },
    { key: 'converted', label: 'CONVERTED', color: 'bg-emerald-500', value: funnel.converted ?? 0 },
    { key: 'archived', label: 'ARCHIVED', color: 'bg-slate-400', value: funnel.archived ?? 0 },
  ];

  const maxVal = Math.max(...stages.map(s => s.value), 1);

  return (
    <div className="space-y-3">
      {stages.map((stage, index) => {
        const percentage = totalLeads > 0 ? (stage.value / totalLeads) * 100 : 0;
        const widthPercent = (stage.value / maxVal) * 100;

        return (
          <div key={stage.key} className="space-y-1">
            <div className="flex justify-between items-end text-[11px] font-semibold tracking-tight">
              <span className="text-gray-500 dark:text-zinc-400">{stage.label}</span>
              <div className="flex items-center gap-2">
                <span className="text-gray-900 dark:text-white font-mono">{stage.value}</span>
                <span className="text-gray-400 dark:text-zinc-500">({Math.round(percentage)}%)</span>
              </div>
            </div>
            <div className="h-2 w-full bg-gray-100 dark:bg-zinc-800 rounded-full overflow-hidden flex">
              <motion.div
                initial={{ width: 0 }}
                animate={{ width: `${widthPercent}%` }}
                transition={{ duration: 0.6, delay: index * 0.05 }}
                className={`h-full ${stage.color}`}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
};
