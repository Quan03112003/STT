/** Khớp với DTO trong `src/models/meeting.py`. */

import type { CuratorSpan, OperationState, TuTrongDoan } from "@/types/voice";

export type MeetingParticipant = {
  user_id: string;
  email: string;
  full_name: string;
  avatar_url: string | null;
  is_host: boolean;
  is_muted: boolean;
  is_camera_off: boolean;
  joined_at: string;
  left_at: string | null;
};

export type MeetingMessage = {
  id: string;
  meeting_id: string;
  sender_id: string;
  sender_name: string;
  content: string;
  created_at: string;
};

export type MeetingDetail = {
  id: string;
  title: string;
  room_name: string;
  mode: "online" | "offline" | string;
  status: "scheduled" | "live" | "ended" | string;
  host_id: string;
  has_password: boolean;
  started_at: string | null;
  ended_at: string | null;
  duration_sec: number;
  recording_url: string | null;
  progress_stage: string | null;
  progress_pct: number | null;
  participants: MeetingParticipant[];
  messages: MeetingMessage[];
};

export type MeetingSummary = {
  id: string;
  title: string;
  room_name: string;
  mode: "online" | "offline" | string;
  status: string;
  is_host: boolean;
  has_transcript: boolean;
  has_summary: boolean;
  processing_status: "live" | "processing" | "transcript_ready" | "ready" | "failed" | string;
  progress_stage: string | null;
  progress_pct: number | null;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  duration_sec: number;
  recording_url: string | null;
  participant_count: number;
};

export type LiveKitToken = {
  token: string;
  url: string;
  room_name: string;
  identity: string;
};

export type MeetingSpeakerRecording = {
  user_id: string;
  full_name: string;
  is_host: boolean;
  download_url: string;
  file_size_bytes: number | null;
  filename: string;
  start_ms: number;
  end_ms: number;
};

export type MeetingTranscriptSpeaker = {
  speaker_user_id: string;
  speaker_label: string;
  is_host: boolean;
  /** Tên trần (không có tiền tố vai trò như "Host - "). */
  display_name: string;
  avatar_url: string | null;
};

/**
 * Một đoạn transcript họp.
 *
 * Các trường màu/âm thanh cố ý TRÙNG TÊN với `TranscriptSegmentItem` của màn file MP3
 * (`types/voice.ts`), để cả hai màn dùng chung `lib/curatorSpans.ts` và không bao giờ có
 * hai định nghĩa "chữ vàng nghĩa là gì".
 */
export type MeetingTranscriptSegment = {
  id: string;
  start_ms: number;
  end_ms: number;
  text_raw: string;
  text_cleaned: string;
  speaker_label: string | null;
  speaker_user_id: string | null;
  /** Độ tin cậy ÂM HỌC của PhoWhisper (0..1); null = không đo được. */
  confidence?: number | null;
  needs_review?: boolean;
  words?: TuTrongDoan[] | null;
  /** "curator" | "human" | null (chưa có bản sạch / bản ghi cũ không rõ tác giả). */
  text_cleaned_by?: string | null;
  /** True = AI Curator đã đổi nội dung đoạn này (KHÔNG bật cho bản người dùng sửa tay). */
  curator_called?: boolean;
  curator_spans?: CuratorSpan[] | null;
  /**
   * True = router đã gửi đoạn này sang DeepSeek nhưng nó KHÔNG sửa được gì.
   * Rủi ro còn nguyên -> tô ĐỎ. Khác với "chưa bao giờ được xét" (không có provenance).
   */
  curator_unresolved?: boolean;
};

export type MeetingTranscriptBlock = {
  block_id: string;
  header: string;
  start_ms: number;
  end_ms: number;
  segments: MeetingTranscriptSegment[];
};

export type MeetingTranscript = {
  meeting_id: string;
  title: string;
  total_duration_sec: number;
  status: string;
  progress_stage: string | null;
  progress_pct: number | null;
  speakers: MeetingTranscriptSpeaker[];
  blocks: MeetingTranscriptBlock[];
  active_operation?: OperationState | null;
  /** Ngưỡng tô đỏ backend đang áp dụng; thiếu thì FE lùi về NGUONG_TIN_CAY_MAC_DINH. */
  confidence_threshold?: number;
  /** Nguồn audio để bấm-nghe; null = cuộc họp chưa có bản ghi. */
  recording_url?: string | null;
};

export type OfflineLiveTranscript = {
  meeting_id: string;
  status: "live" | "ready" | string;
  last_received_sequence: number;
  last_processed_sequence: number;
  lag_chunks: number;
  last_error: string | null;
  segments: Array<{ start_ms: number; end_ms: number; speaker_label: string; text: string }>;
};

export type LiveMeetingSummary = {
  meeting_id: string;
  title: string;
  status: string;
  is_host: boolean;
  segment_count: number;
  start_ms: number;
  end_ms: number;
  overview: string | null;
  items: Array<{ topic?: string; content?: string; evidence?: unknown[] }>;
  highlights: Array<{ start_ms?: number; end_ms?: number; label?: string }>;
  facts: Array<{ type?: string; content?: string; needs_review?: boolean }>;
  fact_warnings: string[];
  pipeline_error: string | null;
  progress_stage?: string | null;
  progress_pct?: number;
  active_operation?: OperationState | null;
};

export type MeetingInvite = {
  id: string;
  meeting_id: string;
  meeting_title: string;
  room_name: string;
  invited_by_name: string;
  created_at: string;
};