export type AudioJobStatus =
  | "pending"
  | "processing"
  | "done"
  | "error";

export interface AudioJob {
  id: string;
  user_id: string;
  title: string;
  status: AudioJobStatus;
  source_object_key: string;
  file_size_bytes: number | null;
  duration_sec: number | null;
  summary_text: string | null;
  highlight_object_key: string | null;
  error_message: string | null;
  completed_at: string | null;
  created_at: string;
}


/**
 * Giữ lại để module AI của thành viên khác
 * có thể dùng sau này.
 */
export interface TranscriptionResult {
  id?: string;
  title: string;
  summary: string;
  keyPoints: string[];
  transcript: string;
  duration: string;
  wordCount: number;
  audioUrl?: string;
}


export interface UploadHistoryItem {
  id: string;
  fileName: string;
  type: "audio" | "video";
  size: string;
  duration: string;
  createdAt: string;
  status:
    | "success"
    | "processing"
    | "failed";
}