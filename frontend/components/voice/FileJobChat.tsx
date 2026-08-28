"use client";

import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";

import { Icon } from "@/components/ui/Icon";
import { useAudioSnippet } from "@/hooks/useAudioSnippet";
import { useChat } from "@/hooks/useChat";
import { api } from "@/lib/api";
import { formatDuration } from "@/lib/utils";

import type { ChatMessage, SourceCard } from "@/types/chat";

type Props = {
  jobId?: string;
  meetingId?: string;
  jobTitle: string;
  ready: boolean;
  onClose?: () => void;
};

/**
 * Một fact chỉ có một nút nghe lại ok.
 * Khoảng phát = citation sớm nhất -> citation muộn nhất.
 */
function khoangPhat(nguon: SourceCard): { startMs: number; endMs: number } | null {
  if (!nguon.audio_job_id) return null;
  return { startMs: nguon.start_ms, endMs: nguon.end_ms };
}

/**
 * Danh sách thẻ nguồn để hiển thị.
 *
 * Backend đã gom sẵn theo danh tính bản ghi nguồn (`sources`). Chỗ này chỉ lo đường LÙI cho
 * tin nhắn cũ trong phiên hoặc backend chưa cập nhật: dựng thẻ từ `citations` rồi khử trùng
 * theo `source_id`. Khử ở FE là lớp phòng thủ, KHÔNG phải chỗ sửa lỗi chính — bản ghi thiếu
 * `source_id` được giữ riêng từng cái thay vì gộp bừa vào một thẻ.
 */
function nguonHienThi(message: ChatMessage): SourceCard[] {
  if (message.sources && message.sources.length > 0) return message.sources;
  if (!message.citations) return [];

  const theoNguon = new Map<string, SourceCard>();
  message.citations.forEach((hit, thuTuFact) => {
    (hit.citations ?? []).forEach((citation, viTri) => {
      const khoa = citation.source_id
        ? `${citation.source_type ?? ""}:${citation.source_id}`
        : `__khong_co_nguon__:${thuTuFact}:${viTri}`;
      const daCo = theoNguon.get(khoa);
      if (!daCo) {
        theoNguon.set(khoa, {
          source_type: citation.source_type ?? null,
          source_id: citation.source_id ?? null,
          type: hit.type,
          quote: citation.text_raw || citation.quote,
          text_raw: citation.text_raw ?? null,
          start_ms: citation.start_ms,
          end_ms: citation.end_ms,
          audio_job_id: hit.audio_job_id ?? null,
          fact_ids: [hit.id],
        });
        return;
      }
      daCo.start_ms = Math.min(daCo.start_ms, citation.start_ms);
      daCo.end_ms = Math.max(daCo.end_ms, citation.end_ms);
      if (!daCo.fact_ids?.includes(hit.id)) daCo.fact_ids?.push(hit.id);
    });
  });
  return Array.from(theoNguon.values()).sort((a, b) => a.start_ms - b.start_ms);
}

