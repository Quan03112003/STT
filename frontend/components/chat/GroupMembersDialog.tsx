"use client";

import { useEffect, useMemo, useState } from "react";

import { Icon } from "@/components/ui/Icon";
import { api } from "@/lib/api";
import type { AuthUser } from "@/types/auth";
import type { ConversationMembers, ConversationSummary } from "@/types/chat";

interface Props { conversation: ConversationSummary | null; open: boolean; onClose: () => void; }

export function GroupMembersDialog({ conversation, open, onClose }: Props) {
  const [data, setData] = useState<ConversationMembers | null>(null);
  const [contacts, setContacts] = useState<AuthUser[]>([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !conversation) return;
    let active = true;
    setLoading(true); setErrorMessage(null);
    Promise.all([api.getConversationMembers(conversation.id), api.getContacts()])
      .then(([members, users]) => { if (active) { setData(members); setContacts(users); } })
      .catch((error) => { if (active) setErrorMessage(error instanceof Error ? error.message : "Không thể tải thành viên nhóm"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open, conversation]);

  const availableContacts = useMemo(() => contacts.filter((user) => !data?.members.some((member) => member.id === user.id) && `${user.full_name} ${user.email}`.toLocaleLowerCase().includes(search.toLocaleLowerCase())), [contacts, data, search]);
  async function addMember(userId: string) { if (!conversation) return; try { setData(await api.addConversationMember(conversation.id, userId)); } catch (error) { setErrorMessage(error instanceof Error ? error.message : "Không thể thêm thành viên"); } }
  async function removeMember(userId: string) { if (!conversation) return; try { await api.removeConversationMember(conversation.id, userId); setData((current) => current ? { ...current, members: current.members.filter((member) => member.id !== userId) } : current); } catch (error) { setErrorMessage(error instanceof Error ? error.message : "Không thể xóa thành viên"); } }

  if (!open || !conversation) return null;
  return <div className="dialog-shell" role="presentation"><div className="dialog-overlay" onClick={onClose} /><div className="dialog group-members-dialog" role="dialog" aria-modal="true" aria-labelledby="group-members-title"><div className="dialog-header"><h2 id="group-members-title">Thành viên nhóm</h2><button className="icon-button" type="button" onClick={onClose} aria-label="Đóng"><Icon name="close" /></button></div><div className="dialog-body">{loading && <p className="conversation-title">Đang tải thành viên...</p>}{errorMessage && <p className="conversation-title">{errorMessage}</p>}{data && <><p className="conversation-title">{data.members.length} thành viên</p><div className="user-list">{data.members.map((member) => <div className="user-item member-row" key={member.id}><span className="avatar">{member.full_name.charAt(0)}</span><div><strong>{member.full_name}</strong><small>{member.email}</small></div>{data.can_manage_members && member.id !== data.manager_id && <button className="icon-button member-remove" type="button" onClick={() => void removeMember(member.id)} aria-label={`Xóa ${member.full_name}`}><Icon name="trash" size={17} /></button>}</div>)}</div>{data.can_manage_members && <><h3 className="member-section-title">Thêm thành viên</h3><input className="dialog-search" placeholder="Tìm người dùng..." value={search} onChange={(event) => setSearch(event.target.value)} /><div className="user-list">{availableContacts.map((user) => <div className="user-item member-row" key={user.id}><span className="avatar">{user.full_name.charAt(0)}</span><div><strong>{user.full_name}</strong><small>{user.email}</small></div><button className="icon-button" type="button" onClick={() => void addMember(user.id)} aria-label={`Thêm ${user.full_name}`}><Icon name="user-plus" size={18} /></button></div>)}</div></>}</>}</div></div></div>;
}
