"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { API_BASE_URL } from "@/lib/api";

interface UseAudioWorkletCaptureProps {
  meetingId: string | null;
  audioTrack: MediaStreamTrack | null;
  isEnabled: boolean;
  token: string | null;
}

export function useAudioWorkletCapture({
  meetingId,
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
  const pendingBufferRef = useRef<Int16Array[]>([]);
  const lastSendTimeRef = useRef<number>(Date.now());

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
  const sendChunk = useCallback(async (int16Samples: Int16Array, startMs: number, endMs: number) => {
    if (!meetingId || !token) return;

    const base64Pcm = arrayBufferToBase64(int16Samples.buffer);
    const seq = sequenceRef.current++;
    setSequence(seq);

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
        }),
      });

      if (!response.ok) {
        console.warn("[Streaming STT] Ingest chunk warning:", response.statusText);
      }
    } catch (err) {
      console.error("[Streaming STT] Error sending audio chunk:", err);
    }
  }, [meetingId, token]);

  // Hàm báo kết thúc stream khi rời phòng
  const endStream = useCallback(async () => {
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
          final_sequence: sequenceRef.current,
        }),
      });
      console.log("[Streaming STT] End stream marker sent successfully.");
    } catch (err) {
      console.error("[Streaming STT] Error sending end stream:", err);
    }
  }, [meetingId, token]);

  useEffect(() => {
    if (!isEnabled || !audioTrack || !meetingId || !token) {
      return;
    }

    let isCancelled = false;

    const startCapture = async () => {
      try {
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

        meetingStartTimeRef.current = Date.now();
        lastSendTimeRef.current = Date.now();

        workletNode.port.onmessage = (event: MessageEvent<ArrayBuffer>) => {
          const int16Buffer = new Int16Array(event.data);
          pendingBufferRef.current.push(int16Buffer);

          // Stage 7: Bounded RAM buffer - nếu buffer quá 20 đoạn (~20 giây) do lag mạng thì giữ lại các frame mới nhất
          if (pendingBufferRef.current.length > 25) {
            pendingBufferRef.current = pendingBufferRef.current.slice(-20);
          }

          const now = Date.now();
          // Cứ sau mỗi 2000ms (2 giây) gom buffer và gửi 1 chunk
          if (now - lastSendTimeRef.current >= 2000) {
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
              sendChunk(combined, Math.max(0, startMs), Math.max(0, endMs));
            }

            pendingBufferRef.current = [];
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
      if (workletNodeRef.current) {
        workletNodeRef.current.disconnect();
      }
      if (mediaStreamSourceRef.current) {
        mediaStreamSourceRef.current.disconnect();
      }
      if (audioContextRef.current && audioContextRef.current.state !== "closed") {
        audioContextRef.current.close();
      }
      endStream();
      setIsStreaming(false);
    };
  }, [audioTrack, isEnabled, meetingId, token, sendChunk, endStream]);

  return {
    isStreaming,
    sequence,
  };
}
