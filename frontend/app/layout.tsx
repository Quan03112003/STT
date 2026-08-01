/**
 * Root layout — bố cục chung toàn ứng dụng (Header, Footer).
 *
 * BẮT BUỘC phải có trong app/ và phải render <html> + <body>.
 * Mọi page đều được bọc bên trong `children` của file này.
 */

import type { Metadata } from "next";
import Link from "next/link";

import "./globals.css";

export const metadata: Metadata = {
  title: "P-034 AI Agent",
  description: "AI Agent xây dựng với LangGraph + FastAPI",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="vi">
      <body>
        <header className="site-header">
          <Link href="/" className="logo">
            P-034
          </Link>
          <nav>
            <Link href="/dashboard">Dashboard</Link>
            <Link href="/login">Đăng nhập</Link>
          </nav>
        </header>

        <main className="site-main">{children}</main>

        <footer className="site-footer">© 2026 P-034 — AI20K Build Phase</footer>
      </body>
    </html>
  );
}
