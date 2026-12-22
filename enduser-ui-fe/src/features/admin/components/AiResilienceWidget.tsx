import React from 'react';
import { api } from '@/services/api';
import { AiHealthStatus } from '@/types';

interface AiResilienceWidgetProps {
    autoLoad?: boolean;
}

export const AiResilienceWidget: React.FC<AiResilienceWidgetProps> = ({ autoLoad = true }) => {
    const [health, setHealth] = React.useState<AiHealthStatus | null>(null);
    const [expanded, setExpanded] = React.useState<boolean>(autoLoad);
    const [loading, setLoading] = React.useState<boolean>(false);
    const [error, setError] = React.useState<string | null>(null);
    const inFlightRef = React.useRef(false);
    const mountedRef = React.useRef(true);

    React.useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
        };
    }, []);

    const loadHealth = React.useCallback(async () => {
        if (inFlightRef.current) return;
        inFlightRef.current = true;
        setLoading(true);
        setError(null);
        try {
            const data = await api.getAiHealth();
            if (mountedRef.current) setHealth(data);
        } catch (err: any) {
            if (mountedRef.current) setError(err?.message || 'Failed to load AI health status');
        } finally {
            inFlightRef.current = false;
            if (mountedRef.current) setLoading(false);
        }
    }, []);

    React.useEffect(() => {
        if (autoLoad && !health && !loading && !error) {
            void loadHealth();
        }
    }, [autoLoad, health, loading, error, loadHealth]);

    const handleToggle = () => {
        const next = !expanded;
        setExpanded(next);
        if (next && !health && !loading) {
            void loadHealth();
        }
    };

    return (
        <div className="bg-card p-6 rounded-2xl border border-border shadow-sm">
            <div className="flex items-center justify-between gap-2">
                <h3 className="text-lg font-bold flex items-center gap-2">
                    <span>AI Resilience Matrix</span>
                    {health && (
                        <span className={`text-xs px-2 py-1 rounded uppercase ${health.status === 'healthy' ? 'bg-green-100 text-green-700' : 'bg-red-100 text-red-700'}`}>
                            {health.status}
                        </span>
                    )}
                </h3>
                <button
                    type="button"
                    aria-expanded={expanded}
                    onClick={handleToggle}
                    className="text-xs font-bold px-3 py-1.5 rounded-md bg-muted text-foreground hover:opacity-80"
                >
                    {expanded ? 'Hide Matrix' : 'Load Matrix'}
                </button>
            </div>
            {expanded && (
                <div className="mt-4">
                    {loading && <p className="text-sm text-muted-foreground">Loading AI health status...</p>}
                    {!loading && error && (
                        <div role="alert" className="text-sm text-red-700 dark:text-red-300 flex items-center gap-3">
                            <span>{error}</span>
                            <button type="button" onClick={() => void loadHealth()} className="underline font-bold">Retry</button>
                        </div>
                    )}
                    {!loading && !error && health && health.models.length === 0 && (
                        <p className="text-sm text-muted-foreground italic">No model health records reported.</p>
                    )}
                    {!loading && !error && health && health.models.length > 0 && (
                        <div className="space-y-3">
                            {health.models.map(m => (
                                <div key={`${m.agent}-${m.model}`} className="flex justify-between items-center text-sm">
                                    <div>
                                        <div className="font-bold">{m.agent}</div>
                                        <div className="text-xs text-muted-foreground font-mono">{m.model}</div>
                                    </div>
                                    <div className="flex items-center gap-2">
                                        {m.latency_ms && <span className="text-xs text-muted-foreground">{m.latency_ms}ms</span>}
                                        <div className={`w-2 h-2 rounded-full ${m.status === 'healthy' ? 'bg-green-500' : 'bg-red-500'}`} />
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
};
