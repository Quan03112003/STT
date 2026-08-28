export type ProcessingStatus =
  | "success"
  | "processing"
  | "failed"
  | "cancelled";

export interface AdminUser {
  id: string;
  fullName: string;
  email: string;
  role: "ADMIN" | "USER";
  status: "ACTIVE" | "BLOCKED";
  fileCount: number;
  createdAt: string;
}

export interface AdminUserAgentActivity {
  key: string;
  label: string;
  callCount: number;
  failedCount: number;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  lastUsedAt: string | null;
}

export interface AdminUserActivity {
  userId: string;
  fullName: string;
  email: string;
  totalFiles: number;
  totalStorageBytes: number;
  meetingsHosted: number;
  meetingsJoined: number;
  totalMeetings: number;
  totalAgentCalls: number;
  totalInputTokens: number;
  totalOutputTokens: number;
  totalTokens: number;
  lastActiveAt: string | null;
  agentUsage: AdminUserAgentActivity[];
}

export interface ManagedFile {
  id: string;
  name: string;
  owner: string;
  ownerEmail: string;
  type: "Audio" | "Video";
  size: string;
  duration: string;
  uploadedAt: string;
  status: ProcessingStatus;
  summary?: string;
  transcript?: string;
  error?: string;
}

export interface ProcessingJob {
  id: string;
  fileName: string;
  step: string;
  progress: number;
  elapsed: string;
  status: ProcessingStatus;
  error?: string;
  progressStt?: number | null;
  progressDiarize?: number | null;
  rqJobId?: string | null;
}

export interface AdminUploadPoint {
  date: string;
  count: number;
}

export interface AdminUserActivityPoint {
  date: string;
  newUsers: number;
  activeUsers: number;
}

export interface AdminFeatureUsage {
  key: string;
  label: string;
  count: number;
}

export interface AdminAgentUsage {
  key: string;
  label: string;
  count: number;
  failedCount: number;
}

export interface AdminRecentActivity {
  id: string;
  fileName: string;
  ownerEmail: string;
  status: ProcessingStatus;
  createdAt: string;
}

export interface AdminDashboardData {
  totalUsers: number;
  totalFiles: number;
  processingJobs: number;
  totalStorageBytes: number;
  successJobs: number;
  failedJobs: number;
  pendingJobs: number;
  averageProcessingSec: number;
  uploads7d: AdminUploadPoint[];
  userActivity14d: AdminUserActivityPoint[];
  featureUsage: AdminFeatureUsage[];
  activeUsers7d: number;
  totalAgents: number;
  totalAgentCalls: number;
  agentUsage: AdminAgentUsage[];
  recentActivity: AdminRecentActivity[];
}
