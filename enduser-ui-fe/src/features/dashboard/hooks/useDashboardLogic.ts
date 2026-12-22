import { useState, useEffect, useCallback, useMemo } from 'react';
import { api } from '../../../services/api';
import { Task, Project, TaskStatus, SortableTaskKeys, SortDirection, Employee } from '../../../types';
import { useAuth } from '../../../hooks/useAuth';

const STATUS_WEIGHTS: Record<string, number> = { 'todo': 1, 'doing': 2, 'review': 3, 'done': 4 };
const PRIORITY_WEIGHTS: Record<string, number> = { 'critical': 4, 'high': 3, 'medium': 2, 'low': 1 };

export type RoleScopeFilter = 'all' | 'sales' | 'marketing';
export type StatusQuickFilter = 'all' | 'active' | 'done';

const resolveDefaultScope = (role?: string): RoleScopeFilter => {
  const r = (role || '').toLowerCase();
  if (r === 'sales') return 'sales';
  if (r === 'marketing') return 'marketing';
  return 'all';
};

const SALES_FEATURES = new Set(['sales_followup']);
const MARKETING_FEATURES = new Set(['content_marketing', 'blog_drafting', 'marketing_data_deep_dive']);

const matchesRoleScope = (task: Task, scope: RoleScopeFilter, userId?: string): boolean => {
  if (scope === 'all') return true;
  if (userId && task.assignee_id === userId) return true;
  const feat = (task.feature || '').toLowerCase();
  return scope === 'sales' ? SALES_FEATURES.has(feat) : MARKETING_FEATURES.has(feat);
};

