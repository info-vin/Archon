import React, { useState, useMemo, useEffect, useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Task, ViewMode } from '../types';
import { GanttChartIcon, KanbanIcon, ListIcon, TableIcon, PlusIcon, ChevronDownIcon } from '../components/Icons';
import { TaskModal } from '../components/TaskModal';
import { ProjectModal } from '../components/ProjectModal';
import { useAuth } from '@/hooks/useAuth';
import { EmptyState } from '../components/common/EmptyState';

// Feature Components
import { ListView } from '../features/dashboard/components/ListView';
import { TableView } from '../features/dashboard/components/TableView';
import { KanbanView } from '../features/dashboard/components/KanbanView';
import { GanttView } from '../features/dashboard/components/GanttView';
import { RolePipelineBar } from '../features/dashboard/components/RolePipelineBar';
import { useDashboardLogic } from '../features/dashboard/hooks/useDashboardLogic';

const DashboardPage: React.FC = () => {
  const { isAdmin, user } = useAuth();
  const [selectedProjectId, setSelectedProjectId] = useState<string>('all');
  const [viewMode, setViewMode] = useState<ViewMode>('list');
  const [isTaskModalOpen, setIsTaskModalOpen] = useState(false);
  const [isProjectModalOpen, setIsProjectModalOpen] = useState(false);
  const [editingTask, setEditingTask] = useState<Task | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const normalizedRole = (user?.role || '').toLowerCase();
  const pipelineKey = `${user?.id || ''}:${normalizedRole}`;
  const [settledPipelineKey, setSettledPipelineKey] = useState<string | null>(null);
  const pipelineSettled = settledPipelineKey === pipelineKey;
  const deferInitialTasks = normalizedRole === 'sales' || normalizedRole === 'marketing';

  const handlePrimarySettled = useCallback(() => {
    setSettledPipelineKey(pipelineKey);
  }, [pipelineKey]);

  const {
    projects,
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
  } = useDashboardLogic(selectedProjectId, deferInitialTasks && !pipelineSettled);

  const currentProject = useMemo(() => 
    projects.find(p => p.id === selectedProjectId), 
    [projects, selectedProjectId]
  );

  // Deep Link Interception (Phase 5.10.x Hardening)
  useEffect(() => {
    const taskId = searchParams.get('taskId');
    if (taskId && sortedTasks.length > 0) {
      const task = sortedTasks.find(t => t.id === taskId);
      if (task) {
        setEditingTask(task);
        // Clean up URL so it doesn't reopen on refresh
        const newParams = new URLSearchParams(searchParams);
        newParams.delete('taskId');
        setSearchParams(newParams, { replace: true });
      }
    }
  }, [searchParams, sortedTasks, setSearchParams]);

  return (
    <div className="flex-1 min-w-0 flex flex-col w-full p-6 bg-background">
      {/* Header section */}
      <header className="flex flex-col md:flex-row md:justify-between md:items-center mb-6 gap-4">
        <h1 className="text-3xl font-bold text-gray-800 dark:text-white flex items-center gap-3">
          {currentProject ? `${currentProject.title} Tasks` : (isAdmin ? 'All Tasks' : 'My Tasks')}
        </h1>
        {!isLoading && <span aria-label="Visible tasks" data-testid="scout-tasks">{sortedTasks.length}</span>}
        
        <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 w-full md:w-auto">
          {/* Project Dropdown */}
          <div className="relative">
            <select
              value={selectedProjectId}
              onChange={(e) => setSelectedProjectId(e.target.value)}
              className="appearance-none w-full bg-card border border-border px-4 py-2 pr-10 rounded-md focus:outline-none focus:ring-2 focus:ring-indigo-500 text-sm font-medium"
            >
              <option value="all">All Projects</option>
              {projects.map(project => (
                <option key={project.id} value={project.id}>{project.title}</option>
              ))}
            </select>
            <ChevronDownIcon className="absolute right-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground pointer-events-none" />
          </div>

          <div className="flex items-center bg-card border border-border rounded-md p-1" role="group" aria-label="View mode">
            <button 
              onClick={() => setViewMode('list')} 
              aria-label="List view" 
              title="List view" 
              aria-pressed={viewMode === 'list'} 
              className={`p-1.5 rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 ${viewMode === 'list' ? 'bg-background shadow-sm' : 'hover:bg-background/50'}`}
            >
              <ListIcon className="h-5 w-5" />
            </button>
            <button 
              onClick={() => setViewMode('table')} 
              aria-label="Table view" 
              title="Table view" 
              aria-pressed={viewMode === 'table'} 
              className={`p-1.5 rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 ${viewMode === 'table' ? 'bg-background shadow-sm' : 'hover:bg-background/50'}`}
            >
              <TableIcon className="h-5 w-5" />
            </button>
            <button 
              onClick={() => setViewMode('kanban')} 
              aria-label="Kanban view" 
              title="Kanban view" 
              aria-pressed={viewMode === 'kanban'} 
              className={`p-1.5 rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 ${viewMode === 'kanban' ? 'bg-background shadow-sm' : 'hover:bg-background/50'}`}
            >
              <KanbanIcon className="h-5 w-5" />
            </button>
            <button 
              onClick={() => setViewMode('gantt')} 
              aria-label="Gantt chart view" 
              title="Gantt chart view" 
              aria-pressed={viewMode === 'gantt'} 
              className={`p-1.5 rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 ${viewMode === 'gantt' ? 'bg-background shadow-sm' : 'hover:bg-background/50'}`}
            >
              <GanttChartIcon className="h-5 w-5" />
            </button>
          </div>

          <button
            onClick={() => setIsTaskModalOpen(true)}
            className="flex items-center justify-center gap-2 bg-indigo-600 hover:bg-indigo-700 text-white px-4 py-2 rounded-md font-bold transition-all shadow-lg hover:shadow-indigo-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2"
          >
            <PlusIcon className="h-4 w-4" />
            <span>New Task</span>
          </button>

          {isAdmin && (
            <button
              onClick={() => setIsProjectModalOpen(true)}
              className="flex items-center justify-center gap-2 bg-slate-100 hover:bg-slate-200 text-slate-700 px-4 py-2 rounded-md font-bold transition-all border border-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-500 focus-visible:ring-offset-2"
            >
              <PlusIcon className="h-4 w-4" />
              <span>Project</span>
            </button>
          )}
        </div>
      </header>

      {/* Main Content Area */}
      <div className="flex-1 w-full pb-32">
        <div className="mt-4 mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1 bg-card border border-border rounded-lg p-1" role="group" aria-label="Role scope filter">
            {([
              { id: 'all', label: '全部團隊' },
              { id: 'sales', label: '業務開發 (Alice)' },
              { id: 'marketing', label: '內容行銷 (Bob)' },
            ] as const).map(opt => (
              <button
                key={opt.id}
                type="button"
                aria-pressed={roleScope === opt.id}
                onClick={() => setRoleScope(opt.id)}
                className={`px-3 py-1 rounded-md text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                  roleScope === opt.id
                    ? 'bg-primary text-primary-foreground shadow-sm'
                    : 'text-muted-foreground hover:text-foreground hover:bg-secondary'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-1 bg-card border border-border rounded-lg p-1" role="group" aria-label="Task status filter">
            {([
              { id: 'all', label: '全部狀態' },
              { id: 'active', label: '待處理' },
              { id: 'done', label: '已完成' },
            ] as const).map(st => (
              <button
                key={st.id}
                type="button"
                aria-pressed={statusFilter === st.id}
                onClick={() => setStatusFilter(st.id)}
                className={`px-3 py-1 rounded-md text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                  statusFilter === st.id
                    ? 'bg-secondary text-foreground font-bold'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {st.label}
              </button>
            ))}
          </div>
        </div>
        <RolePipelineBar role={user?.role} scopeFilter={roleScope} onPrimarySettled={handlePrimarySettled} />
        <div className="mt-2">
          {isLoading && sortedTasks.length === 0 ? (
            <div className="flex items-center justify-center py-16">
              <div className="flex flex-col items-center gap-4">
                <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-indigo-600"></div>
                <p className="text-gray-500 font-medium">Loading tasks...</p>
              </div>
            </div>
          ) : !isLoading && sortedTasks.length === 0 ? (
            <EmptyState 
              title="No tasks found" 
              description={selectedProjectId === 'all' ? "You don't have any tasks assigned yet." : "No tasks found for this project."}
              actionLabel="Create New Task"
              onAction={() => setIsTaskModalOpen(true)}
            />
          ) : (
            <>
              {viewMode === 'list' && <ListView tasks={sortedTasks} setEditingTask={setEditingTask} userMap={userMap} />}
              {viewMode === 'table' && <TableView tasks={sortedTasks} setEditingTask={setEditingTask} requestSort={requestSort} sortConfig={sortConfig} userMap={userMap} projectMap={projectMap} />}
              {viewMode === 'kanban' && <KanbanView tasks={filteredTasks} updateTaskStatus={updateTaskStatus} setEditingTask={setEditingTask} userMap={userMap} />}
              {viewMode === 'gantt' && <GanttView tasks={sortedTasks} />}
            </>
          )}
        </div>
      </div>

      {/* Modals */}
      {(isTaskModalOpen || !!editingTask) && (
        <TaskModal
          task={editingTask}
          onClose={() => { setIsTaskModalOpen(false); setEditingTask(null); }}
          onTaskCreated={() => fetchData()}
          onTaskUpdated={() => fetchData()}
          initialProjectId={selectedProjectId !== 'all' ? selectedProjectId : undefined}
        />
      )}
      
      {isProjectModalOpen && (
        <ProjectModal
          onClose={() => setIsProjectModalOpen(false)}
          onProjectCreated={() => fetchData()}
        />
      )}
    </div>
  );
};

export default DashboardPage;
