"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { useChat } from "@/hooks/useChat";
import { api } from "@/lib/api";
import { formatMs } from "@/lib/utils";
import type { ChatMessage, VoiceMessageInsight } from "@/types/chat";


type Props = {
  conversationId: string | null;
  focusedMessage: ChatMessage | null;
  onClearFocus: () => void;
};

function formatDuration(seconds: number | null): string {
  if (seconds == null || seconds < 0) return "0:00";
  const minutes = Math.floor(seconds / 60);
  const remaining = Math.floor(seconds % 60);
  return `${minutes}:${String(remaining).padStart(2, "0")}`;
}

export function AICompanion({
  conversationId,
  focusedMessage,
  onClearFocus,
}: Props) {
  const focusedJobId = focusedMessage?.audio_job_id ?? null;
  const { messages, isLoading, error, sendMessage } = useChat({
    conversationId: focusedMessage ? null : conversationId,
    jobId: focusedJobId,
  });
  const [question, setQuestion] = useState("");
  const [insight, setInsight] = useState<VoiceMessageInsight | null>(null);
  const [insightError, setInsightError] = useState<string | null>(null);
  const [loadingInsight, setLoadingInsight] = useState(false);
  const [activeTab, setActiveTab] = useState<"summary" | "transcript">("summary");
  const [refreshToken, setRefreshToken] = useState(0);

  // Mở khung chat = tín hiệu sớm "sắp có câu hỏi". Đánh thức container Modal ngay để
  // người dùng không phải chờ cold start (~30-60s nạp Qwen 7B) ở câu hỏi đầu tiên.
  // Chạy đúng một lần khi mount; phía server đã tự chặn gọi dồn trong 2 phút.
  useEffect(() => {
    void api.prewarmRewriter();
  }, []);

  useEffect(() => {
    setQuestion("");
    setActiveTab("summary");
    setInsight(null);
    setInsightError(null);
  }, [focusedMessage?.id]);

  useEffect(() => {
    if (!focusedMessage) return;

    const messageId = focusedMessage.id;
    let cancelled = false;
    let timer: number | null = null;

    async function refresh(): Promise<VoiceMessageInsight | null> {
      try {
        const data = await api.getVoiceInsight(messageId);
        if (cancelled) return null;
        setInsight(data);
        setInsightError(null);
        if (
          data.status !== "pending" &&
          data.status !== "processing" &&
          timer !== null
        ) {
          window.clearInterval(timer);
          timer = null;
        }
        return data;
      } catch (requestError) {
        if (cancelled) return null;
        setInsightError(
          requestError instanceof Error
            ? requestError.message
            : "Không thể tải kết quả voice.",
        );
        if (timer !== null) {
          window.clearInterval(timer);
          timer = null;
        }
        return null;
      } finally {
        if (!cancelled) setLoadingInsight(false);
      }
    }

    setLoadingInsight(true);
    void refresh().then((data) => {
      if (
        !cancelled &&
        (data?.status === "pending" || data?.status === "processing")
      ) {
        timer = window.setInterval(() => {
          void refresh();
        }, 3000);
      }
    });

    return () => {
      cancelled = true;
      if (timer !== null) window.clearInterval(timer);
    };
  }, [focusedMessage?.id, refreshToken]);

  async function handleSend() {
    const text = question.trim();
    const hasScope = focusedMessage
      ? Boolean(focusedJobId && insight?.can_ask)
      : Boolean(conversationId);
    if (!text || isLoading || !hasScope) return;
    setQuestion("");
    await sendMessage(text);
  }

  async function handleForceSummary(): Promise<void> {
    if (!focusedMessage || loadingInsight) return;
    setLoadingInsight(true);
    setInsightError(null);
    try {
      const data = await api.requestVoiceInsight(focusedMessage.id, true);
      setInsight(data);
      setRefreshToken((current) => current + 1);
    } catch (requestError) {
      setInsightError(
        requestError instanceof Error
          ? requestError.message
          : "Không thể yêu cầu tóm tắt lại.",
      );
      setLoadingInsight(false);
    }
  }

  const canAsk = focusedMessage
    ? Boolean(focusedJobId && insight?.can_ask)
    : Boolean(conversationId);

  return (
    <aside className="panel ai-side">
      <div className="ai-header">
        <div className="ai-avatar">
          <Icon name="sparkles" size={28} />
        </div>
        <div>
          <h3>AI Companion</h3>
          <p>
            {focusedMessage
              ? `${focusedMessage.sender_name ?? "Người dùng"} · ${formatDuration(
                  focusedMessage.audio_duration_sec,
                )}`
              : "Chỉ hỏi transcript, tóm tắt và tin nhắn của hội thoại đang mở."}
          </p>
        </div>
      </div>

      {focusedMessage ? (
        <div className="ai-section voice-insight">
          <Button type="button" variant="ghost" size="sm" onClick={onClearFocus}>
            Quay lại hội thoại
          </Button>
          <div className="voice-insight-tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "summary"}
              className={activeTab === "summary" ? "active" : ""}
              onClick={() => setActiveTab("summary")}
            >
              Tóm tắt
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "transcript"}
              className={activeTab === "transcript" ? "active" : ""}
              onClick={() => setActiveTab("transcript")}
            >
              Bản ghi
            </button>
          </div>

          {loadingInsight && !insight ? <p>Đang tải kết quả voice…</p> : null}
          {insightError ? <p className="form-error">{insightError}</p> : null}
          {insight?.status === "pending" || insight?.status === "processing" ? (
            <p>{insight.progress_stage ?? "Voice đang được xử lý…"}</p>
          ) : null}
          {insight?.status === "error" ? (
            <p className="form-error">
              {insight.error ?? "Không xử lý được voice."}
            </p>
          ) : null}

          {activeTab === "summary" ? (
            <div className="voice-insight-content">
              <p>{insight?.summary ?? "Chưa có bản tóm tắt."}</p>
              {insight?.summary_items.length ? (
                <ol>
                  {insight.summary_items.map((item) => (
                    <li key={item.order_index}>
                      {item.topic ? <strong>{item.topic}: </strong> : null}
                      {item.content}
                    </li>
                  ))}
                </ol>
              ) : null}
            </div>
          ) : (
            <div className="voice-insight-content">
              <p>{insight?.transcript ?? "Chưa có bản ghi."}</p>
            </div>
          )}

          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={
              loadingInsight ||
              insight?.status === "pending" ||
              insight?.status === "processing"
            }
            onClick={() => void handleForceSummary()}
          >
            Tóm tắt lại
          </Button>
        </div>
      ) : null}

      <div className="ai-section">
        <span className="ai-title">
          {focusedMessage ? "Hỏi về voice này" : "Hội thoại"}
        </span>
        <div className="ai-history">
          {messages.length === 0 && !isLoading ? (
            <div className="ai-turn">
              <span>
                {focusedMessage
                  ? "Hỏi trực tiếp về transcript hoặc tóm tắt của voice này."
                  : "Hỏi về quyết định, việc cần làm hoặc nội dung voice trong hội thoại này."}
              </span>
            </div>
          ) : null}
          {messages.map((message) => (
            <div key={message.id} className="ai-turn">
              <strong>{message.sender_role === "user" ? "Bạn" : "AI"}</strong>
              <span className="ai-message-text">
                {message.content}
              </span>
              {message.citations && message.citations.length > 0 ? (
                <ul className="message-citations">
                  {message.citations.map((citation, index) => {
                    const startMs = citation.citations?.[0]?.start_ms ?? null;
                    return (
                      <li key={citation.id}>
                        [F{index + 1}]
                        {startMs != null ? ` ${formatMs(startMs)}` : ""}{" "}
                        {citation.type}: {citation.content}
                      </li>
                    );
                  })}
                </ul>
              ) : null}
            </div>
          ))}
          {isLoading ? (
            <div className="ai-turn">
              <span>Đang tìm trong bộ nhớ sự kiện...</span>
            </div>
          ) : null}
        </div>
        {error ? <p className="form-error">{error}</p> : null}
        <textarea
          rows={4}
          value={question}
          disabled={!canAsk || isLoading}
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void handleSend();
            }
          }}
          placeholder={
            canAsk
              ? focusedMessage
                ? "Ví dụ: voice này đã chốt việc gì?"
                : "Ví dụ: voice vừa gửi đã chốt việc gì?"
              : focusedMessage
                ? "Voice chưa có transcript hoặc tóm tắt"
                : "Chọn một hội thoại trước"
          }
        />
        <Button
          type="button"
          className="w-full mt-3"
          disabled={!canAsk || !question.trim() || isLoading}
          onClick={() => void handleSend()}
        >
          <Icon name="send" size={16} />
          {isLoading ? "Đang hỏi..." : "Gửi tới AI"}
        </Button>
      </div>
    </aside>
  );
}
