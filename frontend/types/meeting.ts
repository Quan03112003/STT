/** Khớp với DTO trong `src/models/meeting.py`. */

import type { OperationState } from "@/types/voice";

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
};

export type MeetingTranscriptSegment = {
  id: string;
  start_ms: number;
  end_ms: number;
  text_raw: string;
  text_cleaned: string;
  speaker_label: string | null;
  speaker_user_id: string | null;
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
