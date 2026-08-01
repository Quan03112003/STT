/**
 * Trang chủ — URL: /
 *
 * Đây là Server Component (mặc định): chạy trên server, không dùng được
 * useState/onClick. Cần tương tác → tách ra component riêng có "use client"
 * (xem components/chat/ChatBox.tsx).
 */

import Link from "next/link";

export default function HomePage() {
  return (
    <div className="page">
      <h1>P-034 AI Agent</h1>
      <p className="muted">Trợ lý AI xây dựng bằng LangGraph + FastAPI.</p>
      <Link className="btn btn-primary" href="/dashboard">
        Bắt đầu chat
      </Link>
    </div>
  );
}
