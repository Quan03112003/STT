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
  recentActivity: AdminRecentActivity[];
}