export type AudioJobStatus =
  | "pending"
  | "processing"
  | "done"
  | "error";


export interface DashboardRecentFile {
  id: string;
  title: string;
  file_name: string;
  status: AudioJobStatus;
  file_size_bytes: number;
  duration_sec: number | null;
  created_at: string;
}


export interface DashboardOverview {
  user_name: string;

  total_files: number;
  pending_files: number;
  files_this_month: number;
  storage_bytes: number;

  recent_files: DashboardRecentFile[];
}