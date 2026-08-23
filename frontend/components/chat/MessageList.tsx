"use client";

import {
  useEffect,
  useRef,
  useState,
  type MouseEvent,
} from "react";
import ReactMarkdown from "react-markdown";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";

import { authStore } from "@/lib/authStore";
import { formatMs } from "@/lib/utils";
import type {
  ChatMessage,
  ConversationSummary,
} from "@/types/chat";

interface Props {
  messages: ChatMessage[];
  conversation: ConversationSummary | null;
  onOpenInsight: (messageId: string) => void;
  focusedMessageId: string | null;
}

interface VoiceMessageProps {
  message: ChatMessage;
  isMine: boolean;
  isActive: boolean;
  onActivate: (messageId: string) => void;
  onDeactivate: (messageId: string) => void;
}

function formatAudioTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) {
    return "0:00";
  }

  const roundedSeconds = Math.floor(seconds);
  const minutes = Math.floor(roundedSeconds / 60);
  const remainingSeconds = roundedSeconds % 60;

  return `${minutes}:${String(remainingSeconds).padStart(
    2,
    "0",
  )}`;
}

function formatMessageTime(value: string): string {
  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return "";
  }

  return date.toLocaleTimeString("vi-VN", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function VoiceMessage({
  message,
  isMine,
  isActive,
  onActivate,
  onDeactivate,
}: VoiceMessageProps) {
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);

  const [duration, setDuration] = useState(
    message.audio_duration_sec ?? 0,
  );

  const [audioError, setAudioError] = useState<
    string | null
  >(null);

  const progress =
    duration > 0
      ? Math.min(
          100,
          Math.max(0, (currentTime / duration) * 100),
        )
      : 0;

  useEffect(() => {
    const audio = audioRef.current;

    if (!audio) {
      return;
    }

    if (!isActive && !audio.paused) {
      audio.pause();
      setIsPlaying(false);
    }
  }, [isActive]);

  useEffect(() => {
    return () => {
      const audio = audioRef.current;

      if (audio) {
        audio.pause();
      }
    };
  }, []);

  async function togglePlayback(): Promise<void> {
    const audio = audioRef.current;

    if (!audio || !message.audio_url) {
      setAudioError(
        "Không tìm thấy đường dẫn file ghi âm.",
      );
      return;
    }

    setAudioError(null);

    if (!audio.paused) {
      audio.pause();
      setIsPlaying(false);
      onDeactivate(message.id);
      return;
    }

    try {
      onActivate(message.id);
      await audio.play();
      setIsPlaying(true);
    } catch (error) {
      console.error(
        "Không thể phát tin nhắn thoại:",
        error,
      );

      setIsPlaying(false);
      onDeactivate(message.id);

      setAudioError(
        "Không thể phát file ghi âm. Đường dẫn có thể đã hết hạn.",
      );
    }
  }

  function handleProgressClick(
    event: MouseEvent<HTMLButtonElement>,
  ): void {
    const audio = audioRef.current;

    if (!audio || duration <= 0) {
      return;
    }

    const bounds =
      event.currentTarget.getBoundingClientRect();

    const clickPosition =
      (event.clientX - bounds.left) / bounds.width;

    const nextTime =
      Math.min(1, Math.max(0, clickPosition)) *
      duration;

    audio.currentTime = nextTime;
    setCurrentTime(nextTime);
  }

  return (
    <div
      className={`voice-message ${
        isMine ? "voice-message-mine" : ""
      } ${isPlaying ? "voice-message-playing" : ""}`}
    >
      <audio
        ref={audioRef}
        src={message.audio_url ?? undefined}
        preload="metadata"
        onLoadedMetadata={(event) => {
          const audioDuration =
            event.currentTarget.duration;

          if (
            Number.isFinite(audioDuration) &&
            audioDuration > 0
          ) {
            setDuration(audioDuration);
          }
        }}
        onTimeUpdate={(event) => {
          setCurrentTime(
            event.currentTarget.currentTime,
          );
        }}
        onPlay={() => {
          setIsPlaying(true);
          onActivate(message.id);
        }}
        onPause={() => {
          setIsPlaying(false);
        }}
        onEnded={() => {
          setIsPlaying(false);
          setCurrentTime(0);
          onDeactivate(message.id);

          if (audioRef.current) {
            audioRef.current.currentTime = 0;
          }
        }}
        onError={() => {
          setIsPlaying(false);
          onDeactivate(message.id);

          setAudioError(
            "Không tải được file ghi âm.",
          );
        }}
      />

      <button
        type="button"
        className="voice-play-button"
        aria-label={
          isPlaying
            ? "Tạm dừng tin nhắn thoại"
            : "Phát tin nhắn thoại"
        }
        onClick={() => {
          void togglePlayback();
        }}
        disabled={!message.audio_url}
      >
        <span aria-hidden="true">
          {isPlaying ? "Ⅱ" : "▶"}
        </span>
      </button>

      <div className="voice-message-body">
        <button
          type="button"
          className="voice-progress-button"
          aria-label="Chọn vị trí phát âm thanh"
          onClick={handleProgressClick}
          disabled={!message.audio_url}
        >
          <span className="voice-progress-track">
            <span
              className="voice-progress-fill"
              style={{
                width: `${progress}%`,
              }}
            />

            <span
              className="voice-progress-thumb"
              style={{
                left: `${progress}%`,
              }}
            />
          </span>
        </button>

        <div className="voice-message-meta">
          <span>
            {formatAudioTime(currentTime)}
          </span>

          <span>
            {formatAudioTime(duration)}
          </span>
        </div>

        {audioError ? (
          <span className="voice-message-error">
            {audioError}
          </span>
        ) : null}
      </div>
    </div>
  );
}
export function MessageList({
  messages,
  conversation,
  onOpenInsight,
  focusedMessageId,
}: Props) {
  const currentUser = authStore.getUser();

  const [activeVoiceId, setActiveVoiceId] =
    useState<string | null>(null);

  const [isNearBottom, setIsNearBottom] =
    useState(true);

  const streamRef = useRef<HTMLDivElement | null>(
    null,
  );

  /**
   * Chỉ tự cuộn xuống cuối khi người dùng ĐANG ở gần cuối — nếu họ đã cuộn lên đọc
   * lịch sử cũ, tin nhắn mới tới không được kéo họ xuống giữa chừng.
   *
   * Mặc định `true`: lần đầu mở hội thoại phải rơi thẳng xuống cuối, không phải giữ
   * nguyên vị trí cuộn trang (đầu danh sách) như hành vi cũ.
   */
  const dinhDuoiRef = useRef(true);
  const touchYRef = useRef<number | null>(null);

  const NGUONG_GAN_DUOI_PX = 64;

  function capNhatTrangThaiDinhDuoi(
    isAtBottom: boolean,
  ): void {
    dinhDuoiRef.current = isAtBottom;
    setIsNearBottom(isAtBottom);
  }

  function xuLyCuon(): void {
    const el = streamRef.current;
    if (!el) return;
    const khoangCachDenDuoi =
      el.scrollHeight - el.scrollTop - el.clientHeight;
    capNhatTrangThaiDinhDuoi(
      khoangCachDenDuoi <= NGUONG_GAN_DUOI_PX,
    );
  }

  function xuLyWheel(deltaY: number): void {
    // Wheel hướng lên phải tắt auto-scroll ngay, trước khi ResizeObserver của
    // token streaming tiếp theo có cơ hội kéo người dùng trở lại đáy.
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

  /**
   * `scrollTop = scrollHeight` thay vì `scrollIntoView({behavior:"smooth"})`: bản smooth
   * chạy bằng animation của trình duyệt, và animation đó bị CẮT NGANG bất cứ khi nào có
   * thêm một lần reflow xảy ra giữa lúc đang chạy (rất hay gặp — tin nhắn optimistic rồi
   * echo qua WebSocket, ảnh/audio tải xong đổi chiều cao...). Kết quả đo được: cuộn dừng
   * hụt một khoảng đúng bằng chiều cao tin nhắn mới, làm tin nhắn vừa gửi bị khuất dưới
   * mép khung — chính là lỗi "gửi tin xong màn hình không xuống tới nơi". Gán thẳng
   * `scrollTop` là phép đồng bộ, không có animation nên không có gì để ngắt giữa chừng.
   */
  function dinhXuongDuoi(): void {
    const el = streamRef.current;
    if (!el || !dinhDuoiRef.current) return;
    el.scrollTop = el.scrollHeight;
  }

  function cuonXuongDuoiThuCong(): void {
    const el = streamRef.current;
    if (!el) return;
    capNhatTrangThaiDinhDuoi(true);
    el.scrollTop = el.scrollHeight;
  }

  useEffect(dinhXuongDuoi, [messages.length]);

  /**
   * `messages.length` không bắt được các lần đổi CHIỀU CAO không đổi SỐ LƯỢNG — thẻ
   * `<audio preload="metadata">` của tin nhắn thoại nạp xong metadata và tự giãn ra
   * ngay sau khi mount, muộn hơn effect phía trên một nhịp. ResizeObserver bắt đúng
   * mọi lần đổi chiều cao nội dung, không chỉ lúc thêm bớt tin nhắn, nên vẫn dính
   * đúng đáy kể cả với các lần giãn muộn này.
   */
  useEffect(() => {
    const el = streamRef.current;
    if (!el) return;
    const observer = new ResizeObserver(dinhXuongDuoi);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    setActiveVoiceId(null);
    capNhatTrangThaiDinhDuoi(true);

    const frameId = window.requestAnimationFrame(
      dinhXuongDuoi,
    );
    return () => window.cancelAnimationFrame(frameId);
  }, [conversation?.id]);

  if (!conversation) {
    return (
      <div className="message-stream">
        <div className="message-empty-state">
          <div className="message-empty-icon">
            💬
          </div>

          <p className="conversation-title">
            Chọn một cuộc trò chuyện để xem lịch sử.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="message-stream-shell">
      <div
        className="message-stream"
        ref={streamRef}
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
      <div className="date-divider">
        <span>Hôm nay</span>
      </div>

      {messages.length === 0 ? (
        <div className="message-empty-state">
          <div className="message-empty-icon">
            👋
          </div>

          <p className="conversation-title">
            Chưa có tin nhắn nào.
          </p>

          <span>
            Hãy gửi lời chào đầu tiên.
          </span>
        </div>
      ) : null}

        {messages.map((message) => {
        const isMine =
          message.sender_id === currentUser?.id;

        const senderName = isMine
          ? "Bạn"
          : message.sender_name ?? "Người dùng";

        const isVoice =
          message.type === "voice";

        return (
          <div
            key={message.id}
            className={`message ${
              isMine ? "user" : "member"
            } ${isVoice ? "message-has-voice" : ""} ${
              focusedMessageId === message.id
                ? "message-focused-voice"
                : ""
            }`}
          >
            <div className="message-content">
              <div className="message-top">
                <strong>{senderName}</strong>

                <span>
                  {formatMessageTime(
                    message.created_at,
                  )}
                </span>
              </div>

              {isVoice ? (
                <>
                  <VoiceMessage
                    message={message}
                    isMine={isMine}
                    isActive={
                      activeVoiceId === message.id
                    }
                    onActivate={(messageId) => {
                      setActiveVoiceId(messageId);
                    }}
                    onDeactivate={(messageId) => {
                      setActiveVoiceId(
                        (currentId) =>
                          currentId === messageId
                            ? null
                            : currentId,
                      );
                    }}
                  />
                  {message.voice_processing_status === "pending" ||
                  message.voice_processing_status === "processing" ? (
                    <p className="message-text">PhoWhisper đang xử lý voice…</p>
                  ) : null}
                  {message.voice_processing_status === "error" ? (
                    <p className="form-error">
                      {message.voice_error ?? "Không xử lý được voice."}
                    </p>
                  ) : null}
                  {message.voice_summary ? (
                    <p className="message-text">
                      <strong>Tóm tắt:</strong> {message.voice_summary}
                    </p>
                  ) : null}
                  {message.content ? (
                    <details>
                      <summary>Bản ghi PhoWhisper</summary>
                      <p className="message-text">{message.content}</p>
                    </details>
                  ) : null}
                  {message.audio_job_id ? (
                    <button
                      type="button"
                      className="summary-action"
                      disabled={
                        message.voice_processing_status === "pending" ||
                        message.voice_processing_status === "processing"
                      }
                      onClick={() => onOpenInsight(message.id)}
                    >
                      Tóm tắt voice
                    </button>
                  ) : (
                    // Tin nhắn thoại gửi trước khi có audio_job_id (trước
                    // 2026-08-15) không có gì để backend xử lý — ẩn nút thay vì
                    // để người dùng bấm rồi ăn lỗi "không phải voice đã xử lý".
                    <small className="voice-legacy-note">
                      Tin nhắn thoại này được gửi trước khi có tính năng tóm tắt,
                      không thể xử lý.
                    </small>
                  )}
                </>
              ) : (
                <>
                  <div className="message-text message-markdown">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm, remarkBreaks]}
                    >
                      {message.content}
                    </ReactMarkdown>
                  </div>
                  {message.citations && message.citations.length > 0 ? (
                    <ul className="message-citations">
                      {message.citations.map((c, i) => {
                        const startMs = c.citations?.[0]?.start_ms ?? null;
                        return (
                          <li key={c.id}>
                            [F{i + 1}]
                            {startMs != null ? ` ${formatMs(startMs)}` : ""}
                            {" "}
                            {c.type}: {c.content}
                          </li>
                        );
                      })}
                    </ul>
                  ) : null}
                </>
              )}
            </div>
          </div>
        );
        })}
      </div>

      {!isNearBottom ? (
        <button
          type="button"
          className="message-scroll-bottom"
          onClick={cuonXuongDuoiThuCong}
          aria-label="Cuộn xuống tin nhắn mới nhất"
        >
          <span aria-hidden="true">↓</span>
          Tin nhắn mới nhất
        </button>
      ) : null}
    </div>
  );
}
