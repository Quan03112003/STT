/**
 * Kiểu dữ liệu của domain "chat".
 *
 * QUY ƯỚC: các interface ở đây phải KHỚP với Pydantic schema bên backend
 * (`src/models/chat.py`). Backend đổi field → sửa file này ngay.
 */

/** Khớp với `ChatRequest` trong src/models/chat.py */
export interface ChatRequest {
  message: string;
  conversation_id?: string | null;
  job_id?: string | null;
}

export interface FactHit {
  id: string;
  type: string;
  content: string;
  start_ms?: number | null;
  end_ms?: number | null;
}

/** Khớp với `ChatResponse` trong src/models/chat.py */
export interface ChatResponse {
  response: string;
  analysis: string;
  citations?: FactHit[];
}

export interface ConversationParticipant {
  id: string;
  email: string;
  full_name: string;
  avatar_url: string | null;
  role: "admin" | "user";
}

export interface ConversationMembers {
  members: ConversationParticipant[];
  can_manage_members: boolean;
  manager_id: string | null;
}

export interface ConversationSummary {
  id: string;
  type: "direct" | "group" | "assistant";
  name: string | null;
  created_at: string;
  updated_at: string;
  partner: ConversationParticipant | null;
  last_message: string | null;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  sender_id: string | null;
  sender_role: "user" | "group_ai" | "assistant_ai";
  type: "text" | "voice";
  content: string | null;
  citations?: FactHit[];

  /**
   * URL tạm thời do backend tạo từ Cloudflare R2.
   * Chỉ có giá trị khi type = "voice".
   */
  audio_url: string | null;

  /**
   * Thời lượng file ghi âm theo giây.
   */
  audio_duration_sec: number | null;

  /** Audio job dùng chung pipeline PhoWhisper + tóm tắt của trang Voice. */
  audio_job_id: string | null;
  voice_processing_status: "pending" | "processing" | "done" | "error" | null;
  voice_summary: string | null;
  voice_error: string | null;

  created_at: string;
  sender_name: string | null;
}

export type CreateConversationPayload =
  | {
      participant_id: string;
    }
  | {
      member_ids: string[];
      name?: string;
    };

export type Message = ChatMessage;
