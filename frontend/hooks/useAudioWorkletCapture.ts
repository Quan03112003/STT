"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { API_BASE_URL } from "@/lib/api";
import { resolveMeetingClockAnchor, type MeetingClockAnchor } from "@/lib/liveTranscript";

interface UseAudioWorkletCaptureProps {
  meetingId: string | null;
  meetingStartedAt: string | null;
  audioTrack: MediaStreamTrack | null;
  isEnabled: boolean;
  token: string | null;
}

interface ChunkTiming {
  captureStartedAtMs: number;
  chunkReadyAtMs: number;
}

const LIVE_AUDIO_TRANSPORT_MS = Number(
  process.env.NEXT_PUBLIC_LIVE_AUDIO_TRANSPORT_MS || "500",
);

export function useAudioWorkletCapture({
  meetingId,
  meetingStartedAt,
  audioTrack,
  isEnabled,
  token,
}: UseAudioWorkletCaptureProps) {
  const [isStreaming, setIsStreaming] = useState(false);
  const [sequence, setSequence] = useState(0);

  const audioContextRef = useRef<AudioContext | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);
  const mediaStreamSourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  
  const streamSessionIdRef = useRef<string>(`session-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`);
  const sequenceRef = useRef<number>(0);
  const meetingStartTimeRef = useRef<number>(Date.now());
  const meetingClockIdRef = useRef<string | null>(null);
  const meetingClockRef = useRef<MeetingClockAnchor | null>(null);
  const pendingBufferRef = useRef<Int16Array[]>([]);
  const pendingCaptureStartedAtRef = useRef<number | null>(null);
  const lastSendTimeRef = useRef<number>(Date.now());
  const sendQueueRef = useRef<Promise<void>>(Promise.resolve());
  const flushResolverRef = useRef<(() => void) | null>(null);
  const stoppedRef = useRef(false);

  // Hàm mã hoá ArrayBuffer / Int16Array sang Base64
  const arrayBufferToBase64 = (buffer: ArrayBufferLike): string => {
    let binary = "";
    const bytes = new Uint8Array(buffer);
    const len = bytes.byteLength;
    for (let i = 0; i < len; i++) {
      binary += String.fromCharCode(bytes[i]);
    }
    return btoa(binary);
  };

  // Hàm gửi PCM chunk về Backend API REST Ingestion
  const sendChunk = useCallback(async (
    int16Samples: Int16Array,
    startMs: number,
    endMs: number,
    chunkTiming: ChunkTiming,
  ) => {
    if (!meetingId || !token) return;

    const base64Pcm = arrayBufferToBase64(int16Samples.buffer);
    const seq = sequenceRef.current++;
    setSequence(seq);
    const clientSentAtMs = Date.now();

    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/meetings/${meetingId}/stream/chunk`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          stream_session_id: streamSessionIdRef.current,
          participant_id: "00000000-0000-0000-0000-000000000000", // Gán động theo Token trên Backend
          sequence: seq,
          start_ms: startMs,
          end_ms: endMs,
          pcm_base64: base64Pcm,
          // Required for speech-order reconciliation; these are timestamps only,
          // never audio/transcript diagnostics.
          capture_started_at_ms: chunkTiming.captureStartedAtMs,
          chunk_ready_at_ms: chunkTiming.chunkReadyAtMs,
          client_sent_at_ms: clientSentAtMs,
        }),
      });

      if (!response.ok) throw new Error(`PCM ingest failed: ${response.status}`);
    } catch (err) {
      console.error("[Streaming STT] Error sending audio chunk:", err);
      throw err;
    }
  }, [meetingId, token]);

  const enqueueChunk = useCallback((samples: Int16Array, startMs: number, endMs: number, timing: ChunkTiming) => {
    const task = sendQueueRef.current
      .catch(() => undefined)
      .then(() => sendChunk(samples, startMs, endMs, timing));
    sendQueueRef.current = task;
    return task;
  }, [sendChunk]);

  // Hàm báo kết thúc stream khi rời phòng
  const endStream = useCallback(async (streamSessionId: string) => {
    if (!meetingId || !token) return;

    try {
      await fetch(`${API_BASE_URL}/api/v1/meetings/${meetingId}/stream/end`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          participant_id: "00000000-0000-0000-0000-000000000000",
          final_sequence: Math.max(0, sequenceRef.current - 1),
          stream_session_id: streamSessionId,
        }),
      });
      console.log("[Streaming STT] End stream marker sent successfully.");
    } catch (err) {
      console.error("[Streaming STT] Error sending end stream:", err);
    }
  }, [meetingId, token]);

  const flushPending = useCallback(() => {
    const buffers = pendingBufferRef.current;
    pendingBufferRef.current = [];
    const captureStartedAtMs = pendingCaptureStartedAtRef.current ?? Date.now();
    pendingCaptureStartedAtRef.current = null;
    if (!buffers.length) return Promise.resolve();
    const totalLen = buffers.reduce((total, buffer) => total + buffer.length, 0);
    const combined = new Int16Array(totalLen);
    let offset = 0;
    for (const buffer of buffers) {
      combined.set(buffer, offset);
      offset += buffer.length;
    }
    const now = Date.now();
    const startMs = Math.max(0, lastSendTimeRef.current - meetingStartTimeRef.current);
    const endMs = Math.max(startMs, now - meetingStartTimeRef.current);
    lastSendTimeRef.current = now;
    return enqueueChunk(combined, startMs, endMs, {
      captureStartedAtMs,
      chunkReadyAtMs: now,
    });
  }, [enqueueChunk]);

  const flushAndStop = useCallback(async () => {
    if (stoppedRef.current) {
      await sendQueueRef.current.catch(() => undefined);
      return;
    }
    stoppedRef.current = true;
    const endingSessionId = streamSessionIdRef.current;

    const node = workletNodeRef.current;
    if (node) {
      await new Promise<void>((resolve) => {
        const timeout = window.setTimeout(resolve, 250);
        flushResolverRef.current = () => {
          window.clearTimeout(timeout);
          resolve();
        };
        node.port.postMessage({ type: "flush" });
      });
    }
    try { node?.disconnect(); } catch { /* ignore */ }
    try { mediaStreamSourceRef.current?.disconnect(); } catch { /* ignore */ }
    await flushPending();
    await sendQueueRef.current;
    await endStream(endingSessionId);
    if (audioContextRef.current && audioContextRef.current.state !== "closed") {
      await audioContextRef.current.close();
    }
    workletNodeRef.current = null;
    mediaStreamSourceRef.current = null;
    audioContextRef.current = null;
    setIsStreaming(false);
  }, [endStream, flushPending]);

  useEffect(() => {
    if (!isEnabled || !audioTrack || !meetingId || !token) {
      return;
    }

    let isCancelled = false;

    const startCapture = async () => {
      try {
        stoppedRef.current = false;
        sendQueueRef.current = Promise.resolve();
        pendingBufferRef.current = [];
        pendingCaptureStartedAtRef.current = null;
        sequenceRef.current = 0;
        streamSessionIdRef.current = `session-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;
        // Đồng hồ cuộc họp: xem `resolveMeetingClockAnchor` để biết vì sao KHÔNG neo lại
        // theo mỗi lần capture khởi động lại (mute/unmute không được kéo transcript về 00:00).
        if (meetingClockIdRef.current !== meetingId) {
          meetingClockRef.current = null;
          meetingClockIdRef.current = meetingId;
        }
        meetingClockRef.current = resolveMeetingClockAnchor(
          meetingClockRef.current,
          meetingStartedAt,
          Date.now(),
        );
        meetingStartTimeRef.current = meetingClockRef.current.startedAtMs;
        // Khởi tạo AudioContext 16kHz
        const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        const ctx = new AudioCtx({ sampleRate: 16000 });
        audioContextRef.current = ctx;

        // Tải worklet processor
        await ctx.audioWorklet.addModule("/worklets/pcm-processor.js");
        if (isCancelled) return;

        // Tạo MediaStream từ microphone track hiện tại
        const mediaStream = new MediaStream([audioTrack]);
        const source = ctx.createMediaStreamSource(mediaStream);
        mediaStreamSourceRef.current = source;

        const workletNode = new AudioWorkletNode(ctx, "pcm-processor");
        workletNodeRef.current = workletNode;

        lastSendTimeRef.current = Date.now();

        workletNode.port.onmessage = (event: MessageEvent<ArrayBuffer | { type: string; buffer: ArrayBuffer }>) => {
          const message = event.data;
          const raw = message instanceof ArrayBuffer ? message : message.buffer;
          const int16Buffer = new Int16Array(raw);
          if (!(message instanceof ArrayBuffer) && message.type === "flushed") {
            if (int16Buffer.length && pendingCaptureStartedAtRef.current === null) {
              pendingCaptureStartedAtRef.current = Date.now();
            }
            if (int16Buffer.length) pendingBufferRef.current.push(int16Buffer);
            flushResolverRef.current?.();
            flushResolverRef.current = null;
            return;
          }
          // Track disabled = mute thật. Không buffer và không truyền PCM câm.
          if (!audioTrack.enabled) {
            pendingBufferRef.current = [];
            pendingCaptureStartedAtRef.current = null;
            lastSendTimeRef.current = Date.now();
            return;
          }
          if (pendingBufferRef.current.length === 0) {
            pendingCaptureStartedAtRef.current = Date.now();
          }
          pendingBufferRef.current.push(int16Buffer);

          // Stage 7: Bounded RAM buffer - nếu buffer quá 20 đoạn (~20 giây) do lag mạng thì giữ lại các frame mới nhất
          if (pendingBufferRef.current.length > 25) {
            pendingBufferRef.current = pendingBufferRef.current.slice(-20);
          }

          const now = Date.now();
          // Network cadence is independent from ZipFormer's internal chunk size.
          if (now - lastSendTimeRef.current >= LIVE_AUDIO_TRANSPORT_MS) {
            const totalLen = pendingBufferRef.current.reduce((acc, curr) => acc + curr.length, 0);
            if (totalLen > 0) {
              const combined = new Int16Array(totalLen);
              let offset = 0;
              for (const buf of pendingBufferRef.current) {
                combined.set(buf, offset);
                offset += buf.length;
              }

              const startMs = lastSendTimeRef.current - meetingStartTimeRef.current;
              const endMs = now - meetingStartTimeRef.current;
              void enqueueChunk(combined, Math.max(0, startMs), Math.max(0, endMs), {
                captureStartedAtMs: pendingCaptureStartedAtRef.current ?? now,
                chunkReadyAtMs: now,
              }).catch(() => undefined);
            }

            pendingBufferRef.current = [];
            pendingCaptureStartedAtRef.current = null;
            lastSendTimeRef.current = now;
          }
        };

        source.connect(workletNode);
        // Không connect workletNode tới ctx.destination để tránh echo tiếng micro ra loa
        setIsStreaming(true);
        console.log("[Streaming STT] WebAudio capture initialized successfully.");
      } catch (err) {
        console.error("[Streaming STT] Failed to initialize AudioWorklet:", err);
      }
    };

    startCapture();

    return () => {
      isCancelled = true;
      void flushAndStop().catch((error) => {
        console.error("[Streaming STT] Failed to flush stream:", error);
      });
    };
  }, [audioTrack, isEnabled, meetingId, meetingStartedAt, token, enqueueChunk, flushAndStop]);

  return {
    isStreaming,
    sequence,
    flushAndStop,
  };
}
