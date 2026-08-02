"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { refreshSession } from "@/lib/api";
import { authStore } from "@/lib/authStore";

/**
 * Điểm hạ cánh sau khi đăng nhập Google.
 *
 * Backend đã set refresh cookie rồi mới redirect về đây, và cố tình KHÔNG đính
 * access token vào URL (tránh lọt vào lịch sử trình duyệt / log server). Việc của
 * trang này chỉ là đổi cookie đó lấy access token rồi đưa người dùng vào đúng khu vực.
 */
export default function GoogleCallbackPage() {
  const router = useRouter();

  useEffect(() => {
    refreshSession().then((ok) => {
      if (!ok) {
        router.replace("/login");
        return;
      }
      router.replace(authStore.getUser()?.role === "admin" ? "/admin" : "/dashboard");
    });
  }, [router]);

  return <main className="auth-callback"><p>Đang hoàn tất đăng nhập...</p></main>;
}
