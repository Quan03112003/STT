import type { Metadata } from "next";
import "./globals.css";
import "./theme-3d.css";

export const metadata: Metadata = {
  title: "VinaVoice — AI Workspace",
  description: "Không gian làm việc AI cho âm thanh, hội thoại và kế hoạch.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    // suppressHydrationWarning: extension trình duyệt (Grammarly, Dark Reader…) hay
    // gắn attribute vào <html>/<body> trước khi React hydrate → lệch attribute, không phải bug app.
    <html lang="vi" suppressHydrationWarning>
      <body suppressHydrationWarning>{children}</body>
    </html>
  );
}
