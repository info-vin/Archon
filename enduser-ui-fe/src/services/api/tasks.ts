import { Task, Project } from '../../types.ts';
import { NewTaskData, NewProjectData, UpdateTaskData } from './types';
import { callAPI } from './apiClient';

export const tasksApi = {
  async getTasks(
    includeClosed: boolean = false,
    includeUnassigned: boolean = false,
    assigneeId?: string,
    perPage: number = 50,
    excludeLargeFields: boolean = false,
  ): Promise<Task[]> {
    const queryParams = new URLSearchParams({
        include_closed: includeClosed.toString(),
        include_unassigned: includeUnassigned.toString(),
        per_page: perPage.toString()
    });
    if (assigneeId) queryParams.append('assignee_id', assigneeId);
    if (excludeLargeFields) queryParams.append('exclude_large_fields', 'true');

    const data = await callAPI<any>(`/api/tasks?${queryParams.toString()}`);
    if (Array.isArray(data)) return data;
    if (data && typeof data === 'object' && Array.isArray(data.tasks)) return data.tasks;
    return [];
  },

  async getTask(taskId: string): Promise<Task | null> {
    const data = await callAPI<any>(`/api/tasks/${taskId}`);
    if (data && typeof data === 'object' && data.task) return data.task;
    return data || null;
  },

  async deleteTask(taskId: string): Promise<void> {
    await callAPI(`/api/tasks/${taskId}`, {
        method: 'DELETE'
    });
  },

  async getProjects(includeContent: boolean = true): Promise<Project[]> {
    const query = includeContent ? '?include_computed_status=true' : '?include_computed_status=true&include_content=false';
    const data = await callAPI<any>(`/api/projects${query}`);
    if (Array.isArray(data)) return data;
    if (data && typeof data === 'object' && Array.isArray(data.projects)) return data.projects;
    return [];
  },

  async createProject(projectData: NewProjectData): Promise<{ project: Project }> {
    return await callAPI<{ project: Project }>('/api/projects', {
        method: 'POST',
        body: JSON.stringify(projectData)
    });
  },

  async createTask(task_data: NewTaskData): Promise<Task> {
    const { assigneeId, ...rest } = task_data;
    const payload = {
      ...rest,
      assignee_id: assigneeId,
      is_recurring: task_data.is_recurring,
      crawler_target_id: task_data.crawler_target_id,
      schedule_config: task_data.schedule_config
    };

    const res = await callAPI<{ message: string; task: Task }>('/api/tasks', {
        method: 'POST',
        body: JSON.stringify(payload)
    });
    if (!res?.task?.id) {
      throw new Error('CreateTaskResponse missing task.id');
    }
    return res.task;
  },

  async updateTask(taskId: string, updates: UpdateTaskData): Promise<Task> {
    const { assigneeId, ...rest } = updates;
    const payload = { ...rest, assignee_id: assigneeId };
    const res = await callAPI<{ message: string; task: Task }>(`/api/tasks/${taskId}`, {
        method: 'PATCH',
        body: JSON.stringify(payload)
    });
    if (!res?.task?.id) {
      throw new Error(`UpdateTaskResponse missing task.id for ${taskId}`);
    }
    if (res.task.id !== taskId) {
      throw new Error(`UpdateTaskResponse task.id mismatch: requested=${taskId} received=${res.task.id}`);
    }
    return res.task;
  },

  async refineTaskDescription(title: string, description: string): Promise<string> {
    const data = await callAPI<{ refined_description: string }>('/api/tasks/refine-description', {
        method: 'POST',
        body: JSON.stringify({ title, description })
    });
    return data.refined_description;
  },

  async generateTaskFromAlert(alertId: string, assigneeId?: string): Promise<any> {
    return await callAPI('/api/tasks/generate-from-alert', {
        method: 'POST',
        body: JSON.stringify({ alert_id: alertId, assignee_id: assigneeId })
    });
  },

  async getPendingChanges(): Promise<any[]> {
    return await callAPI<any[]>('/api/changes');
  },

  async approveChange(changeId: string): Promise<any> {
    return await callAPI(`/api/changes/${changeId}/approve`, {
        method: 'POST'
    });
  },

  async rejectChange(changeId: string): Promise<any> {
    return await callAPI(`/api/changes/${changeId}/reject`, {
        method: 'POST'
    });
  }
};
