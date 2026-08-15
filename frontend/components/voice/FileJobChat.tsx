"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { useAudioSnippet } from "@/hooks/useAudioSnippet";
import { useChat } from "@/hooks/useChat";
import { formatDuration } from "@/lib/utils";

import type { FactHit } from "@/types/chat";

type Props = {
  jobId: string;
  jobTitle: string;
  ready: boolean;
};

/** Đoạn nghe lại cho 1 fact = hợp các mốc bằng chứng của nó (min start -> max end) — một
 * nút phát duy nhất dưới mỗi [F], không tách nhỏ theo từng câu trích. */
function khoangPhat(hit: FactHit): { startMs: number; endMs: number } | null {
  if (!hit.audio_job_id || !hit.citations || hit.citations.length === 0) return null;
  const startMs = Math.min(...hit.citations.map((c) => c.start_ms));
  const endMs = Math.max(...hit.citations.map((c) => c.end_ms));
  return { startMs, endMs };
}

export function FileJobChat({ jobId, jobTitle, ready }: Props) {
  const { messages, isLoading, error, sendMessage } = useChat({ jobId });
  const [question, setQuestion] = useState("");
  const { phatDoan, doanDangPhat, dangTai: dangTaiAudio, loi: loiAudio } = useAudioSnippet(jobId);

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
                {message.citations.map((citation, index) => {
                  const doan = khoangPhat(citation);
                  const dangPhatDung =
                    doan !== null &&
                    doanDangPhat !== null &&
                    doanDangPhat.startMs === doan.startMs &&
                    doanDangPhat.endMs === doan.endMs;
                  return (
                    <li key={citation.id} className="message-citation-row">
                      <span>
                        [F{index + 1}] {citation.type}: {citation.content}
                      </span>
                      {doan ? (
                        <button
                          type="button"
                          className="message-citation-play"
                          disabled={dangTaiAudio}
                          onClick={() => void phatDoan(doan.startMs, doan.endMs)}
                          title={
                            dangPhatDung
                              ? "Dừng"
                              : `Nghe lại (${formatDuration((doan.endMs - doan.startMs) / 1000)})`
                          }
                        >
                          <Icon name={dangPhatDung ? "stop" : "play"} size={12} />
                          {formatDuration((doan.endMs - doan.startMs) / 1000)}
                        </button>
                      ) : null}
                    </li>
                  );
                })}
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

      {loiAudio ? <p className="form-error">{loiAudio}</p> : null}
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
