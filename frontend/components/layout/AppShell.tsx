"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import { logout as endSession, useSession } from "@/hooks/useAuth";
import { api, ApiError, USE_MOCK_AUTH } from "@/lib/api";
import type { MeetingInvite } from "@/types/meeting";
import { cx } from "@/lib/utils";

const userNav: { href: string; label: string; icon: IconName }[] = [
  { href: "/dashboard", label: "Tổng quan", icon: "home" },
  { href: "/dashboard/chat", label: "Nhắn tin", icon: "chat" },
  { href: "/dashboard/summarize", label: "Tóm tắt file", icon: "upload" },
  { href: "/dashboard/plans", label: "Kế hoạch của tôi", icon: "calendar" },
  { href: "/dashboard/zoom", label: "Phòng họp", icon: "video" },
];
const adminNav: { href: string; label: string; icon: IconName }[] = [
  { href: "/admin", label: "Dashboard", icon: "home" },
  { href: "/admin/users", label: "Tài khoản", icon: "users" },
  { href: "/admin/files", label: "Quản lý file", icon: "files" },
  { href: "/admin/monitor", label: "AI Monitor", icon: "activity" },
];

export function AppShell({ role, children }: { role: "user" | "admin"; children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [meetingInvites, setMeetingInvites] = useState<MeetingInvite[]>([]);
  const [acceptingInviteId, setAcceptingInviteId] = useState<string | null>(null);
  const { user, ready } = useSession();
  const nav = role === "admin" ? adminNav : userNav;

  // Chặn truy cập: chưa đăng nhập → /login; user thường mà vào /admin → trả về /dashboard.
  useEffect(() => {
    if (!ready || USE_MOCK_AUTH) return;
    if (!user) { router.replace("/login"); return; }
    if (role === "admin" && user.role !== "admin") router.replace("/dashboard");
  }, [ready, user, role, router]);

  useEffect(() => { setMobileOpen(false); }, [pathname]);

  useEffect(() => {
    if (!user || USE_MOCK_AUTH) return;
    let active = true;
    const loadInvites = async () => {
      try {
        const invites = await api.getMeetingInvites();
        if (active) setMeetingInvites(invites);
      } catch {
        // Không làm gián đoạn UI nếu request poll thông báo tạm thời thất bại.
      }
    };
    void loadInvites();
    const timer = window.setInterval(() => void loadInvites(), 10_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [user]);

  const initials = useMemo(() => (user?.full_name ?? "User").split(" ").slice(-2).map((part) => part[0]).join("").toUpperCase(), [user]);
  async function logout() { await endSession(); router.replace("/login"); }
  async function acceptMeetingInvite(invite: MeetingInvite) {
    setAcceptingInviteId(invite.id);
    try {
      const meeting = await api.acceptMeetingInvite(invite.id);
      setMeetingInvites((items) => items.filter((item) => item.id !== invite.id));
      setNotificationsOpen(false);
      router.push(`/dashboard/zoom?join=${encodeURIComponent(meeting.room_name)}&invite=1`);
    } catch (error) {
      if (error instanceof ApiError) window.alert(error.message);
    } finally {
      setAcceptingInviteId(null);
    }
  }

  return <div className="app-shell">
    <aside className={cx("sidebar", mobileOpen && "sidebar-open")}>
      <Link className="brand" href={role === "admin" ? "/admin" : "/dashboard"}><span className="brand-mark"><Icon name="sparkles" size={20}/></span><span><b>VinaVoice</b><small>AI workspace</small></span></Link>
      <div className="workspace-chip"><span className="avatar avatar-small">V</span><span><b>Workspace P-034</b><small>{role === "admin" ? "Quản trị viên" : "Cá nhân"}</small></span><Icon name="more" size={17}/></div>
      <nav className="nav-list" aria-label="Điều hướng chính"><span className="nav-caption">KHÔNG GIAN LÀM VIỆC</span>{nav.map((item) => { const active = pathname === item.href || (item.href !== "/dashboard" && item.href !== "/admin" && pathname.startsWith(item.href)); return <Link key={item.href} href={item.href} className={cx("nav-item", active && "nav-item-active")}><Icon name={item.icon} size={19}/><span>{item.label}</span>{active && <span className="active-rail"/>}</Link>; })}</nav>
      <div className="sidebar-bottom"><div className="usage-card"><div className="usage-head"><span>Dung lượng tháng</span><b>68%</b></div><div className="progress"><span style={{ width: "68%" }}/></div><small>6.8 GB / 10 GB</small></div><button className="profile-row" onClick={logout}><span className="avatar">{initials}</span><span><b>{user?.full_name ?? "Đang tải..."}</b><small>{user?.email ?? ""}</small></span><Icon name="logout" size={18}/></button></div>
    </aside>
    {mobileOpen && <button className="sidebar-scrim" aria-label="Đóng menu" onClick={() => setMobileOpen(false)}/>} 
    <main className="main-area"><header className="topbar"><button className="mobile-menu" aria-label="Mở menu" onClick={() => setMobileOpen(true)}>☰</button><div className="search-box"><Icon name="search" size={18}/><input aria-label="Tìm kiếm" placeholder="Tìm kiếm nhanh..."/><kbd>Ctrl K</kbd></div><div className="topbar-actions"><div className="notification-menu"><button className="icon-button" type="button" aria-label="Thông báo" aria-expanded={notificationsOpen} onClick={() => setNotificationsOpen((open) => !open)}><Icon name="bell" size={19}/>{meetingInvites.length > 0 && <span className="notification-dot"/>}</button>{notificationsOpen && <section className="notification-popup" aria-label="Lời mời họp"><header><b>Thông báo</b><span>{meetingInvites.length || "Không có"}</span></header>{meetingInvites.length === 0 ? <p>Chưa có lời mời họp mới.</p> : <div>{meetingInvites.map((invite) => <article key={invite.id}><div><b>{invite.meeting_title}</b><small>{invite.invited_by_name} mời bạn · {invite.room_name}</small></div><button type="button" disabled={acceptingInviteId === invite.id} onClick={() => void acceptMeetingInvite(invite)}>{acceptingInviteId === invite.id ? "Đang vào..." : "Tham gia"}</button></article>)}</div>}</section>}</div><span className="live-chip"><span/> Hệ thống ổn định</span></div></header><div className="page-content">{children}</div></main>
  </div>;
}
