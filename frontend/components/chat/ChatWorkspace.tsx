"use client";

import { useEffect, useRef, useState } from "react";

import { authStore } from "@/lib/authStore";
import { api } from "@/lib/api";
import type { ChatMessage, ConversationSummary, CreateConversationPayload } from "@/types/chat";

import { ConversationSidebar } from "./ConversationSidebar";
import { ChatHeader } from "./ChatHeader";
import { MessageList } from "./MessageList";
import { MessageComposer } from "./MessageComposer";
import { AICompanion } from "./AICompanion";
import { GroupMembersDialog } from "./GroupMembersDialog";

function dedupeConversations(conversations: ConversationSummary[]) {
  const seen = new Set<string>();

  return conversations
    .filter((conversation) => {
      const key = conversation.type === "direct" && conversation.partner?.id ? `direct:${conversation.partner.id}` : conversation.id;
      if (seen.has(key)) {
        return false;
      }
      seen.add(key);
      return true;
    })
    .sort((left, right) => new Date(right.updated_at ?? right.created_at).getTime() - new Date(left.updated_at ?? left.created_at).getTime());
}

export function ChatWorkspace() {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingConversations, setLoadingConversations] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [membersDialogOpen, setMembersDialogOpen] = useState(false);
  const sendingRef = useRef(false);

  const activeConversation = conversations.find((conversation) => conversation.id === activeConversationId) ?? null;

  const refreshConversations = async () => {
    try {
      const data = dedupeConversations(await api.getConversations());
      setConversations(data);
      if (!activeConversationId && data.length > 0) {
        setActiveConversationId(data[0].id);
      }
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "Không thể tải hội thoại");
    } finally {
      setLoadingConversations(false);
    }
  };

  useEffect(() => {
    void refreshConversations();
  }, []);

  useEffect(() => {
    if (!activeConversationId) return;

    let mounted = true;
    const loadMessages = async () => {
      try {
        const data = await api.getConversationMessages(activeConversationId);
        if (mounted) setMessages(data);
      } catch (error) {
        if (mounted) setErrorMessage(error instanceof Error ? error.message : "Không thể tải tin nhắn");
      }
    };

    void loadMessages();
    return () => {
      mounted = false;
    };
  }, [activeConversationId]);

  useEffect(() => {
    if (!activeConversationId) return;

    const token = authStore.getToken();
    if (!token) return;

    const wsBaseUrl = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000")
      .replace(/^http/, "ws")
      .replace(/\/$/, "");
    const socket = new WebSocket(`${wsBaseUrl}/api/v1/chat/ws?conversation_id=${activeConversationId}&token=${encodeURIComponent(token)}`);

    socket.onmessage = (event) => {
      const incoming = JSON.parse(event.data) as ChatMessage;
      if (incoming.conversation_id !== activeConversationId) return;

      setMessages((current) => {
        const exists = current.some((message) =>
          message.id === incoming.id ||
          (message.content === incoming.content && message.sender_id === incoming.sender_id && message.created_at === incoming.created_at)
        );
        return exists ? current : [...current, incoming];
      });
      setConversations((current) => current.map((conversation) => (conversation.id === activeConversationId ? { ...conversation, last_message: incoming.content ?? null } : conversation)));
    };

    return () => {
      socket.close();
    };
  }, [activeConversationId]);

  const handleCreateConversation = async (payload: CreateConversationPayload) => {
    const conversation = await api.createConversation(payload);
    setConversations((current) => (current.some((item) => item.id === conversation.id) ? current.map((item) => (item.id === conversation.id ? conversation : item)) : [conversation, ...current]));
    setActiveConversationId(conversation.id);
    setMessages([]);
    await refreshConversations();
  };

  const handleSendMessage = async (content: string) => {
    if (!activeConversationId || sendingRef.current) return;

    sendingRef.current = true;
    setSending(true);
    try {
      const message = await api.sendConversationMessage(activeConversationId, content);
      setMessages((current) => {
        const exists = current.some((existing) => existing.id === message.id || (existing.content === message.content && existing.sender_id === message.sender_id && existing.created_at === message.created_at));
        return exists ? current : [...current, message];
      });
      setConversations((current) => current.map((conversation) => (conversation.id === activeConversationId ? { ...conversation, last_message: message.content ?? null } : conversation)));
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  return (
    <div>
      <section className="page-heading compact">
        <div>
          <span className="eyebrow">TEAM MESSAGING</span>
          <h1>Nhắn tin</h1>
          <p>Trao đổi với cá nhân và lưu lịch sử chat vào database.</p>
        </div>
      </section>

      <div className="chat-layout">
        <ConversationSidebar
          conversations={conversations}
          activeConversationId={activeConversationId}
          onSelectConversation={setActiveConversationId}
          onCreateConversation={handleCreateConversation}
          loading={loadingConversations}
          errorMessage={errorMessage}
        />

        <section className="panel chat-main">
          <ChatHeader conversation={activeConversation} onManageMembers={activeConversation?.type === "group" ? () => setMembersDialogOpen(true) : undefined} />
          <MessageList messages={messages} conversation={activeConversation} />
          <MessageComposer onSendMessage={handleSendMessage} disabled={sending || !activeConversation} />
        </section>

        <AICompanion />
      </div>
      <GroupMembersDialog conversation={activeConversation} open={membersDialogOpen} onClose={() => setMembersDialogOpen(false)} />
    </div>
  );
}
