"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, api } from "@/lib/api";
import type { ChatMessage, Message } from "@/types/chat";

export function useChat(opts?: {
  jobId?: string | null;
  conversationId?: string | null;
}) {
  const jobId = opts?.jobId ?? null;
  const conversationId = opts?.conversationId ?? null;
  const [messages, setMessages] = useState<Message[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setMessages([]);
    setError(null);
  }, [jobId, conversationId]);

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
        audio_job_id: null,
        voice_processing_status: null,
        voice_summary: null,
        voice_error: null,
        created_at: new Date().toISOString(),
        sender_name: "Bạn",
      } satisfies ChatMessage,
    ]);

    try {
      const data = await api.sendChat(text, {
        jobId: jobId ?? undefined,
        conversationId: conversationId ?? undefined,
      });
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
          audio_job_id: null,
          voice_processing_status: null,
          voice_summary: null,
          voice_error: null,
          created_at: new Date().toISOString(),
          sender_name: "AI file",
          citations: data.citations,
        } satisfies ChatMessage,
      ]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Không kết nối được tới server");
    } finally {
      setIsLoading(false);
    }
  }, [jobId, conversationId]);

  return { messages, isLoading, error, sendMessage };
}
