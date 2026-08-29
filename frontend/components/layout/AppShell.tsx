"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { BrandMark } from "@/components/brand/BrandMark";
import { Icon, type IconName } from "@/components/ui/Icon";
import { logout as endSession, useSession } from "@/hooks/useAuth";
import { api, ApiError, USE_MOCK_AUTH } from "@/lib/api";
import type { MeetingInvite } from "@/types/meeting";
import { cx } from "@/lib/utils";

type NavItem = { href: string; label: string; icon: IconName; child?: boolean };

const userNav: NavItem[] = [
  { href: "/dashboard", label: "Tổng quan", icon: "home" },
  { href: "/dashboard/chat", label: "Nhắn tin", icon: "chat" },
  { href: "/dashboard/summarize", label: "Tóm tắt file", icon: "upload" },
  { href: "/dashboard/zoom", label: "Phòng họp", icon: "video" },
  { href: "/dashboard/offline-meeting", label: "Họp offline", icon: "mic", child: true },
];

const adminNav: NavItem[] = [
  { href: "/admin", label: "Dashboard", icon: "home" },
  { href: "/admin/users", label: "Tài khoản", icon: "users" },
  { href: "/admin/files", label: "Quản lý file", icon: "files" },
  { href: "/admin/monitor", label: "AI Monitor", icon: "activity" },
];

const SIDEBAR_STORAGE_KEY = "vinavoice-sidebar-collapsed";

const storageNumberFormatter = new Intl.NumberFormat("vi-VN", {
  maximumFractionDigits: 2,
});

function formatStorageBytes(bytes: number): string {
  if (bytes <= 0) return "0 B";

  const units = ["B", "KB", "MB", "GB", "TB"];
  const unitIndex = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  );
  const value = bytes / 1024 ** unitIndex;

  return `${storageNumberFormatter.format(value)} ${units[unitIndex]}`;
}

