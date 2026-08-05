"use client";

import { useState } from "react";

import { Icon } from "@/components/ui/Icon";
import { Button } from "@/components/ui/Button";
import type { ConversationSummary, CreateConversationPayload } from "@/types/chat";

import { NewConversationDialog } from "./NewConversationDialog";

interface Props {
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  onSelectConversation: (conversationId: string) => void;
  onCreateConversation: (payload: CreateConversationPayload) => Promise<void>;
  loading: boolean;
  errorMessage: string | null;
}

export function ConversationSidebar({
  conversations,
  activeConversationId,
  onSelectConversation,
  onCreateConversation,
  loading,
  errorMessage,
}: Props) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");

  const filteredConversations = conversations.filter((conversation) => {
    const title = conversation.type === "direct"
      ? conversation.partner?.full_name ?? "Cuộc trò chuyện"
      : conversation.name ?? "Cuộc trò chuyện";
    return `${title} ${conversation.last_message ?? ""}`.toLocaleLowerCase().includes(search.toLocaleLowerCase());
  });
  const directConversations = filteredConversations.filter((conversation) => conversation.type !== "group");
  const groupConversations = filteredConversations.filter((conversation) => conversation.type === "group");

  const renderConversation = (conversation: ConversationSummary) => (
    <button
      key={conversation.id}
      className={`conversation ${conversation.id === activeConversationId ? "active" : ""}`}
      onClick={() => onSelectConversation(conversation.id)}
    >
      <span className="avatar">{conversation.type === "direct" ? "👤" : "👥"}</span>
      <div className="conversation-content">
        <strong>{conversation.type === "direct" ? conversation.partner?.full_name ?? "Cuộc trò chuyện" : conversation.name ?? "Cuộc trò chuyện"}</strong>
        <small>{conversation.last_message ?? "Bắt đầu trò chuyện"}</small>
      </div>
      {conversation.type === "direct" && <span className="online-dot" />}
    </button>
  );

  return (
    <>
      <aside className="panel conversations">
        <div className="conversation-search">
          <Icon name="search" size={17} />
          <input type="text" placeholder="Tìm cuộc trò chuyện..." value={search} onChange={(event) => setSearch(event.target.value)} />
        </div>

        <Button className="w-full mt-4" onClick={() => setOpen(true)}>
          <Icon name="plus" size={16} />
          Cuộc trò chuyện mới
        </Button>

        <div className="conversation-list">
          {loading && <p className="conversation-title">Đang tải hội thoại...</p>}
          {!loading && errorMessage && <p className="conversation-title">{errorMessage}</p>}
          {!loading && !errorMessage && conversations.length === 0 && <p className="conversation-title">Chưa có hội thoại nào. Hãy mở một cuộc chat mới.</p>}
          {!loading && !errorMessage && conversations.length > 0 && <>
            <section className="conversation-section" aria-labelledby="direct-conversations-title">
              <p id="direct-conversations-title" className="conversation-title">Nhắn riêng <span>{directConversations.length}</span></p>
              {directConversations.length > 0 ? directConversations.map(renderConversation) : <p className="conversation-empty">Chưa có cuộc trò chuyện riêng.</p>}
            </section>

            <section className="conversation-section" aria-labelledby="group-conversations-title">
              <p id="group-conversations-title" className="conversation-title">Nhóm chat <span>{groupConversations.length}</span></p>
              {groupConversations.length > 0 ? groupConversations.map(renderConversation) : <p className="conversation-empty">Chưa có nhóm chat.</p>}
            </section>
          </>}
        </div>
      </aside>

      <NewConversationDialog open={open} onClose={() => setOpen(false)} onCreateConversation={onCreateConversation} />
    </>
  );
}
