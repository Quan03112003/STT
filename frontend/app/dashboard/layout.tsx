/**
 * Layout riêng cho khu vực /dashboard — lồng bên trong app/layout.tsx.
 *
 * Mọi page trong app/dashboard/** đều được bọc bởi file này (sidebar giữ nguyên
 * khi chuyển trang, không bị render lại).
 */

import Link from "next/link";

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="dashboard">
      <aside className="dashboard-sidebar">
        <Link href="/dashboard">Chat</Link>
        {/* Thêm mục mới ở đây khi tạo app/dashboard/<tên>/page.tsx */}
      </aside>
      <div className="dashboard-content">{children}</div>
    </div>
  );
}