export function FileJobChat({
  jobId,
  meetingId,
  jobTitle,
  ready,
  onClose,
}: Props) {
  const { messages, isLoading, error, sendMessage } = useChat({ jobId, meetingId });
  const [question, setQuestion] = useState("");
  const [isNearBottom, setIsNearBottom] = useState(true);
  const threadRef = useRef<HTMLDivElement | null>(null);
  const touchYRef = useRef<number | null>(null);
  const messageRowRefs = useRef<Map<string, HTMLDivElement>>(
    new Map(),
  );
  const revealedAssistantIdRef = useRef<string | null>(null);

  // Mở khung chat theo file = sắp có câu hỏi về file đó. Đánh thức container Modal
  // trước để câu hỏi đầu tiên không phải chờ cold start. Server tự chặn gọi dồn.
  useEffect(() => {
    void api.prewarmRewriter();
  }, []);

  /**
   * Xem giải thích đầy đủ ở `components/chat/MessageList.tsx` — cùng một lỗi:
   * `scrollIntoView({behavior:"smooth"})` bị animation khác cắt ngang, dừng hụt một
   * khoảng đúng bằng tin nhắn vừa thêm. Gán thẳng `scrollTop` là đồng bộ, không có gì
   * để cắt ngang. Chỉ tự cuộn khi người dùng đang ở gần cuối, để không kéo họ khỏi
   * đoạn lịch sử đang đọc dở khi có tin nhắn mới.
   */
  const dinhDuoiRef = useRef(true);
  const NGUONG_GAN_DUOI_PX = 64;

  function capNhatTrangThaiDinhDuoi(isAtBottom: boolean): void {
    dinhDuoiRef.current = isAtBottom;
    setIsNearBottom(isAtBottom);
  }

  function xuLyCuon(): void {
    const el = threadRef.current;
    if (!el) return;
    const khoangCachDenDuoi = el.scrollHeight - el.scrollTop - el.clientHeight;
    capNhatTrangThaiDinhDuoi(
      khoangCachDenDuoi <= NGUONG_GAN_DUOI_PX,
    );
  }

  function xuLyWheel(deltaY: number): void {
    if (deltaY < 0) {
      capNhatTrangThaiDinhDuoi(false);
    }
  }

  function xuLyTouchStart(clientY: number): void {
    touchYRef.current = clientY;
  }

  function xuLyTouchMove(clientY: number): void {
    if (
      touchYRef.current !== null &&
      clientY > touchYRef.current
    ) {
      capNhatTrangThaiDinhDuoi(false);
    }
    touchYRef.current = clientY;
  }

  function dinhXuongDuoi(): void {
    const el = threadRef.current;
    if (!el || !dinhDuoiRef.current) return;
    el.scrollTop = el.scrollHeight;
  }

  function cuonXuongDuoiThuCong(): void {
    const el = threadRef.current;
    if (!el) return;
    capNhatTrangThaiDinhDuoi(true);
    el.scrollTop = el.scrollHeight;
  }

  useEffect(dinhXuongDuoi, [messages.length, isLoading]);

  /**
   * Khi câu trả lời AI mới xuất hiện, neo viewport vào ĐẦU câu trả lời thay vì
   * đáy toàn bộ bubble/citations. Đồng thời tắt chế độ bám đáy để các lần reflow
   * tiếp theo không kéo người dùng khỏi vị trí đang đọc.
   */
  useEffect(() => {
    const latestMessage = messages[messages.length - 1];

    if (
      !latestMessage ||
      latestMessage.sender_role === "user" ||
      revealedAssistantIdRef.current === latestMessage.id
    ) {
      return;
    }

    revealedAssistantIdRef.current = latestMessage.id;
    capNhatTrangThaiDinhDuoi(false);

    const frameId = window.requestAnimationFrame(() => {
      const thread = threadRef.current;
      const row = messageRowRefs.current.get(latestMessage.id);
      if (!thread || !row) return;

      const threadRect = thread.getBoundingClientRect();
      const rowRect = row.getBoundingClientRect();
      thread.scrollTop = Math.max(
        0,
        thread.scrollTop + rowRect.top - threadRect.top - 12,
      );
    });

    return () => window.cancelAnimationFrame(frameId);
  }, [messages]);

  useEffect(() => {
    revealedAssistantIdRef.current = null;
    messageRowRefs.current.clear();
    capNhatTrangThaiDinhDuoi(true);
  }, [jobId, meetingId]);

  // ResizeObserver: bắt cả các lần đổi chiều cao muộn (audio nạp metadata...) mà
  // `messages.length` không thấy — xem giải thích đầy đủ ở MessageList.tsx.
  useEffect(() => {
    const el = threadRef.current;
    if (!el) return;
    const observer = new ResizeObserver(dinhXuongDuoi);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const {
    phatDoan,
    doanDangPhat,
    dangTai: dangTaiAudio,
    loi: loiAudio,
  } = useAudioSnippet(jobId ?? "");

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

      <div className="file-job-chat-thread-shell">
        <div
          className="file-job-chat-thread"
          ref={threadRef}
          onScroll={xuLyCuon}
          onWheel={(event) => xuLyWheel(event.deltaY)}
          onTouchStart={(event) =>
            xuLyTouchStart(event.touches[0]?.clientY ?? 0)
          }
          onTouchMove={(event) =>
            xuLyTouchMove(event.touches[0]?.clientY ?? 0)
          }
          onTouchEnd={() => {
            touchYRef.current = null;
          }}
        >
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
              ref={(element) => {
                if (element) {
                  messageRowRefs.current.set(message.id, element);
                } else {
                  messageRowRefs.current.delete(message.id);
                }
              }}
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
                  {isUser ? (
                    <p className="file-chat-message-text">
                      {message.content}
                    </p>
                  ) : (
                    <div className="file-chat-message-text file-chat-markdown">
                      <ReactMarkdown
                        remarkPlugins={[remarkGfm, remarkBreaks]}
                      >
                        {message.content}
                      </ReactMarkdown>
                    </div>
                  )}

                  {!isUser && nguonHienThi(message).length > 0 ? (
                    <div className="file-chat-citations">
                      <div className="file-chat-citations-title">
                        <Icon name="files" size={13} />
                        <span>Nguồn trong file</span>
                      </div>

                      <ul>
                        {/* Đánh số lại theo THẺ NGUỒN. Số cũ là số thứ tự fact, mà nhiều fact
                            dùng chung một nguồn -> đánh số theo fact sẽ nhảy cóc và gợi ý sai
                            rằng đây là những bằng chứng khác nhau. */}
                        {nguonHienThi(message).map((nguon, index) => {
                          const doan = khoangPhat(nguon);
                          const dangPhatDung =
                            doan !== null &&
                            doanDangPhat !== null &&
                            doanDangPhat.startMs === doan.startMs &&
                            doanDangPhat.endMs === doan.endMs;

                          return (
                            <li
                              key={nguon.source_id ?? `${nguon.start_ms}-${nguon.end_ms}-${index}`}
                              className="file-chat-citation"
                            >
                              <div className="file-chat-citation-content">
                                <span className="file-chat-citation-number">
                                  F{index + 1}
                                </span>

                                <div>
                                  <b>{nguon.type}</b>
                                  {(nguon.fact_ids?.length ?? 0) > 1 ? (
                                    <span className="file-chat-citation-facts">
                                      {nguon.fact_ids?.length} dữ kiện
                                    </span>
                                  ) : null}
                                  <p>{nguon.quote}</p>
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

        </div>

        {!isNearBottom ? (
          <button
            type="button"
            className="file-chat-scroll-bottom"
            onClick={cuonXuongDuoiThuCong}
            aria-label="Cuộn xuống tin nhắn mới nhất"
          >
            <span aria-hidden="true">↓</span>
            Tin nhắn mới nhất
          </button>
        ) : null}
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
