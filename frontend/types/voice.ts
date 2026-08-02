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
  status: "success" | "processing" | "failed";
}
