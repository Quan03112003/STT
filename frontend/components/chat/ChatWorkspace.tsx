"use client";

import { useEffect, useRef, useState } from "react";

import { authStore } from "@/lib/authStore";
import { api } from "@/lib/api";
import type {
  ChatMessage,
  ConversationSummary,
  CreateConversationPayload,
} from "@/types/chat";

import { AICompanion } from "./AICompanion";
import { ChatHeader } from "./ChatHeader";
import { ConversationSidebar } from "./ConversationSidebar";
import { GroupMembersDialog } from "./GroupMembersDialog";
import { MessageComposer } from "./MessageComposer";
import { MessageList } from "./MessageList";

function dedupeConversations(
  conversations: ConversationSummary[],
): ConversationSummary[] {
  const seen = new Set<string>();

  return conversations
    .filter((conversation) => {
      const key =
        conversation.type === "direct" &&
        conversation.partner?.id
          ? `direct:${conversation.partner.id}`
          : conversation.id;

      if (seen.has(key)) {
        return false;
      }

      seen.add(key);
      return true;
    })
    .sort(
      (left, right) =>
        new Date(
          right.updated_at ?? right.created_at,
        ).getTime() -
        new Date(
          left.updated_at ?? left.created_at,
        ).getTime(),
    );
}

function isSameMessage(
  left: ChatMessage,
  right: ChatMessage,
): boolean {
  if (left.id === right.id) {
    return true;
  }

  return (
    left.sender_id === right.sender_id &&
    left.type === right.type &&
    left.content === right.content &&
    left.created_at === right.created_at
  );
}

function getConversationPreview(
  message: ChatMessage,
): string | null {
  if (message.type === "voice") {
    return "🎤 Tin nhắn thoại";
  }

  return message.content;
}

function getWebSocketBaseUrl(): string {
  const apiUrl =
    process.env.NEXT_PUBLIC_API_URL ??
    "http://localhost:8000";

  return apiUrl
    .replace(/^http:/, "ws:")
    .replace(/^https:/, "wss:")
    .replace(/\/$/, "");
}

