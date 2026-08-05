"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { api } from "@/lib/api";
import type { AuthUser } from "@/types/auth";
import type { CreateConversationPayload } from "@/types/chat";

interface Props {
  open: boolean;
  onClose: () => void;
  onCreateConversation: (payload: CreateConversationPayload) => Promise<void>;
}

type View = "menu" | "private" | "group";

export function NewConversationDialog({
  open,
  onClose,
  onCreateConversation,
}: Props) {
  const [view, setView] = useState<View>("menu");
  const [search, setSearch] = useState("");
  const [contacts, setContacts] = useState<AuthUser[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [selectedMemberIds, setSelectedMemberIds] = useState<string[]>([]);
  const [groupName, setGroupName] = useState("");

  function close() {
    setView("menu");
    setSearch("");
    setErrorMessage(null);
    setSelectedMemberIds([]);
    setGroupName("");
    onClose();
  }

  useEffect(() => {
    if (!open) return;

    let active = true;
    const loadContacts = async () => {
      setLoading(true);
      setErrorMessage(null);
      try {
        const data = await api.getContacts(search);
        if (active) {
          setContacts(data);
          setErrorMessage(null);
        }
      } catch (error) {
        if (active) {
          setContacts([]);
          setErrorMessage(error instanceof Error ? error.message : "Không thể tải danh sách người dùng");
        }
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    };

    void loadContacts();
    return () => {
      active = false;
    };
  }, [open, search]);

  async function startConversation(participantId: string) {
    try {
      await onCreateConversation({ participant_id: participantId });
      close();
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "Không thể mở cuộc trò chuyện");
    }
  }

  const toggleMember = (userId: string) => {
    setSelectedMemberIds((current) =>
      current.includes(userId) ? current.filter((id) => id !== userId) : [...current, userId]
    );
  };

  async function createGroupConversation() {
    if (selectedMemberIds.length < 2) {
      setErrorMessage("Chọn ít nhất 2 người để tạo nhóm chat.");
      return;
    }

    try {
      await onCreateConversation({ member_ids: selectedMemberIds, name: groupName.trim() || undefined });
      close();
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "Không thể tạo nhóm trò chuyện");
    }
  }

  const selectedMembers = contacts.filter((user) => selectedMemberIds.includes(user.id));

  if (!open) return null;

  return (
    <div className="dialog-shell" role="presentation">
      <div
        className="dialog-overlay"
        onClick={close}
      />

      <div
        className="dialog conversation-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="new-conversation-title"
      >

        {/* Header */}

        <div className="dialog-header">

          {view !== "menu" && (
            <button
              className="icon-button"
              onClick={() =>
                setView("menu")
              }
            >
              <Icon name="arrow-left" />
            </button>
          )}

          <h2 id="new-conversation-title">

            {view === "menu" &&
              "Cuộc trò chuyện mới"}

            {view === "private" &&
              "Nhắn tin riêng"}

            {view === "group" &&
              "Nhắn tin nhóm"}

          </h2>

          <button
            className="icon-button"
            onClick={close}
          >
            <Icon name="close" />
          </button>

        </div>

        {/* BODY */}

        <div className="dialog-body">

          {view === "menu" && (

            <>
              <button
                className="conversation-option"
                onClick={() =>
                  setView("private")
                }
              >

                <span className="option-icon">
                  👤
                </span>

                <div>

                  <strong>
                    Nhắn tin riêng
                  </strong>

                  <small>
                    Trò chuyện với một người.
                  </small>

                </div>

                <Icon
                  name="arrow"
                  size={16}
                />

              </button>

              <button
                className="conversation-option"
                onClick={() =>
                  setView("group")
                }
              >

                <span className="option-icon">
                  👥
                </span>

                <div>

                  <strong>
                    Nhắn tin nhóm
                  </strong>

                  <small>
                    Tạo nhóm chat hoặc vào nhóm đã có.
                  </small>

                </div>

                <Icon
                  name="arrow"
                  size={16}
                />

              </button>
            </>
          )}

          {view === "private" && (

            <>
              <input
                className="dialog-search"
                placeholder="Tìm người dùng..."
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />

              <div className="user-list">
                {loading && <p className="conversation-title">Đang tải danh sách người dùng...</p>}

                {!loading && contacts.map((user) => (
                  <button
                    key={user.id}
                    className="user-item"
                    onClick={() => void startConversation(user.id)}
                  >
                    <span className="avatar">{user.full_name.charAt(0)}</span>

                    <div>
                      <strong>{user.full_name}</strong>
                      <small>{user.email}</small>
                    </div>
                  </button>
                ))}

                {!loading && !errorMessage && contacts.length === 0 && <p className="conversation-title">Không có người dùng phù hợp.</p>}
                {errorMessage && <p className="conversation-title">{errorMessage}</p>}
              </div>
            </>
          )}

          {view === "group" && (
            <>
              <input
                className="dialog-search"
                placeholder="Tìm người dùng..."
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />

              <div className="dialog-row">
                <label htmlFor="group-name">Tên nhóm (tùy chọn)</label>
                <input
                  id="group-name"
                  className="dialog-input"
                  placeholder="Ví dụ: Nhóm dự án A"
                  value={groupName}
                  onChange={(event) => setGroupName(event.target.value)}
                />
              </div>

              <div className="conversation-meta">
                <p>{selectedMemberIds.length} thành viên đã chọn</p>
                {selectedMembers.length > 0 && (
                  <div className="tag-list">
                    {selectedMembers.map((user) => (
                      <span key={user.id} className="tag">
                        {user.full_name}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="user-list">
                {loading && <p className="conversation-title">Đang tải danh sách người dùng...</p>}

                {!loading && contacts.map((user) => {
                  const selected = selectedMemberIds.includes(user.id);
                  return (
                    <button
                      key={user.id}
                      type="button"
                      className={`user-item ${selected ? "selected" : ""}`}
                      onClick={() => toggleMember(user.id)}
                    >
                      <span className="avatar">{user.full_name.charAt(0)}</span>
                      <div>
                        <strong>{user.full_name}</strong>
                        <small>{user.email}</small>
                      </div>
                      <span className="user-item-indicator">{selected ? "✓" : "+"}</span>
                    </button>
                  );
                })}

                {!loading && !errorMessage && contacts.length === 0 && <p className="conversation-title">Không có người dùng phù hợp.</p>}
                {errorMessage && <p className="conversation-title">{errorMessage}</p>}
              </div>

              <div className="dialog-actions">
                <Button className="mr-2" onClick={() => setView("menu")}>Quay lại</Button>
                <Button onClick={createGroupConversation} disabled={selectedMemberIds.length < 2}>
                  Tạo nhóm
                </Button>
              </div>
            </>
          )}


        </div>

      </div>
    </div>
  );
}