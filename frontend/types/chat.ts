/**
 * Kiểu dữ liệu của domain "chat".
 *
 * QUY ƯỚC: các interface ở đây phải KHỚP với Pydantic schema bên backend
 * (`src/models/chat.py`). Backend đổi field → sửa file này ngay.
 */

import type { CitationItem } from "@/types/voice";

/** Khớp với `ChatTurnRequest` trong src/models/chat.py */
export interface ChatTurn {
  role: "user" | "ai";
  content: string;
}

/** Khớp với `ChatRequest` trong src/models/chat.py */
export interface ChatRequest {
  message: string;
  conversation_id?: string | null;
  job_id?: string | null;
  /**
   * Các lượt gần nhất của CHÍNH khung chat AI này. Panel AI không lưu lượt của nó xuống
   * DB, nên không gửi lên thì QueryRewriter không có gì để giải đại từ.
   */
  history?: ChatTurn[];
}

export interface FactHit {
  id: string;
  type: string;
  content: string;
  /** File MP3 gốc chứa fact này — null nếu fact không đến từ audio_job. */
  audio_job_id?: string | null;
  /** Bằng chứng gốc (quote + mốc thời gian) để phát lại audio — có thể nhiều đoạn. */
  citations?: CitationItem[];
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

export interface VoiceSummaryItem {
  order_index: number;
  topic: string | null;
  content: string;
  confidence: number;
  citations: CitationItem[];
}

export interface VoiceMessageInsight {
  message_id: string;
  audio_job_id: string;
  status: "pending" | "processing" | "done" | "error";
  progress_stage: string | null;
  transcript: string | null;
  summary: string | null;
  summary_items: VoiceSummaryItem[];
  error: string | null;
  can_ask: boolean;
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
