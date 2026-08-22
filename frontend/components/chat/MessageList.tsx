"use client";

import {
  useEffect,
  useRef,
  useState,
  type MouseEvent,
} from "react";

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

  const streamEndRef = useRef<HTMLDivElement | null>(
    null,
  );

  useEffect(() => {
    streamEndRef.current?.scrollIntoView({
      behavior: "smooth",
      block: "end",
    });
  }, [messages.length]);

  useEffect(() => {
    setActiveVoiceId(null);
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
    <div className="message-stream">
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
                </>
              ) : (
                <>
                  <p className="message-text">
                    {message.content}
                  </p>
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

      <div ref={streamEndRef} />
    </div>
  );
}
