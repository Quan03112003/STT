"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { useChat } from "@/hooks/useChat";
import { formatMs } from "@/lib/utils";

type Props = {
  jobId: string;
  jobTitle: string;
  ready: boolean;
};

export function FileJobChat({ jobId, jobTitle, ready }: Props) {
  const { messages, isLoading, error, sendMessage } = useChat({ jobId });
  const [question, setQuestion] = useState("");

  async function handleSend() {
    const text = question.trim();
    if (!text || isLoading || !ready) return;
    setQuestion("");
    await sendMessage(text);
  }

  return (
    <aside className="panel file-job-chat">
      <div className="file-job-chat-head">
        <span className="eyebrow">HỎI FILE NÀY</span>
        <h3>Chat theo file</h3>
        <p>
          Chỉ dùng sự kiện đã trích từ <b>{jobTitle}</b>. Không hỏi file khác.
        </p>
      </div>

      <div className="file-job-chat-thread">
        {!ready ? (
          <div className="ai-turn">
            <span>Tóm tắt file trước, rồi hỏi về quyết định / việc cần làm / hạn trong file này.</span>
          </div>
        ) : null}
        {ready && messages.length === 0 && !isLoading ? (
          <div className="ai-turn">
            <span>Ví dụ: file này chốt gì? Ai nhận việc? Còn câu hỏi nào bỏ ngỏ?</span>
          </div>
        ) : null}
        {messages.map((message) => (
          <div key={message.id} className="ai-turn">
            <strong>{message.sender_role === "user" ? "Bạn" : "AI"}</strong>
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
            <span>Đang tìm trong sự kiện của file...</span>
          </div>
        ) : null}
      </div>

      {error ? <p className="form-error">{error}</p> : null}

      <textarea
        rows={3}
        value={question}
        disabled={!ready || isLoading}
        onChange={(event) => setQuestion(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            void handleSend();
          }
        }}
        placeholder={ready ? "Hỏi về nội dung file này..." : "Cần tóm tắt xong mới hỏi"}
      />
      <Button
        type="button"
        className="w-full mt-3"
        disabled={!ready || !question.trim() || isLoading}
        onClick={() => void handleSend()}
      >
        <Icon name="send" size={16} />
        {isLoading ? "Đang hỏi..." : "Hỏi file này"}
      </Button>
    </aside>
  );
}