export function ChatWorkspace() {
  const [conversations, setConversations] = useState<
    ConversationSummary[]
  >([]);

  const [
    activeConversationId,
    setActiveConversationId,
  ] = useState<string | null>(null);

  const [messages, setMessages] = useState<ChatMessage[]>(
    [],
  );

  const [focusedVoiceMessageId, setFocusedVoiceMessageId] =
    useState<string | null>(null);

  const [
    loadingConversations,
    setLoadingConversations,
  ] = useState(true);

  /**
   * Chỉ dành cho lỗi tải danh sách hội thoại.
   * Lỗi này mới được truyền vào ConversationSidebar.
   */
  const [
    conversationError,
    setConversationError,
  ] = useState<string | null>(null);

  /**
   * Dành cho lỗi tải/gửi tin nhắn trong khung chat.
   * Không làm mất danh sách hội thoại bên trái.
   */
  const [chatError, setChatError] = useState<
    string | null
  >(null);

  const [sending, setSending] = useState(false);

  const [
    membersDialogOpen,
    setMembersDialogOpen,
  ] = useState(false);

  /**
   * Ngăn gửi trùng khi người dùng bấm nút nhiều lần
   * trước khi React cập nhật state sending.
   */
  const sendingRef = useRef(false);

  const activeConversation =
    conversations.find(
      (conversation) =>
        conversation.id === activeConversationId,
    ) ?? null;

  const focusedVoiceMessage =
    messages.find(
      (message) =>
        message.id === focusedVoiceMessageId &&
        message.type === "voice",
    ) ?? null;

  const hasProcessingVoice = messages.some(
    (message) =>
      message.type === "voice" &&
      (message.voice_processing_status === "pending" ||
        message.voice_processing_status === "processing"),
  );

  function appendMessage(incoming: ChatMessage): void {
    setMessages((current) => {
      const exists = current.some((message) =>
        isSameMessage(message, incoming),
      );

      if (exists) {
        return current;
      }

      return [...current, incoming];
    });
  }

  function updateConversationPreview(
    conversationId: string,
    message: ChatMessage,
  ): void {
    const preview = getConversationPreview(message);

    setConversations((current) =>
      current
        .map((conversation) =>
          conversation.id === conversationId
            ? {
                ...conversation,
                last_message: preview,
                updated_at: message.created_at,
              }
            : conversation,
        )
        .sort(
          (left, right) =>
            new Date(right.updated_at).getTime() -
            new Date(left.updated_at).getTime(),
        ),
    );
  }

  async function refreshConversations(): Promise<void> {
    try {
      setConversationError(null);

      const data = dedupeConversations(
        await api.getConversations(),
      );

      setConversations(data);

      setActiveConversationId((currentId) => {
        if (
          currentId &&
          data.some(
            (conversation) =>
              conversation.id === currentId,
          )
        ) {
          return currentId;
        }

        return data[0]?.id ?? null;
      });
    } catch (error) {
      setConversationError(
        error instanceof Error
          ? error.message
          : "Không thể tải danh sách hội thoại.",
      );
    } finally {
      setLoadingConversations(false);
    }
  }

  useEffect(() => {
    void refreshConversations();
  }, []);

  /**
   * Tải lịch sử tin nhắn khi đổi hội thoại.
   */
  useEffect(() => {
  setFocusedVoiceMessageId(null);
  if (!activeConversationId) {
    setMessages([]);
    setChatError(null);
    return;
  }

  const conversationId: string = activeConversationId;
  let mounted = true;

  async function loadMessages(): Promise<void> {
    try {
      setChatError(null);

      const data =
        await api.getConversationMessages(
          conversationId,
        );

      if (mounted) {
        setMessages(data);
      }
    } catch (error) {
      if (!mounted) {
        return;
      }

      setChatError(
        error instanceof Error
          ? error.message
          : "Không thể tải tin nhắn.",
      );
    }
  }

  void loadMessages();

  return () => {
    mounted = false;
  };
}, [activeConversationId]);

  /** Worker cập nhật transcript/tóm tắt ngoài tiến trình web nên poll tới khi voice xong. */
  useEffect(() => {
    if (!activeConversationId || !hasProcessingVoice) {
      return;
    }

    const conversationId = activeConversationId;
    const timer = window.setInterval(() => {
      void api
        .getConversationMessages(conversationId)
        .then((data) => {
          setMessages(data);
        })
        .catch((error) => {
          console.error("Không thể cập nhật trạng thái voice:", error);
        });
    }, 3000);

    return () => {
      window.clearInterval(timer);
    };
  }, [activeConversationId, hasProcessingVoice]);

  /**
   * Kết nối WebSocket của hội thoại hiện tại.
   */
useEffect(() => {
  if (!activeConversationId) {
    return;
  }

  const conversationId: string =
    activeConversationId;

  const token = authStore.getToken();

  if (!token) {
    return;
  }

  const wsBaseUrl = getWebSocketBaseUrl();

  const websocketUrl =
    `${wsBaseUrl}/api/v1/chat/ws` +
    `?conversation_id=${encodeURIComponent(
      conversationId,
    )}` +
    `&token=${encodeURIComponent(token)}`;

  const socket = new WebSocket(websocketUrl);

  socket.onmessage = (
    event: MessageEvent<string>,
  ) => {
    try {
      const incoming = JSON.parse(
        event.data,
      ) as ChatMessage;

      if (
        incoming.conversation_id !==
        conversationId
      ) {
        return;
      }

      appendMessage(incoming);

      updateConversationPreview(
        conversationId,
        incoming,
      );
    } catch (error) {
      console.error(
        "Payload WebSocket không hợp lệ:",
        error,
      );
    }
  };

  socket.onerror = (event) => {
    console.error(
      "Không thể kết nối WebSocket:",
      event,
    );
  };

  return () => {
    socket.close();
  };
}, [activeConversationId]);

  async function handleCreateConversation(
    payload: CreateConversationPayload,
  ): Promise<void> {
    try {
      setConversationError(null);
      setChatError(null);

      const conversation =
        await api.createConversation(payload);

      setConversations((current) => {
        const exists = current.some(
          (item) => item.id === conversation.id,
        );

        if (exists) {
          return current.map((item) =>
            item.id === conversation.id
              ? conversation
              : item,
          );
        }

        return [conversation, ...current];
      });

      setActiveConversationId(conversation.id);
      setMessages([]);

      await refreshConversations();
    } catch (error) {
      setConversationError(
        error instanceof Error
          ? error.message
          : "Không thể tạo cuộc trò chuyện.",
      );

      throw error;
    }
  }

  async function handleSendMessage(
  content: string,
): Promise<void> {
  if (
    !activeConversationId ||
    sendingRef.current
  ) {
    return;
  }

  const conversationId: string =
    activeConversationId;

  sendingRef.current = true;
  setSending(true);
  setChatError(null);

  try {
    const message =
      await api.sendConversationMessage(
        conversationId,
        content,
      );

    appendMessage(message);

    updateConversationPreview(
      conversationId,
      message,
    );
  } catch (error) {
    setChatError(
      error instanceof Error
        ? error.message
        : "Không thể gửi tin nhắn.",
    );

    throw error;
  } finally {
    sendingRef.current = false;
    setSending(false);
  }
}

  async function handleSendVoice(
  audioBlob: Blob,
  durationSec: number,
): Promise<void> {
  if (
    !activeConversationId ||
    sendingRef.current
  ) {
    return;
  }

  const conversationId: string =
    activeConversationId;

  sendingRef.current = true;
  setSending(true);
  setChatError(null);

  try {
    if (
      typeof api.sendVoiceMessage !== "function"
    ) {
      throw new Error(
        "Frontend chưa khai báo api.sendVoiceMessage trong lib/api.ts.",
      );
    }

    const message =
      await api.sendVoiceMessage(
        conversationId,
        audioBlob,
        durationSec,
      );

    appendMessage(message);

    updateConversationPreview(
      conversationId,
      message,
    );
  } catch (error) {
    setChatError(
      error instanceof Error
        ? error.message
        : "Không thể gửi tin nhắn thoại.",
    );

    throw error;
  } finally {
    sendingRef.current = false;
    setSending(false);
  }
}

  function handleSelectConversation(
    conversationId: string,
  ): void {
    setChatError(null);
    setActiveConversationId(conversationId);
  }

  return (
    <div>
      <section className="page-heading compact">
        <div>
          <span className="eyebrow">
            TEAM MESSAGING
          </span>

          <h1>Nhắn tin</h1>

          <p>
            Trao đổi với cá nhân và lưu lịch sử
            chat vào database.
          </p>
        </div>
      </section>

      <div className="chat-layout">
        <ConversationSidebar
          conversations={conversations}
          activeConversationId={
            activeConversationId
          }
          onSelectConversation={
            handleSelectConversation
          }
          onCreateConversation={
            handleCreateConversation
          }
          loading={loadingConversations}
          errorMessage={conversationError}
        />

        <section className="panel chat-main">
          <ChatHeader
            conversation={activeConversation}
            onManageMembers={
              activeConversation?.type === "group"
                ? () => {
                    setMembersDialogOpen(true);
                  }
                : undefined
            }
          />

          <MessageList
            messages={messages}
            conversation={activeConversation}
            focusedMessageId={focusedVoiceMessageId}
            onOpenInsight={setFocusedVoiceMessageId}
          />

          {chatError ? (
            <div
              className="chat-error"
              role="alert"
            >
              <span>{chatError}</span>

              <button
                type="button"
                aria-label="Đóng thông báo lỗi"
                onClick={() => {
                  setChatError(null);
                }}
              >
                ×
              </button>
            </div>
          ) : null}

          <MessageComposer
            onSendMessage={handleSendMessage}
            onSendVoice={handleSendVoice}
            disabled={
              sending || !activeConversation
            }
          />
        </section>

        <AICompanion
          conversationId={activeConversationId}
          focusedMessage={focusedVoiceMessage}
          onClearFocus={() => setFocusedVoiceMessageId(null)}
        />
      </div>

      <GroupMembersDialog
        conversation={activeConversation}
        open={membersDialogOpen}
        onClose={() => {
          setMembersDialogOpen(false);
        }}
      />
    </div>
  );
}
