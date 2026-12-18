export enum EmployeeRole {
  SYSTEM_ADMIN = 'system_admin',
  ADMIN = 'admin',
  MANAGER = 'manager',
  PROJECT_MANAGER = 'project_manager', // Legacy, treat as MANAGER
  SENIOR_MEMBER = 'senior_member', // Legacy, treat as MEMBER
  MEMBER = 'member',
  EMPLOYEE = 'employee', // Alias for MEMBER
  SALES = 'sales',
  MARKETING = 'marketing',
  VIEWER = 'viewer',
  AI_AGENT = 'ai_agent'
}

export const ROLE_DISPLAY_NAMES: Record<string, string> = {
    [EmployeeRole.SYSTEM_ADMIN]: 'SYSTEM ADMIN',
    [EmployeeRole.ADMIN]: 'ADMIN',
    [EmployeeRole.MANAGER]: 'MANAGER',
    [EmployeeRole.PROJECT_MANAGER]: 'PROJECT MANAGER',
    [EmployeeRole.SENIOR_MEMBER]: 'SENIOR MEMBER',
    [EmployeeRole.MEMBER]: 'MEMBER',
    [EmployeeRole.EMPLOYEE]: 'EMPLOYEE',
    [EmployeeRole.SALES]: 'SALES',
    [EmployeeRole.MARKETING]: 'MARKETING',
    [EmployeeRole.VIEWER]: 'VIEWER',
    [EmployeeRole.AI_AGENT]: 'AI AGENT'
};

// ⚡ Bolt: Pre-calculate an array of formatted roles to eliminate O(N) regex `.replace().toUpperCase()` inside `.map()` render loops
export const FORMATTED_ROLES = Object.values(EmployeeRole).map(role => ({
    value: role,
    label: ROLE_DISPLAY_NAMES[role] || (role as string).replace(/_/g, ' ').toUpperCase()
}));

// ⚡ Bolt: Static dictionary lookup for O(1) single-role formatting
export const FORMATTED_ROLES_MAP = FORMATTED_ROLES.reduce((acc, curr) => {
    acc[curr.value] = curr.label;
    return acc;
}, {} as Record<string, string>);

export enum TaskStatus {
  TODO = 'todo',
  DOING = 'doing',
  REVIEW = 'review',
  DONE = 'done'
}

export enum TaskPriority {
  LOW = 'low',
  MEDIUM = 'medium',
  HIGH = 'high',
  CRITICAL = 'critical'
}

export type ViewMode = 'list' | 'table' | 'kanban' | 'gantt';
export type SortableTaskKeys = 'title' | 'due_date' | 'priority' | 'status' | 'completed_at' | 'created_at';
export type SortDirection = 'ascending' | 'descending';

export interface Employee {
  id: string;
  employeeId: string;
  name: string;
  email: string;
  department: string;
  position: string;
  status: 'active' | 'inactive' | 'suspended';
  role: EmployeeRole;
  avatar: string;
  permissions?: string[];
  permission_overrides?: Record<string, boolean>;
}

export interface Project {
  id: string;
  title: string;
  description: string;
  status: 'planning' | 'active' | 'completed' | 'on_hold';
  projectManagerId: string;
  computed_status?: 'not_started' | 'in_progress' | 'completed' | null;
}

export interface Task {
  id: string;
  project_id: string;
  parent_task_id?: string;
  title: string;
  description: string;
  status: TaskStatus;
  assignee?: string; // Changed from assigneeId to match DB schema (TEXT field)
  assignee_id?: string | null;
  task_order: number;
  priority: TaskPriority;
  feature?: string | null;
  due_date: string; // ISO string
  created_at: string; // ISO string
  updated_at: string; // ISO string
  completed_at?: string; // ISO string
  is_recurring?: boolean;
  crawler_target_id?: string | null;
  schedule_config?: any;
  agent_output?: any;
  ai_metrics?: {
    total_tokens: number;
    total_cost_usd: number;
    is_ai_powered: boolean;
  };
  sources?: {
    source_id: string;
    type: string;
    title?: string;
    url?: string;
  }[];
  attachments?: {
    file_name: string;
    url: string;
    description?: string;
    uploaded_at?: string;
  }[];
}

