"use client";

import { useEffect, useRef, useState } from "react";

import { RewriteCompare } from "@/components/chat/RewriteCompare";
import { Icon } from "@/components/ui/Icon";
import { useAudioSnippet } from "@/hooks/useAudioSnippet";
import { useChat } from "@/hooks/useChat";
import { formatDuration } from "@/lib/utils";

import type { FactHit } from "@/types/chat";

type Props = {
  jobId: string;
  jobTitle: string;
  ready: boolean;
  onClose?: () => void;
};

/**
 * Một fact chỉ có một nút nghe lại ok.
 * Khoảng phát = citation sớm nhất -> citation muộn nhất.
 */
function khoangPhat(hit: FactHit): { startMs: number; endMs: number } | null {
  if (!hit.audio_job_id || !hit.citations || hit.citations.length === 0) {
    return null;
  }

  const startMs = Math.min(...hit.citations.map((citation) => citation.start_ms));
  const endMs = Math.max(...hit.citations.map((citation) => citation.end_ms));

  return { startMs, endMs };
}

export function FileJobChat({
  jobId,
  jobTitle,
  ready,
  onClose,
}: Props) {
  const { messages, isLoading, error, sendMessage } = useChat({ jobId });
  const [question, setQuestion] = useState("");
  const threadEndRef = useRef<HTMLDivElement | null>(null);

  const {
    phatDoan,
    doanDangPhat,
    dangTai: dangTaiAudio,
    loi: loiAudio,
  } = useAudioSnippet(jobId);

  useEffect(() => {
    threadEndRef.current?.scrollIntoView({
      behavior: "smooth",
      block: "end",
    });
  }, [messages.length, isLoading]);

  async function handleSend() {
    const text = question.trim();

    if (!text || isLoading || !ready) {
      return;
    }

    setQuestion("");
    await sendMessage(text);
  }

  return (
    <aside className="file-job-chat">
      <header className="file-job-chat-head">
        <div className="file-job-chat-head-main">
          <span className="file-job-chat-avatar">
            <Icon name="sparkles" size={18} />
          </span>

          <div className="file-job-chat-title">
            <div>
              <b>Hỏi file này</b>
              <span className="file-job-chat-online">
                <i />
                AI trợ lý
              </span>
            </div>

            <small title={jobTitle}>{jobTitle}</small>
          </div>
        </div>

        {onClose ? (
          <button
            type="button"
            className="file-job-chat-close"
            onClick={onClose}
            aria-label="Đóng chatbot"
            title="Đóng chatbot"
          >
            <Icon name="close" size={18} />
          </button>
        ) : null}
      </header>

      <div className="file-job-chat-thread">
        <div className="file-chat-day-divider">
          <span>Trợ lý AI của VinaVoice</span>
        </div>

        {!ready ? (
          <div className="file-chat-message-row assistant">
            <span className="file-chat-message-avatar">
              <Icon name="sparkles" size={15} />
            </span>

            <div className="file-chat-message-content">
              <span className="file-chat-sender">AI</span>
              <div className="file-chat-bubble assistant">
                <p>
                  File này chưa sẵn sàng để hỏi. Hãy hoàn tất chuyển thành văn bản
                  và tóm tắt trước.
                </p>
              </div>
            </div>
          </div>
        ) : null}

        {ready && messages.length === 0 && !isLoading ? (
          <div className="file-chat-message-row assistant">
            <span className="file-chat-message-avatar">
              <Icon name="sparkles" size={15} />
            </span>

            <div className="file-chat-message-content">
              <span className="file-chat-sender">AI</span>

              <div className="file-chat-bubble assistant">
                <p>
                  Tôi đã sẵn sàng trả lời câu hỏi dựa trên nội dung của file này.
                </p>

                <p>Bạn có thể hỏi như:</p>

                <div className="file-chat-suggestions">
                  <button
                    type="button"
                    onClick={() => setQuestion("File này chốt những gì?")}
                  >
                    File này chốt những gì?
                  </button>

                  <button
                    type="button"
                    onClick={() => setQuestion("Ai được giao việc gì?")}
                  >
                    Ai được giao việc gì?
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      setQuestion("Có deadline nào được nhắc tới không?")
                    }
                  >
                    Có deadline nào?
                  </button>
                </div>
              </div>
            </div>
          </div>
        ) : null}

        {messages.map((message) => {
          const isUser = message.sender_role === "user";

          return (
            <div
              key={message.id}
              className={`file-chat-message-row ${
                isUser ? "user" : "assistant"
              }`}
            >
              {!isUser ? (
                <span className="file-chat-message-avatar">
                  <Icon name="sparkles" size={15} />
                </span>
              ) : null}

              <div className="file-chat-message-content">
                <span className="file-chat-sender">{isUser ? "Bạn" : "AI"}</span>

                <div
                  className={`file-chat-bubble ${
                    isUser ? "user" : "assistant"
                  }`}
                >
                  <p>{message.content}</p>

                  {!isUser ? (
                    <RewriteCompare
                      variants={message.rewrite_variants}
                      history={message.rewrite_history}
                    />
                  ) : null}

                  {!isUser && message.citations && message.citations.length > 0 ? (
                    <div className="file-chat-citations">
                      <div className="file-chat-citations-title">
                        <Icon name="files" size={13} />
                        <span>Nguồn trong file</span>
                      </div>

                      <ul>
                        {message.citations.map((citation, index) => {
                          const doan = khoangPhat(citation);
                          const dangPhatDung =
                            doan !== null &&
                            doanDangPhat !== null &&
                            doanDangPhat.startMs === doan.startMs &&
                            doanDangPhat.endMs === doan.endMs;

                          return (
                            <li key={citation.id} className="file-chat-citation">
                              <div className="file-chat-citation-content">
                                <span className="file-chat-citation-number">
                                  F{index + 1}
                                </span>

                                <div>
                                  <b>{citation.type}</b>
                                  <p>{citation.content}</p>
                                </div>
                              </div>

                              {doan ? (
                                <button
                                  type="button"
                                  className="file-chat-citation-play"
                                  disabled={dangTaiAudio}
                                  onClick={() =>
                                    void phatDoan(doan.startMs, doan.endMs)
                                  }
                                  title={
                                    dangPhatDung
                                      ? "Dừng nghe"
                                      : `Nghe lại đoạn này (${formatDuration(
                                          (doan.endMs - doan.startMs) / 1000,
                                        )})`
                                  }
                                >
                                  <Icon
                                    name={dangPhatDung ? "stop" : "play"}
                                    size={11}
                                  />
                                  <span>
                                    {dangPhatDung
                                      ? "Dừng"
                                      : formatDuration(
                                          (doan.endMs - doan.startMs) / 1000,
                                        )}
                                  </span>
                                </button>
                              ) : null}
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  ) : null}
                </div>
              </div>
            </div>
          );
        })}

        {isLoading ? (
          <div className="file-chat-message-row assistant">
            <span className="file-chat-message-avatar">
              <Icon name="sparkles" size={15} />
            </span>

            <div className="file-chat-message-content">
              <span className="file-chat-sender">AI</span>

              <div className="file-chat-bubble assistant file-chat-typing-bubble">
                <div className="file-chat-typing">
                  <span />
                  <span />
                  <span />
                </div>
                <small>Đang tìm trong file...</small>
              </div>
            </div>
          </div>
        ) : null}

        <div ref={threadEndRef} className="file-chat-thread-end" />
      </div>

      {loiAudio || error ? (
        <div className="file-chat-errors">
          {loiAudio ? <p>{loiAudio}</p> : null}
          {error ? <p>{error}</p> : null}
        </div>
      ) : null}

      <div className="file-job-chat-composer">
        <div className="file-job-chat-input-wrap">
          <textarea
            rows={1}
            value={question}
            disabled={!ready || isLoading}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void handleSend();
              }
            }}
            placeholder={
              ready
                ? "Hỏi về nội dung file này..."
                : "Cần tóm tắt xong mới hỏi"
            }
          />

          <button
            type="button"
            className="file-job-chat-send"
            disabled={!ready || !question.trim() || isLoading}
            onClick={() => void handleSend()}
            aria-label="Gửi câu hỏi"
            title="Gửi"
          >
            {isLoading ? (
              <span className="voice-ai-spinner" />
            ) : (
              <Icon name="send" size={17} />
            )}
          </button>
        </div>

        <small className="file-job-chat-hint">
          <span>Enter để gửi</span>
          <span>Shift + Enter để xuống dòng</span>
        </small>
      </div>
    </aside>
  );
}
