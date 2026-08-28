"use client";

import React, { useEffect, useState, useRef, useCallback } from "react";
import { API_BASE_URL } from "@/lib/api";
import {
  getLiveTranscriptDisplayState,
  mergeLiveTranscriptItems,
  type LiveTranscriptItem,
} from "@/lib/liveTranscript";

interface LiveTranscriptPanelProps {
  meetingId: string;
  token: string | null;
}

const POLL_INTERVAL_MS = 1500;
const LATENCY_DEBUG = process.env.NEXT_PUBLIC_STREAMING_LATENCY_DEBUG === "true";

export function LiveTranscriptPanel({ meetingId, token }: LiveTranscriptPanelProps) {
  const [transcripts, setTranscripts] = useState<LiveTranscriptItem[]>([]);
  const [autoScroll, setAutoScroll] = useState(true);
  const [transport, setTransport] = useState<"ws" | "poll">("ws");
  const containerRef = useRef<HTMLDivElement>(null);
  const reportedRenderRef = useRef<Set<string>>(new Set());

  // Gộp item mới vào danh sách, thay item cũ trùng id (partial → final cùng id)
  const mergeItems = useCallback((items: LiveTranscriptItem[]) => {
    if (!items.length) return;
    const t13 = Date.now();
    const measured = LATENCY_DEBUG ? items.map((item) => ({
      ...item,
      timing: item.timing?.t12_browser_ws_ms
        ? { ...item.timing, t13_react_merge_ms: t13 }
        : item.timing,
    })) : items;
    setTranscripts((prev) => mergeLiveTranscriptItems(prev, measured));
  }, []);

  // Stage 6: WebSocket push — rớt kênh thì tự rơi về polling (không treo UI)
  useEffect(() => {
    if (!meetingId || !token) return;

    let ws: WebSocket | null = null;
    let closedByUs = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pollTimer: ReturnType<typeof setInterval> | null = null;

    const startPolling = () => {
      setTransport("poll");
      if (pollTimer) return;
      pollTimer = setInterval(async () => {
        try {
          const response = await fetch(`${API_BASE_URL}/api/v1/meetings/${meetingId}/stream/live-transcript?limit=100`, {
            headers: { Authorization: `Bearer ${token}` },
          });
          if (response.ok) {
            const data: LiveTranscriptItem[] = await response.json();
            mergeItems(data);
          }
        } catch { /* lần sau thử lại */ }
      }, POLL_INTERVAL_MS);
    };

    const connectWs = () => {
      // WS URL tự build từ API_BASE_URL (không phụ thuộc api.ts — file shared không sửa)
      const wsBase = API_BASE_URL.replace(/^http/, "ws");
      const wsUrl = `${wsBase}/api/v1/meetings/${meetingId}/stream/ws?token=${encodeURIComponent(token)}`;
      try {
        ws = new WebSocket(wsUrl);
      } catch {
        startPolling();
        return;
      }
      ws.onopen = () => {
        setTransport("ws");
        if (pollTimer) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
      };
      ws.onmessage = (event) => {
        try {
          const t12 = Date.now();
          const item = JSON.parse(event.data as string) as LiveTranscriptItem;
          if (LATENCY_DEBUG) {
            item.timing = { ...(item.timing || {}), t12_browser_ws_ms: t12 };
          }
          mergeItems([item]);
        } catch { /* bỏ qua message lạ */ }
      };
      ws.onclose = () => {
        ws = null;
        if (closedByUs) return;
        // WS không khả dụng (proxy chặn / backend tắt) → chuyển hẳn sang polling
        startPolling();
      };
      ws.onerror = () => {
        try { ws?.close(); } catch { /* ignore */ }
      };
    };

    connectWs();

    return () => {
      closedByUs = true;
      try { ws?.close(); } catch { /* ignore */ }
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (pollTimer) clearInterval(pollTimer);
    };
  }, [meetingId, token, mergeItems]);

  useEffect(() => {
    if (!LATENCY_DEBUG || !token) return;
    const pending = transcripts.filter((item) => {
      if (!item.timing?.t12_browser_ws_ms) return false;
      const key = `${item.id}:${item.is_final}:${item.timing.t10_redis_publish_ms || 0}`;
      if (reportedRenderRef.current.has(key)) return false;
      reportedRenderRef.current.add(key);
      return true;
    });
    if (!pending.length) return;

    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        const t14 = Date.now();
        for (const item of pending) {
          const timing: Record<string, number | string | boolean | null> = {
            ...(item.timing || {}),
            t14_browser_rendered_ms: t14,
          };
          const streamSessionId = String(timing.stream_session_id || "");
          const sequence = Number(timing.sequence);
          if (!streamSessionId || !Number.isFinite(sequence)) continue;
          void fetch(`${API_BASE_URL}/api/v1/meetings/${meetingId}/stream/latency-event`, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Authorization: `Bearer ${token}`,
            },
            body: JSON.stringify({
              participant_id: item.speaker_user_id,
              stream_session_id: streamSessionId,
              sequence,
              utterance_id: item.id,
              is_final: item.is_final,
              timing,
            }),
          }).catch(() => undefined);
        }
      });
    });
  }, [meetingId, token, transcripts]);

  // Cuộn tự động xuống đáy khi có dòng mới
  useEffect(() => {
    if (autoScroll && containerRef.current) {
      containerRef.current.scrollTop = containerRef.current.scrollHeight;
    }
  }, [transcripts, autoScroll]);

  const formatTimestamp = (ms: number) => {
    const totalSec = Math.floor(ms / 1000);
    const mins = Math.floor(totalSec / 60);
    const secs = totalSec % 60;
    return `${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`;
  };

  return (
    <section className="live-transcript" aria-label="Bản chép lời trực tiếp">
      <header className="live-transcript-head">
        <div className="live-transcript-title">
          <span className="live-transcript-dot" aria-hidden="true"><span /></span>
          <h3>Phụ đề trực tiếp</h3>
          <span className={`live-transcript-transport is-${transport}`}>
            {transport === "ws" ? "TRỰC TIẾP" : "ĐANG NỐI LẠI"}
          </span>
        </div>
        <button
          onClick={() => setAutoScroll(!autoScroll)}
          className={`live-transcript-scroll ${autoScroll ? "is-on" : ""}`}
          aria-pressed={autoScroll}
        >
          {autoScroll ? "Tự cuộn" : "Cuộn tay"}
        </button>
      </header>

      <div ref={containerRef} className="live-transcript-body" aria-live="polite">
        {transcripts.length === 0 ? (
          <div className="live-transcript-empty">
            <svg fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 100-6 3 3 0 000 6z" />
            </svg>
            <p>Đang lắng nghe cuộc họp…</p>
            <small>Lời nói sẽ xuất hiện ở đây theo từng người.</small>
          </div>
        ) : transcripts.map((item) => {
          const displayState = getLiveTranscriptDisplayState(item);
          const isRecognizing = displayState === "recognizing";
          const isUnavailable = displayState === "unavailable";
          return (
            <div key={item.id} className={`live-transcript-item is-${displayState}`}>
              <div className="live-transcript-meta">
                <span className="live-transcript-speaker">{item.speaker_name}</span>
                {!item.is_final && <span className="live-transcript-typing">đang nói</span>}
                <time>{formatTimestamp(item.start_ms)}</time>
              </div>
              {isRecognizing ? (
                <div className="live-transcript-recognizing" role="status">
                  <span className="live-transcript-dots" aria-hidden="true">
                    <i /><i /><i />
                  </span>
                  Đang nhận dạng…
                </div>
              ) : isUnavailable ? (
                <div className="live-transcript-recognizing" role="status">
                  Phụ đề trực tiếp tạm thời không khả dụng
                </div>
              ) : (
                <p>{item.text}</p>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
