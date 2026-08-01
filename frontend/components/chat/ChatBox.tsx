"use client";

/**
 * Component theo tính năng (feature component) — được đặt trong thư mục con
 * theo domain: components/chat/, components/voice/, components/auth/...
 *
 * `"use client"` bắt buộc khi component có useState/useEffect/onClick.
 * Không có dòng này thì mặc định là Server Component và sẽ lỗi khi dùng hook.
 */

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { useChat } from "@/hooks/useChat";
import { formatTime } from "@/lib/utils";

export function ChatBox() {
  const { messages, isLoading, error, sendMessage } = useChat();
  const [input, setInput] = useState("");

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    await sendMessage(input);
    setInput("");
  }

  return (
    <section className="chat-box">
      <div className="chat-messages">
        {messages.length === 0 && <p className="muted">Nhập câu hỏi để bắt đầu.</p>}
        {messages.map((m) => (
          <div key={m.id} className={`chat-message chat-message-${m.role}`}>
            <p>{m.content}</p>
            <time className="muted">{formatTime(m.createdAt)}</time>
          </div>
        ))}
        {isLoading && <p className="muted">Agent đang trả lời…</p>}
        {error && <p className="error">{error}</p>}
      </div>

      <form className="chat-input" onSubmit={handleSubmit}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Nhập tin nhắn…"
          disabled={isLoading}
        />
        <Button type="submit" disabled={isLoading || !input.trim()}>
          Gửi
        </Button>
      </form>
    </section>
  );
}
