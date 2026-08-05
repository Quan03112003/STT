"use client";

import { authStore } from "@/lib/authStore";
import type { ChatMessage, ConversationSummary } from "@/types/chat";

interface Props {
  messages: ChatMessage[];
  conversation: ConversationSummary | null;
}

export function MessageList({ messages, conversation }: Props) {
  const currentUser = authStore.getUser();

  if (!conversation) {
    return <div className="message-stream"><p className="conversation-title">Chọn một cuộc trò chuyện để xem lịch sử.</p></div>;
  }

  return (
    <div className="message-stream">
      <div className="date-divider">Hôm nay</div>

      {messages.length === 0 && <p className="conversation-title">Chưa có tin nhắn nào. Hãy gửi lời chào đầu tiên.</p>}

      {messages.map((message) => {
        const isMine = message.sender_id === currentUser?.id;
        return (
          <div key={message.id} className={`message ${isMine ? "user" : "member"}`}>
            <div className="message-content">
              <div className="message-top">
                <strong>{isMine ? "Bạn" : message.sender_name ?? "Người dùng"}</strong>
                <span>{new Date(message.created_at).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" })}</span>
              </div>
              <p>{message.content}</p>
            </div>
          </div>
        );
      })}
    </div>
  );
}