export interface NewTaskData {
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  assigneeId: string | null;
  collaborator_agent_ids?: string[];
  due_date: string;
  project_id: string;
  knowledge_source_ids?: string[];
  is_recurring?: boolean;
  crawler_target_id?: string | null;
  schedule_config?: any;
}

export interface UpdateTaskData extends Partial<NewTaskData> {
  id: string;
}

// Replaced AuditLog with DocumentVersion to match the provided SQL schema
export interface DocumentVersion {
  id: string;
  project_id: string | null;
  task_id: string | null;
  field_name: string;
  version_number: number;
  content: any; // JSONB
  change_summary: string | null;
  change_type: string;
  created_by: string;
  created_at: string;
}

export enum ChangeStatus {
  PENDING = 'pending',
  APPROVED = 'approved',
  REJECTED = 'rejected',
  EXECUTED = 'executed',
  FAILED = 'failed'
}

export enum ChangeType {
  FILE = 'file',
  GIT = 'git',
  SHELL = 'shell',
  BLOG = 'blog'
}

export interface CrawlerTarget {
  id: string;
  target_url: string;
  description: string;
  is_active: boolean;
  update_frequency: string;
  whitelist: string[];
  last_crawled_at?: string;
  created_at: string;
  updated_at: string;
}

export interface ProposedChange {
  id: string;
  created_at: string;
  status: ChangeStatus;
  type: ChangeType;
  request_payload: {
    file_path?: string;
    new_content?: string;
    old_content?: string;
    command?: string;
    [key: string]: any;
  };
  change_summary?: string;
  approved_by?: string;
  approved_at?: string;
  executed_at?: string;
  execution_log?: string;
}

export interface BlogPost {
    id: string;
    title: string;
    excerpt: string;
    content?: string;
    hashtags?: string;
    authorName: string;
    publishDate: string; // ISO String
    imageUrl: string;
    status: 'draft' | 'review' | 'published' | 'changes_requested';
    ai_score?: number;
    review_notes?: string;
    generation_metadata?: {
        citations?: {
            id: string;
            title: string;
            url: string;
            snippet?: string;
        }[];
        [key: string]: any;
    };
}

export interface AssignableUser {
  id: string;
  name: string;
  role: string;
  tools?: string[];
  description?: string;
}



export interface TaskStats {
    name: string;
    value: number;
}



export interface MemberPerformance {
    name: string;
    completed_tasks: number;
}



export interface JobData {
    title: string;
    company: string;
    location?: string;
    salary?: string;
    url?: string;
    description?: string;
    description_full?: string;
    skills?: string[];
    source: string;
    identified_need?: string; // AI inferred business need
}

export interface SystemOverview {
    status: 'healthy' | 'degraded' | 'unknown';
    rag: {
        status: string;
        details?: any;
    };
    integrity_score?: number;
    errors_24h: number;
    active_agents: { id: string; name: string; role?: string; status: string }[];
    cost_24h: number;
    knowledge_stats?: { total_nodes: number; total_chunks: number };
    ethics_status?: { violations_24h: number };
    collab_score?: number;
    velocity_score?: number;
    velocity_in_days?: number;
    timestamp: string;
}

export interface AiUsageStats {
    total_budget: number;
    total_used: number;
    usage_percentage: number;
    usage_by_user: {
        name: string;
        calls: number;
        tokens: number;
    }[];
    // New fields for Admin
    total_cost_usd?: number;
    daily_costs?: {
        date: string;
        cost: number;
        request_count: number;
        models: string[];
        agent_costs?: Record<string, number>;
    }[];
    is_real_data?: boolean;
}

export interface AlertItem {
    id: string;
    level: string;
    message: string;
    details?: {
        company?: string;
        enrichment_score?: number;
        days_stale?: number;
        status?: string;
        [key: string]: any;
    };
    created_at: string;
}

export type ApprovalItem = BlogPost | any; // Union type for stronger typing later

export interface ModelHealth {
    model: string;
    agent: string;
    provider: string;
    status: 'healthy' | 'offline';
    latency_ms: number | null;
}

export interface AiHealthStatus {
    status: 'healthy' | 'degraded' | 'unhealthy';
    models: ModelHealth[];
    timestamp: string;
    error?: string;
}
