"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { useChat } from "@/hooks/useChat";
import { formatMs } from "@/lib/utils";

type Props = {
  conversationId: string | null;
};

export function AICompanion({ conversationId }: Props) {
  const { messages, isLoading, error, sendMessage } = useChat({ conversationId });
  const [question, setQuestion] = useState("");

  async function handleSend() {
    const text = question.trim();
    if (!text || isLoading || !conversationId) return;
    setQuestion("");
    await sendMessage(text);
  }

  return (
    <aside className="panel ai-side">
      <div className="ai-header">
        <div className="ai-avatar">
          <Icon name="sparkles" size={28} />
        </div>
        <div>
          <h3>AI Companion</h3>
          <p>Chỉ hỏi transcript, tóm tắt và tin nhắn của hội thoại đang mở.</p>
        </div>
      </div>

      <div className="ai-section">
        <span className="ai-title">Hội thoại</span>
        <div className="ai-history">
          {messages.length === 0 && !isLoading ? (
            <div className="ai-turn">
              <span>
                Hỏi về quyết định, việc cần làm hoặc nội dung voice trong hội thoại này.
              </span>
            </div>
          ) : null}
          {messages.map((message) => (
            <div key={message.id} className="ai-turn">
              <strong>
                {message.sender_role === "user" ? "Bạn" : "AI"}
              </strong>
              <span>{message.content}</span>
              {message.citations && message.citations.length > 0 ? (
                <ul className="message-citations">
                  {message.citations.map((citation, index) => {
                    const startMs = citation.citations?.[0]?.start_ms ?? null;
                    return (
                      <li key={citation.id}>
                        [F{index + 1}]
                        {startMs != null ? ` ${formatMs(startMs)}` : ""}
                        {" "}
                        {citation.type}: {citation.content}
                      </li>
                    );
                  })}
                </ul>
              ) : null}
            </div>
          ))}
          {isLoading ? (
            <div className="ai-turn">
              <span>Đang tìm trong bộ nhớ sự kiện...</span>
            </div>
          ) : null}
        </div>
        {error ? <p className="form-error">{error}</p> : null}
        <textarea
          rows={4}
          value={question}
          disabled={!conversationId || isLoading}
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void handleSend();
            }
          }}
          placeholder={
            conversationId
              ? "Ví dụ: voice vừa gửi đã chốt việc gì?"
              : "Chọn một hội thoại trước"
          }
        />
        <Button
          type="button"
          className="w-full mt-3"
          disabled={!conversationId || !question.trim() || isLoading}
          onClick={() => void handleSend()}
        >
          <Icon name="send" size={16} />
          {isLoading ? "Đang hỏi..." : "Gửi tới AI"}
        </Button>
      </div>
    </aside>
  );
}
