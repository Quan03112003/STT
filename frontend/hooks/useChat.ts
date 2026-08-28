"use client";

/**
 * Custom hook: chứa STATE + LOGIC của màn chat, để component chỉ lo hiển thị.
 *
 * QUY ƯỚC: file hook đặt tên `use<Việc>.ts`, luôn có `"use client"` ở đầu,
 * export 1 hàm duy nhất trùng tên file.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api } from "@/lib/api";
import type { ChatMessage, ChatTurn, Message } from "@/types/chat";

export function useChat(opts?: {
  jobId?: string | null;
  meetingId?: string | null;
  conversationId?: string | null;
}) {
  const jobId = opts?.jobId ?? null;
  const meetingId = opts?.meetingId ?? null;
  const conversationId = opts?.conversationId ?? null;
  const [messages, setMessages] = useState<Message[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /** Đổi file/hội thoại đang chọn → xoá lịch sử chat cũ, tránh nhầm sự kiện giữa các phiên. */
  useEffect(() => {
    setMessages([]);
    setError(null);
  }, [jobId, meetingId, conversationId]);

  /**
   * Các lượt của CHÍNH panel này để gửi kèm cho QueryRewriter giải đại từ.
   *
   * Panel AI không lưu hội thoại của nó xuống DB, nên nếu không gửi lên thì server thấy
   * lịch sử TRỐNG và mọi câu follow-up ("nó hoạt động thế nào?") sẽ bị trả về nguyên văn.
   * Đọc từ ref chứ không đưa `messages` vào deps: thêm deps sẽ dựng lại `sendMessage` sau
   * mỗi lượt, làm hỏng identity mà component đang dựa vào.
   */
  const messagesRef = useRef<Message[]>([]);
  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

  const sendMessage = useCallback(async (content: string) => {
    const text = content.trim();
    if (!text) return;

    const history: ChatTurn[] = messagesRef.current
      .filter((message) => (message.content ?? "").trim().length > 0)
      .slice(-6)
      .map((message) => ({
        role: message.sender_role === "user" ? "user" : "ai",
        content: (message.content ?? "").trim(),
      }));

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
        meetingId: meetingId ?? undefined,
        conversationId: conversationId ?? undefined,
        history,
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
          sender_name: jobId ? "AI file" : "AI Companion",
          citations: data.citations,
          sources: data.sources,
        } satisfies ChatMessage,
      ]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Không kết nối được tới server");
    } finally {
      setIsLoading(false);
    }
  }, [jobId, meetingId, conversationId]);

  return { messages, isLoading, error, sendMessage };
}
