import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "VinaVoice — AI Workspace",
  description: "Không gian làm việc AI cho âm thanh, hội thoại và kế hoạch.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="vi">
      <body>{children}</body>
    </html>
  );
}
