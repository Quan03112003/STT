/**
 * Trang dashboard — URL: /dashboard
 *
 * Page chỉ lắp ghép component, KHÔNG viết logic gọi API ở đây.
 * Logic nằm trong hooks/useChat.ts, gọi API nằm trong lib/api.ts.
 */

import { ChatBox } from "@/components/chat/ChatBox";

export default function DashboardPage() {
  return (
    <div className="page">
      <h1>Chat với Agent</h1>
      <ChatBox />
    </div>
  );
}
