/** Khớp với DTO trong `src/models/meeting.py`. */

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
  status: "scheduled" | "live" | "ended" | string;
  host_id: string;
  has_password: boolean;
  started_at: string | null;
  ended_at: string | null;
  duration_sec: number;
  recording_url: string | null;
  participants: MeetingParticipant[];
  messages: MeetingMessage[];
};

export type MeetingSummary = {
  id: string;
  title: string;
  room_name: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  duration_sec: number;
  recording_url: string | null;
  participant_count: number;
};
