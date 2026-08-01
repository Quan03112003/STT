"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import { cx } from "@/lib/utils";
import type { AuthUser } from "@/types/auth";

const userNav: { href: string; label: string; icon: IconName }[] = [
  { href: "/dashboard", label: "Tổng quan", icon: "home" },
  { href: "/dashboard/chat", label: "Nhắn tin", icon: "chat" },
  { href: "/dashboard/summarize", label: "Tóm tắt file", icon: "upload" },
  { href: "/dashboard/plans", label: "Kế hoạch của tôi", icon: "calendar" },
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
  const [user, setUser] = useState<AuthUser | null>(null);
  const nav = role === "admin" ? adminNav : userNav;

  useEffect(() => {
    const raw = localStorage.getItem("auth_user");
    if (!raw) {
      if (process.env.NEXT_PUBLIC_USE_MOCK === "false") router.replace("/login");
      else setUser({ id: "mock", full_name: role === "admin" ? "Quản trị viên" : "Nguyễn Mạnh Thắng", email: role === "admin" ? "admin@p034.vn" : "user@p034.vn", role: role === "admin" ? "ADMIN" : "USER" });
      return;
    }
    try {
      const parsed = JSON.parse(raw) as AuthUser;
      if (role === "admin" && parsed.role !== "ADMIN") { router.replace("/dashboard"); return; }
      setUser(parsed);
    } catch { localStorage.removeItem("auth_user"); router.replace("/login"); }
  }, [role, router]);

  useEffect(() => { setMobileOpen(false); }, [pathname]);

  const initials = useMemo(() => (user?.full_name ?? "User").split(" ").slice(-2).map((part) => part[0]).join("").toUpperCase(), [user]);
  function logout() { localStorage.removeItem("access_token"); localStorage.removeItem("auth_user"); router.replace("/login"); }

  return <div className="app-shell">
    <aside className={cx("sidebar", mobileOpen && "sidebar-open")}>
      <Link className="brand" href={role === "admin" ? "/admin" : "/dashboard"}><span className="brand-mark"><Icon name="sparkles" size={20}/></span><span><b>VinaVoice</b><small>AI workspace</small></span></Link>
      <div className="workspace-chip"><span className="avatar avatar-small">V</span><span><b>Workspace P-034</b><small>{role === "admin" ? "Quản trị viên" : "Cá nhân"}</small></span><Icon name="more" size={17}/></div>
      <nav className="nav-list" aria-label="Điều hướng chính"><span className="nav-caption">KHÔNG GIAN LÀM VIỆC</span>{nav.map((item) => { const active = pathname === item.href || (item.href !== "/dashboard" && item.href !== "/admin" && pathname.startsWith(item.href)); return <Link key={item.href} href={item.href} className={cx("nav-item", active && "nav-item-active")}><Icon name={item.icon} size={19}/><span>{item.label}</span>{active && <span className="active-rail"/>}</Link>; })}</nav>
      <div className="sidebar-bottom"><div className="usage-card"><div className="usage-head"><span>Dung lượng tháng</span><b>68%</b></div><div className="progress"><span style={{ width: "68%" }}/></div><small>6.8 GB / 10 GB</small></div><button className="profile-row" onClick={logout}><span className="avatar">{initials}</span><span><b>{user?.full_name ?? "Đang tải..."}</b><small>{user?.email ?? ""}</small></span><Icon name="logout" size={18}/></button></div>
    </aside>
    {mobileOpen && <button className="sidebar-scrim" aria-label="Đóng menu" onClick={() => setMobileOpen(false)}/>} 
    <main className="main-area"><header className="topbar"><button className="mobile-menu" aria-label="Mở menu" onClick={() => setMobileOpen(true)}>☰</button><div className="search-box"><Icon name="search" size={18}/><input aria-label="Tìm kiếm" placeholder="Tìm kiếm nhanh..."/><kbd>Ctrl K</kbd></div><div className="topbar-actions"><button className="icon-button" aria-label="Thông báo"><Icon name="bell" size={19}/><span className="notification-dot"/></button><span className="live-chip"><span/> Hệ thống ổn định</span></div></header><div className="page-content">{children}</div></main>
  </div>;
}
