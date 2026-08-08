"use client";

import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";

const MAX_RECORDING_SECONDS = 300;

interface Props {
  onSendMessage: (content: string) => Promise<void>;

  /**
   * Hàm này sẽ được truyền từ ChatWorkspace.
   * audio là Blob được tạo bởi MediaRecorder.
   */
  onSendVoice?: (audio: Blob, durationSec: number) => Promise<void>;

  disabled: boolean;
}

function formatDuration(totalSeconds: number): string {
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;

  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(
    2,
    "0",
  )}`;
}

function getSupportedMimeType(): string | undefined {
  if (
    typeof window === "undefined" ||
    typeof MediaRecorder === "undefined"
  ) {
    return undefined;
  }

  const mimeTypes = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
    "audio/ogg",
  ];

  return mimeTypes.find((mimeType) =>
    MediaRecorder.isTypeSupported(mimeType),
  );
}

export function MessageComposer({
  onSendMessage,
  onSendVoice,
  disabled,
}: Props) {
  const [message, setMessage] = useState("");

  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [recordingDuration, setRecordingDuration] = useState(0);

  const [audioBlob, setAudioBlob] = useState<Blob | null>(null);
  const [audioPreviewUrl, setAudioPreviewUrl] = useState<string | null>(
    null,
  );

  const [voiceError, setVoiceError] = useState<string | null>(null);

  const submittingRef = useRef(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const recordingStartedAtRef = useRef<number | null>(null);
  const recordingTimerRef = useRef<ReturnType<
    typeof setInterval
  > | null>(null);

  /**
   * Khi người dùng bấm Hủy trong lúc ghi,
   * MediaRecorder vẫn phát sự kiện onstop.
   * Ref này giúp không tạo bản nghe thử khi đang hủy.
   */
  const discardRecordingRef = useRef(false);

  function clearRecordingTimer() {
    if (recordingTimerRef.current) {
      clearInterval(recordingTimerRef.current);
      recordingTimerRef.current = null;
    }
  }

  function stopMediaTracks() {
    mediaStreamRef.current?.getTracks().forEach((track) => {
      track.stop();
    });

    mediaStreamRef.current = null;
  }

  function clearPreview() {
    if (audioPreviewUrl) {
      URL.revokeObjectURL(audioPreviewUrl);
    }

    setAudioPreviewUrl(null);
    setAudioBlob(null);
    setRecordingDuration(0);
  }

  async function submitTextMessage() {
    const trimmed = message.trim();

    if (
      !trimmed ||
      submittingRef.current ||
      disabled ||
      isRecording ||
      audioBlob
    ) {
      return;
    }

    submittingRef.current = true;
    setIsSubmitting(true);

    try {
      await onSendMessage(trimmed);
      setMessage("");
    } finally {
      submittingRef.current = false;
      setIsSubmitting(false);
    }
  }

  async function startRecording() {
    if (
      disabled ||
      isSubmitting ||
      isRecording ||
      submittingRef.current
    ) {
      return;
    }

    setVoiceError(null);
    clearPreview();

    if (!navigator.mediaDevices?.getUserMedia) {
      setVoiceError(
        "Trình duyệt của bạn không hỗ trợ chức năng ghi âm.",
      );
      return;
    }

    if (typeof MediaRecorder === "undefined") {
      setVoiceError(
        "Trình duyệt của bạn không hỗ trợ MediaRecorder.",
      );
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      mediaStreamRef.current = stream;
      audioChunksRef.current = [];
      discardRecordingRef.current = false;

      const supportedMimeType = getSupportedMimeType();

      const recorder = supportedMimeType
        ? new MediaRecorder(stream, {
            mimeType: supportedMimeType,
          })
        : new MediaRecorder(stream);

      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data.size > 0) {
          audioChunksRef.current.push(event.data);
        }
      };

      recorder.onerror = () => {
        setVoiceError("Có lỗi xảy ra trong quá trình ghi âm.");
        clearRecordingTimer();
        stopMediaTracks();
        setIsRecording(false);
      };

      recorder.onstop = () => {
        clearRecordingTimer();
        stopMediaTracks();
        setIsRecording(false);

        if (discardRecordingRef.current) {
          audioChunksRef.current = [];
          discardRecordingRef.current = false;
          setRecordingDuration(0);
          return;
        }

        const chunks = audioChunksRef.current;
        audioChunksRef.current = [];

        if (chunks.length === 0) {
          setVoiceError(
            "Không ghi nhận được âm thanh. Vui lòng thử lại.",
          );
          setRecordingDuration(0);
          return;
        }

        const mimeType =
          recorder.mimeType ||
          supportedMimeType ||
          chunks[0]?.type ||
          "audio/webm";

        const blob = new Blob(chunks, {
          type: mimeType,
        });

        if (blob.size === 0) {
          setVoiceError(
            "File ghi âm không hợp lệ. Vui lòng thử lại.",
          );
          setRecordingDuration(0);
          return;
        }

        const elapsedSeconds = recordingStartedAtRef.current
          ? Math.max(
              1,
              Math.round(
                (Date.now() - recordingStartedAtRef.current) / 1000,
              ),
            )
          : Math.max(1, recordingDuration);

        setRecordingDuration(
          Math.min(elapsedSeconds, MAX_RECORDING_SECONDS),
        );
        setAudioBlob(blob);
        setAudioPreviewUrl(URL.createObjectURL(blob));

        recordingStartedAtRef.current = null;
      };

      recorder.start(250);

      recordingStartedAtRef.current = Date.now();
      setRecordingDuration(0);
      setIsRecording(true);

      recordingTimerRef.current = setInterval(() => {
        if (!recordingStartedAtRef.current) {
          return;
        }

        const elapsedSeconds = Math.floor(
          (Date.now() - recordingStartedAtRef.current) / 1000,
        );

        setRecordingDuration(elapsedSeconds);

        if (elapsedSeconds >= MAX_RECORDING_SECONDS) {
          const currentRecorder = mediaRecorderRef.current;

          if (currentRecorder?.state === "recording") {
            currentRecorder.stop();
          }
        }
      }, 500);
    } catch (error) {
      stopMediaTracks();
      clearRecordingTimer();
      setIsRecording(false);

      if (
        error instanceof DOMException &&
        (error.name === "NotAllowedError" ||
          error.name === "PermissionDeniedError")
      ) {
        setVoiceError(
          "Bạn chưa cấp quyền sử dụng microphone cho trình duyệt.",
        );
        return;
      }

      if (
        error instanceof DOMException &&
        error.name === "NotFoundError"
      ) {
        setVoiceError(
          "Không tìm thấy microphone trên thiết bị của bạn.",
        );
        return;
      }

      setVoiceError(
        error instanceof Error
          ? error.message
          : "Không thể bắt đầu ghi âm.",
      );
    }
  }

  function stopRecording() {
    const recorder = mediaRecorderRef.current;

    if (!recorder || recorder.state !== "recording") {
      return;
    }

    discardRecordingRef.current = false;
    recorder.stop();
  }

  function cancelRecording() {
    discardRecordingRef.current = true;
    clearRecordingTimer();

    const recorder = mediaRecorderRef.current;

    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    } else {
      stopMediaTracks();
      setIsRecording(false);
      setRecordingDuration(0);
      audioChunksRef.current = [];
    }
  }

  async function submitVoiceMessage() {
    if (
      !audioBlob ||
      !onSendVoice ||
      submittingRef.current ||
      disabled
    ) {
      return;
    }

    submittingRef.current = true;
    setIsSubmitting(true);
    setVoiceError(null);

    try {
      await onSendVoice(
        audioBlob,
        Math.max(1, recordingDuration),
      );

      clearPreview();
    } catch (error) {
      setVoiceError(
        error instanceof Error
          ? error.message
          : "Không thể gửi tin nhắn thoại.",
      );
    } finally {
      submittingRef.current = false;
      setIsSubmitting(false);
    }
  }

  useEffect(() => {
    return () => {
      clearRecordingTimer();

      const recorder = mediaRecorderRef.current;

      if (recorder && recorder.state !== "inactive") {
        discardRecordingRef.current = true;
        recorder.stop();
      }

      stopMediaTracks();
    };
  }, []);

  useEffect(() => {
    return () => {
      if (audioPreviewUrl) {
        URL.revokeObjectURL(audioPreviewUrl);
      }
    };
  }, [audioPreviewUrl]);

  const composerDisabled = disabled || isSubmitting;
  const hasVoicePreview = Boolean(audioBlob && audioPreviewUrl);

  return (
    <div
      className="message-composer"
      style={{
        flexWrap: "wrap",
      }}
    >
      {voiceError ? (
        <div
          role="alert"
          style={{
            width: "100%",
            padding: "8px 12px",
            borderRadius: 10,
            background: "#fff1f3",
            color: "#b4233c",
            fontSize: 13,
          }}
        >
          {voiceError}
        </div>
      ) : null}

      {isRecording ? (
        <div
          style={{
            width: "100%",
            display: "flex",
            alignItems: "center",
            gap: 12,
            padding: "8px 4px",
          }}
        >
          <span
            aria-hidden="true"
            style={{
              width: 10,
              height: 10,
              flex: "0 0 auto",
              borderRadius: "50%",
              background: "#d84d64",
              boxShadow: "0 0 0 5px rgba(216,77,100,.12)",
            }}
          />

          <strong
            style={{
              minWidth: 54,
              fontVariantNumeric: "tabular-nums",
            }}
          >
            {formatDuration(recordingDuration)}
          </strong>

          <span
            style={{
              flex: 1,
              color: "#747482",
              fontSize: 13,
            }}
          >
            Đang ghi âm...
          </span>

          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={cancelRecording}
          >
            <Icon name="trash" size={16} />
            Hủy
          </Button>

          <Button
            type="button"
            size="sm"
            onClick={stopRecording}
          >
            <Icon name="stop" size={16} />
            Dừng
          </Button>
        </div>
      ) : hasVoicePreview ? (
        <div
          style={{
            width: "100%",
            display: "flex",
            alignItems: "center",
            gap: 12,
            padding: "8px 4px",
          }}
        >
          <audio
            controls
            preload="metadata"
            src={audioPreviewUrl ?? undefined}
            style={{
              minWidth: 0,
              flex: 1,
              height: 40,
            }}
          >
            Trình duyệt của bạn không hỗ trợ phát âm thanh.
          </audio>

          <span
            style={{
              color: "#747482",
              fontSize: 12,
              fontVariantNumeric: "tabular-nums",
            }}
          >
            {formatDuration(recordingDuration)}
          </span>

          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={isSubmitting}
            onClick={clearPreview}
          >
            <Icon name="trash" size={16} />
            Xóa
          </Button>

          <Button
            type="button"
            size="sm"
            disabled={
              composerDisabled ||
              !onSendVoice ||
              !audioBlob
            }
            onClick={() => void submitVoiceMessage()}
          >
            <Icon name="send" size={16} />
            {isSubmitting ? "Đang gửi..." : "Gửi"}
          </Button>
        </div>
      ) : (
        <>
          <div className="composer-actions">
            <button
              type="button"
              className="icon-button"
              title="Emoji"
              disabled={composerDisabled}
            >
              😊
            </button>

            <button
              type="button"
              className="icon-button"
              title="Đính kèm"
              disabled={composerDisabled}
            >
              <Icon name="plus" size={18} />
            </button>

            <button
              type="button"
              className="icon-button"
              title="Ghi âm"
              aria-label="Bắt đầu ghi âm"
              disabled={composerDisabled}
              onClick={() => void startRecording()}
            >
              <Icon name="mic" size={18} />
            </button>
          </div>

          <div className="composer-input">
            <input
              value={message}
              disabled={composerDisabled}
              onChange={(event) => {
                setMessage(event.target.value);
              }}
              onKeyDown={(event) => {
                if (
                  event.key === "Enter" &&
                  !event.shiftKey
                ) {
                  event.preventDefault();
                  void submitTextMessage();
                }
              }}
              placeholder="Nhập tin nhắn..."
            />
          </div>

          <div className="composer-right">
            <button
              type="button"
              className="icon-button"
              title="AI Assistant"
              disabled={composerDisabled}
            >
              <Icon name="sparkles" size={18} />
            </button>

            <Button
              type="button"
              disabled={
                composerDisabled || !message.trim()
              }
              onClick={() => void submitTextMessage()}
            >
              <Icon name="send" size={18} />
            </Button>
          </div>
        </>
      )}
    </div>
  );
}