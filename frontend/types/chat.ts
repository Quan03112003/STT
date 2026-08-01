/**
 * Kiểu dữ liệu của domain "chat".
 *
 * QUY ƯỚC: các interface ở đây phải KHỚP với Pydantic schema bên backend
 * (`src/models/chat.py`). Backend đổi field → sửa file này ngay.
 */

/** Khớp với `ChatRequest` trong src/models/chat.py */
export interface ChatRequest {
  message: string;
}

/** Khớp với `ChatResponse` trong src/models/chat.py */
export interface ChatResponse {
  response: string;
  analysis: string;
}

/** Tin nhắn hiển thị trên UI (chỉ tồn tại ở frontend). */
export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAt: number;
}
