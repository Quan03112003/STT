"use client";

import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { AdminUser, AdminUserActivity } from "@/types/admin";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { Modal } from "@/components/ui/Modal";
import { StatusBadge } from "@/components/ui/StatusBadge";

// `as AdminUser["role"]` chứ không phải `as const`: select cho đổi sang ADMIN nên kiểu phải là cả union.
const emptyForm = { fullName: "", email: "", password: "", role: "USER" as AdminUser["role"] };

function formatBytes(value: number): string {
  if (value <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return `${(value / 1024 ** index).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} ${units[index]}`;
}

export function UserManagement() {
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [query, setQuery] = useState("");
  const [role, setRole] = useState("ALL");
  const [loading, setLoading] = useState(true);
  const [modalOpen, setModalOpen] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [selectedUser, setSelectedUser] = useState<AdminUser | null>(null);
  const [activity, setActivity] = useState<AdminUserActivity | null>(null);
  const [activityLoading, setActivityLoading] = useState(false);
  const [activityError, setActivityError] = useState("");

  useEffect(() => {
    api.getUsers()
      .then(setUsers)
      .catch((error) => {
        setMessage(error instanceof ApiError ? error.message : "Không tải được danh sách tài khoản.");
      })
      .finally(() => setLoading(false));
  }, []);

  const filtered = useMemo(() => users.filter((user) => {
    const matchesText = `${user.fullName} ${user.email} ${user.id}`.toLowerCase().includes(query.toLowerCase());
    return matchesText && (role === "ALL" || user.role === role);
  }), [users, query, role]);

  async function createUser(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    try {
      const created = await api.createUser(form);
      setUsers((current) => [created, ...current]);
      setModalOpen(false);
      setForm(emptyForm);
      setMessage("Đã tạo tài khoản mới.");
    } finally { setSaving(false); }
  }

  async function toggleStatus(user: AdminUser) {
    const next = user.status === "ACTIVE" ? "BLOCKED" : "ACTIVE";
    await api.updateUserStatus(user.id, next);
    setUsers((current) => current.map((item) => item.id === user.id ? { ...item, status: next } : item));
  }

  async function removeUser(user: AdminUser) {
    if (!window.confirm(`Xóa tài khoản ${user.email}?`)) return;
    await api.deleteUser(user.id);
    setUsers((current) => current.filter((item) => item.id !== user.id));
  }

  async function openUserActivity(user: AdminUser) {
    setSelectedUser(user);
    setActivity(null);
    setActivityError("");
    setActivityLoading(true);
    try {
      setActivity(await api.getUserActivity(user.id));
    } catch (error) {
      setActivityError(
        error instanceof ApiError
          ? error.message
          : "Không tải được thống kê hoạt động của tài khoản.",
      );
    } finally {
      setActivityLoading(false);
    }
  }

  return <div>
    <section className="page-heading">
      <div><span className="eyebrow">ACCOUNT MANAGEMENT</span><h1>Quản lý tài khoản</h1><p>Thêm, khóa và xóa tài khoản người dùng trong hệ thống.</p></div>
      <Button onClick={() => setModalOpen(true)}><Icon name="plus" size={17}/>Thêm tài khoản</Button>
    </section>
    {message && <div className="toast-success">{message}<button onClick={() => setMessage("")}>×</button></div>}
    <section className="panel table-panel">
      <div className="table-toolbar">
        <div className="search-box wide"><Icon name="search" size={17}/><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Tìm tên, email hoặc mã tài khoản..."/></div>
        <select value={role} onChange={(e) => setRole(e.target.value)}><option value="ALL">Tất cả vai trò</option><option value="ADMIN">Admin</option><option value="USER">User</option></select>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Người dùng</th><th>Mã</th><th>Vai trò</th><th>Số file</th><th>Ngày tạo</th><th>Trạng thái</th><th>Thao tác</th></tr></thead><tbody>
        {loading && <tr><td colSpan={7} className="empty-cell">Đang tải dữ liệu...</td></tr>}
        {!loading && filtered.length === 0 && <tr><td colSpan={7} className="empty-cell">Không tìm thấy tài khoản phù hợp.</td></tr>}
        {filtered.map((user) => (
          <tr
            className="clickable-user-row"
            key={user.id}
            tabIndex={0}
            onClick={() => void openUserActivity(user)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                void openUserActivity(user);
              }
            }}
          >
            <td><div className="user-cell"><span className="avatar">{user.fullName.split(" ").slice(-2).map((x) => x[0]).join("")}</span><span><b>{user.fullName}</b><small>{user.email}</small></span></div></td>
            <td><code>{user.id}</code></td>
            <td><span className={`role-badge ${user.role === "ADMIN" ? "admin-role" : ""}`}>{user.role}</span></td>
            <td>{user.fileCount}</td>
            <td>{user.createdAt}</td>
            <td><StatusBadge status={user.status === "ACTIVE" ? "success" : "neutral"} label={user.status === "ACTIVE" ? "Hoạt động" : "Đã khóa"}/></td>
            <td><div className="row-actions"><button title={user.status === "ACTIVE" ? "Khóa" : "Mở khóa"} onClick={(event) => { event.stopPropagation(); void toggleStatus(user); }}><Icon name={user.status === "ACTIVE" ? "stop" : "retry"} size={16}/></button><button title="Xóa" onClick={(event) => { event.stopPropagation(); void removeUser(user); }}><Icon name="trash" size={16}/></button></div></td>
          </tr>
        ))}
      </tbody></table></div>
      <div className="pagination"><small>Hiển thị {filtered.length} / {users.length} tài khoản</small></div>
    </section>

    <Modal open={modalOpen} title="Thêm tài khoản" onClose={() => setModalOpen(false)}>
      <form className="modal-form" onSubmit={createUser}>
        <label>Họ và tên<input required value={form.fullName} onChange={(e) => setForm({ ...form, fullName: e.target.value })} placeholder="Nguyễn Văn A"/></label>
        <label>Email<input required type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} placeholder="user@example.com"/></label>
        <label>Mật khẩu<input required minLength={6} type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })}/></label>
        <label>Vai trò<select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as "ADMIN" | "USER" })}><option value="USER">Người dùng</option><option value="ADMIN">Quản trị viên</option></select></label>
        <div className="modal-actions"><Button type="button" variant="secondary" onClick={() => setModalOpen(false)}>Hủy</Button><Button disabled={saving}>{saving ? "Đang tạo..." : "Tạo tài khoản"}</Button></div>
      </form>
    </Modal>

    <Modal
      open={selectedUser !== null}
      title={`Hoạt động · ${selectedUser?.fullName ?? "Tài khoản"}`}
      onClose={() => setSelectedUser(null)}
    >
      {activityLoading && <div className="user-activity-loading">Đang tổng hợp dữ liệu...</div>}
      {activityError && <div className="error-box">{activityError}</div>}
      {activity && (
        <div className="admin-user-activity">
          <div className="user-activity-identity">
            <span className="avatar">{activity.fullName.split(" ").slice(-2).map((part) => part[0]).join("")}</span>
            <div><b>{activity.fullName}</b><small>{activity.email}</small></div>
            <small>Lần hoạt động gần nhất: {activity.lastActiveAt ? new Date(activity.lastActiveAt).toLocaleString("vi-VN") : "Chưa có"}</small>
          </div>

          <div className="user-activity-stats">
            <article><small>Tệp đã tải</small><b>{activity.totalFiles.toLocaleString("vi-VN")}</b><span>{formatBytes(activity.totalStorageBytes)}</span></article>
            <article><small>Cuộc họp</small><b>{activity.totalMeetings.toLocaleString("vi-VN")}</b><span>{activity.meetingsHosted} chủ trì · {activity.meetingsJoined} tham gia</span></article>
            <article><small>Lượt gọi agent</small><b>{activity.totalAgentCalls.toLocaleString("vi-VN")}</b><span>{activity.agentUsage.length} agent đã dùng</span></article>
            <article><small>Token tiêu tốn</small><b>{activity.totalTokens.toLocaleString("vi-VN")}</b><span>{activity.totalInputTokens.toLocaleString("vi-VN")} input · {activity.totalOutputTokens.toLocaleString("vi-VN")} output</span></article>
          </div>

          <section className="user-agent-usage">
            <div className="panel-head"><div><span className="eyebrow">AGENT USAGE</span><h3>Chi tiết theo agent</h3></div></div>
            {activity.agentUsage.length === 0 ? (
              <p className="user-agent-empty">Chưa có lịch sử agent cho tài khoản này. Các lượt gọi mới sau migration sẽ tự động xuất hiện tại đây.</p>
            ) : (
              <div className="table-scroll"><table><thead><tr><th>Agent</th><th>Lượt gọi</th><th>Lỗi</th><th>Input token</th><th>Output token</th><th>Tổng token</th><th>Dùng gần nhất</th></tr></thead><tbody>
                {activity.agentUsage.map((agent) => <tr key={agent.key}><td><b>{agent.label}</b><small className="agent-key">{agent.key}</small></td><td>{agent.callCount.toLocaleString("vi-VN")}</td><td className={agent.failedCount ? "error-text" : ""}>{agent.failedCount.toLocaleString("vi-VN")}</td><td>{agent.inputTokens.toLocaleString("vi-VN")}</td><td>{agent.outputTokens.toLocaleString("vi-VN")}</td><td><b>{agent.totalTokens.toLocaleString("vi-VN")}</b></td><td>{agent.lastUsedAt ? new Date(agent.lastUsedAt).toLocaleString("vi-VN") : "—"}</td></tr>)}
              </tbody></table></div>
            )}
          </section>
        </div>
      )}
    </Modal>
  </div>;
}
