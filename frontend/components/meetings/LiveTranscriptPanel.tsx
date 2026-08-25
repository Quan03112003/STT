"use client";

import React, { useEffect, useState, useRef, useCallback } from "react";
import { API_BASE_URL } from "@/lib/api";

interface LiveTranscriptItem {
  id: string;
  meeting_id: string;
  speaker_user_id: string;
  speaker_name: string;
  start_ms: number;
  end_ms: number;
  text: string;
  is_final: boolean;
  timestamp?: string;
}

interface LiveTranscriptPanelProps {
  meetingId: string;
  token: string | null;
}

const POLL_INTERVAL_MS = 1500;

export function LiveTranscriptPanel({ meetingId, token }: LiveTranscriptPanelProps) {
  const [transcripts, setTranscripts] = useState<LiveTranscriptItem[]>([]);
  const [autoScroll, setAutoScroll] = useState(true);
  const [transport, setTransport] = useState<"ws" | "poll">("ws");
  const containerRef = useRef<HTMLDivElement>(null);

  // Gộp item mới vào danh sách, thay item cũ trùng id (partial → final cùng id)
  const mergeItems = useCallback((items: LiveTranscriptItem[]) => {
    if (!items.length) return;
    setTranscripts((prev) => {
      const byId = new Map(prev.map((t) => [t.id, t]));
      for (const item of items) byId.set(item.id, item);
      return Array.from(byId.values());
    });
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
          const item = JSON.parse(event.data as string) as LiveTranscriptItem;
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
    <div className="flex flex-col h-full bg-slate-900/90 backdrop-blur border border-slate-800 rounded-xl overflow-hidden shadow-2xl">
      {/* Panel Header */}
      <div className="px-4 py-3 bg-slate-800/80 border-b border-slate-700/60 flex items-center justify-between">
        <div className="flex items-center space-x-2">
          <span className="relative flex h-3 w-3">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
            <span className="relative inline-flex rounded-full h-3 w-3 bg-emerald-500"></span>
          </span>
          <h3 className="font-semibold text-sm text-slate-100">Live Transcript</h3>
          <span
            className={`text-[10px] px-1.5 py-0.5 rounded-full font-mono ${
              transport === "ws"
                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                : "bg-amber-500/20 text-amber-300 border border-amber-500/30"
            }`}
            title={transport === "ws" ? "WebSocket push" : "Polling 1.5s (fallback)"}
          >
            {transport === "ws" ? "WS" : "POLL"}
          </span>
        </div>
        <button
          onClick={() => setAutoScroll(!autoScroll)}
          className={`text-xs px-2.5 py-1 rounded transition-colors ${
            autoScroll
              ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
              : "bg-slate-700 text-slate-400 hover:text-slate-200"
          }`}
        >
          {autoScroll ? "Tự động cuộn ON" : "Tự động cuộn OFF"}
        </button>
      </div>

      {/* Transcript Items Container */}
      <div
        ref={containerRef}
        className="flex-1 p-4 overflow-y-auto space-y-3.5 scrollbar-thin scrollbar-thumb-slate-700"
      >
        {transcripts.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-slate-500 text-sm space-y-2 py-8">
            <svg
              className="w-8 h-8 opacity-40 animate-pulse text-emerald-400"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.5}
                d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 100-6 3 3 0 000 6z"
              />
            </svg>
            <p>Đang lắng nghe giọng nói trong cuộc họp...</p>
          </div>
        ) : (
          transcripts.map((item) => (
            <div
              key={item.id}
              className={`p-3 rounded-lg border transition-all ${
                item.is_final
                  ? "bg-slate-800/40 border-slate-700/50 text-slate-200"
                  : "bg-emerald-950/20 border-emerald-500/30 text-emerald-100 animate-pulse"
              }`}
            >
              <div className="flex items-center justify-between mb-1.5">
                <span className="font-medium text-xs text-emerald-400 flex items-center space-x-1.5">
                  <span>👤 {item.speaker_name}</span>
                </span>
                <span className="text-[10px] text-slate-400 font-mono">
                  {formatTimestamp(item.start_ms)}
                </span>
              </div>
              <p className="text-sm leading-relaxed whitespace-pre-wrap">{item.text}</p>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
