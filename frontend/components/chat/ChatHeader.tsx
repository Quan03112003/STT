"use client";

import type { ConversationSummary } from "@/types/chat";
import { Icon } from "@/components/ui/Icon";

interface Props {
  conversation: ConversationSummary | null;
  onManageMembers: (() => void) | undefined;
}

export function ChatHeader({ conversation, onManageMembers }: Props) {
  const title = conversation?.type === "direct" ? conversation.partner?.full_name ?? "Cuộc trò chuyện" : conversation?.name ?? "Cuộc trò chuyện";

  return (
    <header className="chat-header">
      <div className="chat-header-left">
        <div className="chat-avatar">{conversation?.type === "direct" ? "👤" : "👥"}</div>

        <div className="chat-info">
          <h3>{title}</h3>
          <span>
            <span className="online-dot" />
            {conversation?.type === "direct" ? "Chat riêng • realtime" : "Nhóm • realtime"}
          </span>
        </div>
      </div>
      {conversation?.type === "group" && (
        <button className="icon-button" type="button" onClick={onManageMembers} aria-label="Xem thành viên nhóm">
          <Icon name="users" />
        </button>
      )}
    </header>
  );
}