export function AppShell({
  role,
  children,
}: {
  role: "user" | "admin";
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();

  const [mobileOpen, setMobileOpen] = useState(false);

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  const [notificationsOpen, setNotificationsOpen] = useState(false);

  const [meetingInvites, setMeetingInvites] = useState<MeetingInvite[]>([]);

  const [storageUsage, setStorageUsage] = useState<{
    bytes: number;
    files: number;
  } | null>(null);

  const [acceptingInviteId, setAcceptingInviteId] = useState<string | null>(
    null,
  );
  const [decliningInviteId, setDecliningInviteId] = useState<string | null>(
    null,
  );

  const { user, ready } = useSession();

  const nav: NavItem[] = role === "admin" ? adminNav : userNav;

  /**
   * Khôi phục trạng thái sidebar sau khi reload/chuyển trang ok.
   */
  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(SIDEBAR_STORAGE_KEY);

      if (saved === "true") {
        setSidebarCollapsed(true);
      }
    } catch {
      // localStorage có thể không khả dụng trong một vài môi trường.
    }
  }, []);

  /**
   * Lưu trạng thái sidebar.
   */
  useEffect(() => {
    try {
      window.localStorage.setItem(
        SIDEBAR_STORAGE_KEY,
        String(sidebarCollapsed),
      );
    } catch {
      // Không ảnh hưởng tới UI nếu localStorage lỗi.
    }
  }, [sidebarCollapsed]);

  /**
   * Chặn truy cập:
   * - Chưa đăng nhập → /login
   * - User thường vào /admin → /dashboard
   */
  useEffect(() => {
    if (!ready || USE_MOCK_AUTH) return;

    if (!user) {
      router.replace("/login");
      return;
    }

    if (role === "admin" && user.role !== "admin") {
      router.replace("/dashboard");
    }
  }, [ready, user, role, router]);

  /**
   * Đóng mobile sidebar sau khi chuyển trang.
   */
  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  /**
   * Poll meeting invites.
   */
  useEffect(() => {
    if (!user || USE_MOCK_AUTH) return;

    let active = true;

    const loadInvites = async () => {
      try {
        const invites = await api.getMeetingInvites();

        if (active) {
          setMeetingInvites(invites);
        }
      } catch {
        // Không làm gián đoạn UI nếu poll thông báo tạm thời thất bại.
      }
    };

    void loadInvites();

    const timer = window.setInterval(() => {
      void loadInvites();
    }, 3_000);

    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [user]);

  /**
   * Dung lượng thật của user, được backend tổng hợp từ các file đã tải lên.
   * Admin không cần chỉ số cá nhân này nên không gọi API và không render thẻ.
   */
  useEffect(() => {
    if (role !== "user" || !user || USE_MOCK_AUTH) {
      setStorageUsage(null);
      return;
    }

    let active = true;

    const loadStorageUsage = async () => {
      try {
        const overview = await api.getDashboardOverview();

        if (active) {
          setStorageUsage({
            bytes: Math.max(0, overview.storage_bytes),
            files: Math.max(0, overview.total_files),
          });
        }
      } catch {
        if (active) {
          setStorageUsage(null);
        }
      }
    };

    void loadStorageUsage();

    return () => {
      active = false;
    };
  }, [role, user]);

  const initials = useMemo(() => {
    return (user?.full_name ?? "User")
      .split(" ")
      .slice(-2)
      .map((part) => part[0])
      .join("")
      .toUpperCase();
  }, [user]);

  async function logout() {
    await endSession();
    router.replace("/login");
  }

  async function acceptMeetingInvite(invite: MeetingInvite) {
    setAcceptingInviteId(invite.id);

    try {
      const meeting = await api.acceptMeetingInvite(invite.id);

      setMeetingInvites((items) =>
        items.filter((item) => item.id !== invite.id),
      );

      setNotificationsOpen(false);

      router.push(
        `/dashboard/zoom?join=${encodeURIComponent(
          meeting.room_name,
        )}&invite=${encodeURIComponent(invite.id)}`,
      );
    } catch (error) {
      if (error instanceof ApiError) {
        window.alert(error.message);
      }
    } finally {
      setAcceptingInviteId(null);
    }
  }

  async function declineMeetingInvite(invite: MeetingInvite) {
    setDecliningInviteId(invite.id);
    try {
      await api.declineMeetingInvite(invite.id);
      setMeetingInvites((items) =>
        items.filter((item) => item.id !== invite.id),
      );
    } catch (error) {
      window.alert(
        error instanceof ApiError
          ? error.message
          : "Không thể từ chối lời mời lúc này.",
      );
    } finally {
      setDecliningInviteId(null);
    }
  }

  function toggleSidebar() {
    setSidebarCollapsed((current) => !current);
  }

  return (
    <div
      className={cx(
        "app-shell",
        sidebarCollapsed && "app-shell-sidebar-collapsed",
      )}
    >
      <aside
        className={cx(
          "sidebar",
          mobileOpen && "sidebar-open",
          sidebarCollapsed && "sidebar-collapsed",
        )}
      >
        {/* =========================
            BRAND
        ========================== */}
        <div className="sidebar-brand-row">
          <Link
            className="brand"
            href={role === "admin" ? "/admin" : "/dashboard"}
            title={sidebarCollapsed ? "VinaVoice — HTQT" : undefined}
          >
            <span className="brand-mark">
              <BrandMark size={22} />
            </span>

            <span className="brand-copy">
              <b>VinaVoice</b>
              <small>Hùng · Tiến · Quân · Thắng</small>
            </span>
          </Link>

          <button
            type="button"
            className="sidebar-collapse-button"
            aria-label={
              sidebarCollapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"
            }
            title={
              sidebarCollapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"
            }
            onClick={toggleSidebar}
          >
            <span className="sidebar-collapse-chevron">
              {sidebarCollapsed ? "›" : "‹"}
            </span>
          </button>
        </div>

        {/* =========================
            WORKSPACE
        ========================== */}
        <div
          className="workspace-chip"
          title={sidebarCollapsed ? "Workspace P-034" : undefined}
        >
          <span className="avatar avatar-small">V</span>

          <span className="workspace-copy">
            <b>Workspace P-034</b>

            <small>
              {role === "admin" ? "Quản trị viên" : "Cá nhân"}
            </small>
          </span>

          <span className="workspace-more">
            <Icon name="more" size={17} />
          </span>
        </div>

        {/* =========================
            NAVIGATION
        ========================== */}
        <nav className="nav-list" aria-label="Điều hướng chính">
          <span className="nav-caption">KHÔNG GIAN LÀM VIỆC</span>

          {nav.map((item) => {
            const active =
              pathname === item.href ||
              (item.href !== "/dashboard" &&
                item.href !== "/admin" &&
                pathname.startsWith(item.href));

            return (
              <Link
                key={item.href}
                href={item.href}
                className={cx(
                  "nav-item",
                  item.child && "nav-item-child",
                  `nav-ico-${item.icon}`,
                  active && "nav-item-active",
                )}
                title={sidebarCollapsed ? item.label : undefined}
              >
                <span className="nav-item-icon">
                  <Icon name={item.icon} size={19} />
                </span>

                <span className="nav-item-label">
                  {item.label}
                </span>

                {active && <span className="active-rail" />}
              </Link>
            );
          })}
        </nav>

        {/* =========================
            BOTTOM AREA
        ========================== */}
        <div className="sidebar-bottom">
          {role === "user" && (
            <div className="usage-card" aria-label="Thông tin dung lượng đã dùng">
              <span className="usage-card-glow" aria-hidden="true" />

              <div className="usage-card-title">
                <span className="usage-card-icon">
                  <Icon name="storage" size={17} />
                </span>
                <span>
                  <small>KHO LƯU TRỮ</small>
                  <b>Dung lượng đã dùng</b>
                </span>
              </div>

              <strong className="usage-card-value">
                {storageUsage === null
                  ? "Đang đồng bộ..."
                  : formatStorageBytes(storageUsage.bytes)}
              </strong>

              <div className="usage-card-meta">
                <span>
                  {storageUsage === null
                    ? "Đang lấy dữ liệu tài khoản"
                    : `${storageUsage.files.toLocaleString("vi-VN")} tệp đã tải lên`}
                </span>
                <span className="usage-card-live">
                  <i aria-hidden="true" /> Trực tiếp
                </span>
              </div>
            </div>
          )}

          <button
            className="profile-row"
            onClick={logout}
            title={sidebarCollapsed ? "Đăng xuất" : undefined}
          >
            <span className="avatar">{initials}</span>

            <span className="profile-copy">
              <b>{user?.full_name ?? "Đang tải..."}</b>
              <small>{user?.email ?? ""}</small>
            </span>

            <span className="profile-logout-icon">
              <Icon name="logout" size={18} />
            </span>
          </button>
        </div>
      </aside>

      {/* =========================
          MOBILE SCRIM
      ========================== */}
      {mobileOpen && (
        <button
          className="sidebar-scrim"
          aria-label="Đóng menu"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* =========================
          MAIN AREA
      ========================== */}
      <main className="main-area">
        <header className="topbar">
          <button
            className="mobile-menu"
            aria-label="Mở menu"
            onClick={() => setMobileOpen(true)}
          >
            ☰
          </button>

          <div className="search-box">
            <Icon name="search" size={18} />

            <input
              aria-label="Tìm kiếm"
              placeholder="Tìm kiếm nhanh..."
            />

            <kbd>Ctrl K</kbd>
          </div>

          <div className="topbar-actions">
            <div className="notification-menu">
              <button
                className="icon-button"
                type="button"
                aria-label="Thông báo"
                aria-expanded={notificationsOpen}
                onClick={() =>
                  setNotificationsOpen((open) => !open)
                }
              >
                <Icon name="bell" size={19} />

                {meetingInvites.length > 0 && (
                  <span className="notification-dot" />
                )}
              </button>

              {notificationsOpen && (
                <section
                  className="notification-popup"
                  aria-label="Lời mời họp"
                >
                  <header>
                    <b>Thông báo</b>

                    <span>
                      {meetingInvites.length || "Không có"}
                    </span>
                  </header>

                  {meetingInvites.length === 0 ? (
                    <p>Chưa có lời mời họp mới.</p>
                  ) : (
                    <div>
                      {meetingInvites.map((invite) => (
                        <article key={invite.id}>
                          <div className="notification-invite-copy">
                            <b>{invite.invited_by_name} mời bạn vào cuộc họp</b>

                            <small>
                              {invite.meeting_title} · {invite.room_name}
                            </small>
                          </div>

                          <div className="notification-actions">
                            <button
                              type="button"
                              className="notification-decline"
                              disabled={
                                acceptingInviteId === invite.id ||
                                decliningInviteId === invite.id
                              }
                              onClick={() => void declineMeetingInvite(invite)}
                            >Từ chối</button>
                            <button
                              type="button"
                              disabled={
                                acceptingInviteId === invite.id ||
                                decliningInviteId === invite.id
                              }
                              onClick={() =>
                                void acceptMeetingInvite(invite)
                              }
                            >
                              {acceptingInviteId === invite.id
                                ? "Đang vào..."
                                : "Đồng ý"}
                            </button>
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </section>
              )}
            </div>

            <span className="live-chip">
              <span />
              Hệ thống ổn định
            </span>
          </div>
        </header>

        <div className="page-content">
          {children}
        </div>
      </main>
    </div>
  );
}
