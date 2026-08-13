"use client";

/**
 * Custom hook: chứa STATE + LOGIC của màn chat, để component chỉ lo hiển thị.
 *
 * QUY ƯỚC: file hook đặt tên `use<Việc>.ts`, luôn có `"use client"` ở đầu,
 * export 1 hàm duy nhất trùng tên file.
 */

import { useCallback, useState } from "react";

import { ApiError, api } from "@/lib/api";
import type { ChatMessage, Message } from "@/types/chat";

export function useChat() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
        created_at: new Date().toISOString(),
        sender_name: "Bạn",
      } satisfies ChatMessage,
    ]);

    try {
      const data = await api.sendChat(text);
      setMessages((prev) => [
        ...prev,
        {
          id: crypto.randomUUID(),
          conversation_id: "",
          sender_id: null,
          sender_role: "assistant_ai",
          type: "text",
          content: data.response,
          created_at: new Date().toISOString(),
          sender_name: "AI Companion",
          citations: data.citations,
        } satisfies ChatMessage,
      ]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Không kết nối được tới server");
    } finally {
      setIsLoading(false);
    }
  }, []);

  return { messages, isLoading, error, sendMessage };
}
