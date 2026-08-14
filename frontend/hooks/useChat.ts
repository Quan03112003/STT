"use client";

/**
 * Custom hook: chứa STATE + LOGIC của màn chat, để component chỉ lo hiển thị.
 *
 * QUY ƯỚC: file hook đặt tên `use<Việc>.ts`, luôn có `"use client"` ở đầu,
 * export 1 hàm duy nhất trùng tên file.
 */

import { useCallback, useEffect, useState } from "react";

import { ApiError, api } from "@/lib/api";
import type { ChatMessage, Message } from "@/types/chat";

export function useChat(opts?: { jobId?: string | null }) {
  const jobId = opts?.jobId ?? null;
  const [messages, setMessages] = useState<Message[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /** Đổi file đang chọn (jobId) → xoá lịch sử chat cũ, tránh nhầm sự kiện giữa các file. */
  useEffect(() => {
    setMessages([]);
    setError(null);
  }, [jobId]);

  const sendMessage = useCallback(async (content: string) => {
    const text = content.trim();
    if (!text) return;

    setError(null);
    setIsLoading(true);
    setMessages((prev) => [
      ...prev,
      {
        id: crypto.randomUUID(),
        conversation_id: "",
        sender_id: null,
        sender_role: "user",
        type: "text",
        content: text,
        audio_url: null,
        audio_duration_sec: null,
        created_at: new Date().toISOString(),
        sender_name: "Bạn",
      } satisfies ChatMessage,
    ]);

    try {
      const data = await api.sendChat(text, { jobId: jobId ?? undefined });
      setMessages((prev) => [
        ...prev,
        {
          id: crypto.randomUUID(),
          conversation_id: "",
          sender_id: null,
          sender_role: "assistant_ai",
          type: "text",
          content: data.response,
          audio_url: null,
          audio_duration_sec: null,
          created_at: new Date().toISOString(),
          sender_name: jobId ? "AI file" : "AI Companion",
          citations: data.citations,
        } satisfies ChatMessage,
      ]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Không kết nối được tới server");
    } finally {
      setIsLoading(false);
    }
  }, [jobId]);

  return { messages, isLoading, error, sendMessage };
}
