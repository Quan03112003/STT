"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { useChat } from "@/hooks/useChat";
import { formatMs } from "@/lib/utils";

export function AICompanion() {
  const { messages, isLoading, error, sendMessage } = useChat();
  const [question, setQuestion] = useState("");

  async function handleSend() {
    const text = question.trim();
    if (!text || isLoading) return;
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
          <p>Hỏi về sự kiện đã trích từ cuộc họp đã tóm tắt.</p>
        </div>
      </div>

      <div className="ai-section">
        <span className="ai-title">Hội thoại</span>
        <div className="ai-history">
          {messages.length === 0 && !isLoading ? (
            <div className="ai-turn">
              <span>
                Hỏi về quyết định, việc cần làm hoặc hạn từ các file đã tóm tắt.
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
                  {message.citations.map((citation, index) => (
                    <li key={citation.id}>
                      [F{index + 1}]
                      {citation.start_ms != null ? ` ${formatMs(citation.start_ms)}` : ""}
                      {" "}
                      {citation.type}: {citation.content}
                    </li>
                  ))}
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
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void handleSend();
            }
          }}
          placeholder="Ví dụ: tuần trước chốt LLM nào?"
        />
        <Button
          type="button"
          className="w-full mt-3"
          disabled={!question.trim() || isLoading}
          onClick={() => void handleSend()}
        >
          <Icon name="send" size={16} />
          {isLoading ? "Đang hỏi..." : "Gửi tới AI"}
        </Button>
      </div>
    </aside>
  );
}
