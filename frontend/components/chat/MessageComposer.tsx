"use client";

import { useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";

interface Props {
  onSendMessage: (content: string) => Promise<void>;
  disabled: boolean;
}

export function MessageComposer({ onSendMessage, disabled }: Props) {
  const [message, setMessage] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const submittingRef = useRef(false);

  async function submit() {
    const trimmed = message.trim();
    if (!trimmed || submittingRef.current) return;

    submittingRef.current = true;
    setIsSubmitting(true);

    try {
      await onSendMessage(trimmed);
      setMessage("");
    } finally {
      submittingRef.current = false;
      setIsSubmitting(false);
    }
  }

  return (
    <div className="message-composer">
      <div className="composer-actions">
        <button className="icon-button" title="Emoji">😊</button>
        <button className="icon-button" title="Đính kèm"><Icon name="plus" size={18} /></button>
        <button className="icon-button" title="Ghi âm"><Icon name="mic" size={18} /></button>
      </div>

      <div className="composer-input">
        <input
          value={message}
          disabled={isSubmitting || disabled}
          onChange={(event) => setMessage(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void submit();
            }
          }}
          placeholder="Nhập tin nhắn..."
        />
      </div>

      <div className="composer-right">
        <button className="icon-button" title="AI Assistant"><Icon name="sparkles" size={18} /></button>
        <Button disabled={disabled || isSubmitting || !message.trim()} onClick={() => void submit()}>
          <Icon name="send" size={18} />
        </Button>
      </div>
    </div>
  );
}