export const useDashboardLogic = (selectedProjectId: string, deferInitialFetch: boolean = false) => {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [users, setUsers] = useState<Employee[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [sortConfig, setSortConfig] = useState<{ key: SortableTaskKeys; direction: SortDirection } | null>(null);
  
  const { user } = useAuth();
  const [roleScope, setRoleScope] = useState<RoleScopeFilter>(() => resolveDefaultScope(user?.role));
  const [statusFilter, setStatusFilter] = useState<StatusQuickFilter>('all');

  useEffect(() => {
    setRoleScope(resolveDefaultScope(user?.role));
  }, [user?.role]);

  const fetchData = useCallback(async () => {
    setIsLoading(true);
    try {
      // Alice (Sales) doesn't need to see the team members. 
      // Only managers and admins should call getEmployees to avoid 403 errors.
      const isManagerOrAdmin = user?.role?.toLowerCase() === 'manager' || 
                               user?.role?.toLowerCase() === 'admin' || 
                               user?.role?.toLowerCase() === 'system_admin';

      const promises: [Promise<Task[]>, Promise<Project[]>, Promise<Employee[]>] = [
        api.getTasks(true, false, undefined, -1, true), // include closed, unlimited pagination, exclude large blobs for fast dashboard load
        api.getProjects(false),
        isManagerOrAdmin ? api.getEmployees() : Promise.resolve([])
      ];

      const [tasksData, projectsData, usersData] = await Promise.all(promises);
      
      setTasks(tasksData);
      setProjects(projectsData);
      setUsers(usersData);
    } catch (error: any) {
      console.error('Failed to load dashboard data:', error);
      // alert(`Failed to load dashboard data: ${error.message}`);
    } finally {
      setIsLoading(false);
    }
  }, [user]);

  useEffect(() => {
    if (!user) return;
    if (deferInitialFetch) {
      setTasks([]);
      setProjects([]);
      setUsers([]);
      setIsLoading(true);
      return;
    }
    fetchData();
  }, [fetchData, user, deferInitialFetch]);

  const userMap = useMemo(() => {
    const map: Record<string, any> = {};
    (users || []).forEach(u => { map[u.id] = u; });
    return map;
  }, [users]);

  const projectMap = useMemo(() => {
    const map: Record<string, string> = {};
    (projects || []).forEach(p => { map[p.id] = p.title; });
    return map;
  }, [projects]);

  const filteredTasks = useMemo(() => {
    return (tasks || []).filter(task => {
      if (selectedProjectId && selectedProjectId !== 'all' && task.project_id !== selectedProjectId) {
        return false;
      }
      if (!matchesRoleScope(task, roleScope, user?.id)) {
        return false;
      }
      const st = (task.status || '').toLowerCase();
      if (statusFilter === 'active') return st !== 'done';
      if (statusFilter === 'done') return st === 'done';
      return true;
    });
  }, [tasks, selectedProjectId, roleScope, statusFilter, user?.id]);

  const sortedTasks = useMemo(() => {
    const sortableTasks = [...filteredTasks];
    if (sortConfig === null) {
      // Place active (non-done) tasks ahead of completed history while preserving relative order
      sortableTasks.sort((a, b) => {
        const aDone = (a.status || '').toLowerCase() === 'done' ? 1 : 0;
        const bDone = (b.status || '').toLowerCase() === 'done' ? 1 : 0;
        return aDone - bDone;
      });
      return sortableTasks;
    }
    if (sortConfig !== null) {
      // PERFORMANCE: Pre-calculate sorting weights for O(1) lookups during the O(N log N) sort operation.
      // Merged the entire pre-calculation and sort logic into a single hook to prevent rebuilding
      // the map and re-sorting on every render cycle. Uses object references as keys instead of strings.
      const taskWeights = new Map<Task, { status: number; priority: number }>();
      const parsedDates = new Map<Task, number>();

      if (sortConfig.key === 'status' || sortConfig.key === 'priority') {
          sortableTasks.forEach(task => {
            taskWeights.set(task, {
              status: STATUS_WEIGHTS[(task.status || '').toLowerCase()] || 0,
              priority: PRIORITY_WEIGHTS[(task.priority || '').toLowerCase()] || 0
            });
          });
      }

      if (sortConfig.key === 'due_date') {
          sortableTasks.forEach(task => {
              parsedDates.set(task, new Date(task.due_date || 0).getTime());
          });
      }

      sortableTasks.sort((a, b) => {
        if (sortConfig.key === 'due_date') {
            const dateA = parsedDates.get(a) || 0;
            const dateB = parsedDates.get(b) || 0;
            return sortConfig.direction === 'ascending' ? dateA - dateB : dateB - dateA;
        }

        let valA: any = a[sortConfig.key] || '';
        let valB: any = b[sortConfig.key] || '';

        if (sortConfig.key === 'status' || sortConfig.key === 'priority') {
            valA = taskWeights.get(a)?.[sortConfig.key] ?? 0;
            valB = taskWeights.get(b)?.[sortConfig.key] ?? 0;
        }

        if (valA < valB) return sortConfig.direction === 'ascending' ? -1 : 1;
        if (valA > valB) return sortConfig.direction === 'ascending' ? 1 : -1;
        return 0;
      });
    }
    return sortableTasks;
  }, [filteredTasks, sortConfig]);

  const requestSort = useCallback((key: SortableTaskKeys) => {
    setSortConfig((currentConfig) => {
        let direction: SortDirection = 'ascending';
        if (currentConfig && currentConfig.key === key && currentConfig.direction === 'ascending') {
          direction = 'descending';
        }
        return { key, direction };
    });
  }, []);

  const updateTaskStatus = useCallback(async (taskId: string, newStatus: TaskStatus) => {
    try {
      await api.updateTask(taskId, { status: newStatus });
      setTasks(prev => prev.map(t => t.id === taskId ? { ...t, status: newStatus } : t));
    } catch (error: any) {
      alert(`Failed to update status: ${error.message}`);
    }
  }, []);

  return {
    tasks,
    projects,
    users,
    userMap,
    projectMap,
    sortedTasks,
    filteredTasks,
    isLoading,
    sortConfig,
    roleScope,
    setRoleScope,
    statusFilter,
    setStatusFilter,
    fetchData,
    requestSort,
    updateTaskStatus
  };
};
