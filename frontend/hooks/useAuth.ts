"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { ApiError, api, refreshSession } from "@/lib/api";
import { authStore } from "@/lib/authStore";
import type { AuthUser } from "@/types/auth";

/** Form dùng chung cho cả đăng nhập và đăng ký. */
export interface AuthForm {
  fullName: string;
  email: string;
  password: string;
  confirmPassword: string;
}

/** Backend (`RegisterRequest`) bắt buộc mật khẩu từ 8 ký tự — chặn sớm ở FE cho đỡ mất một vòng request. */
const MIN_PASSWORD_LENGTH = 8;

/** Đọc user hiện tại từ `authStore`; `null` khi chưa đăng nhập. */
export function useCurrentUser(): AuthUser | null {
  return useSyncExternalStore(authStore.subscribe, authStore.getUser, () => null);
}

/**
 * Khôi phục phiên sau khi F5.
 *
 * Access token nằm trong memory nên reload là mất; refresh token thì nằm trong
 * cookie httpOnly nên vẫn còn → gọi `/auth/refresh` một lần lúc mount để lấy
 * access token mới. `ready` bật lên khi đã biết chắc là có đăng nhập hay không.
 */
export function useSession() {
  const user = useCurrentUser();
  const [ready, setReady] = useState(() => authStore.getUser() !== null);

  useEffect(() => {
    if (authStore.getUser()) {
      setReady(true);
      return;
    }
    let cancelled = false;
    refreshSession().finally(() => {
      if (!cancelled) setReady(true);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return { user, ready };
}

export function useAuth() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = useCallback(async (mode: "login" | "register", form: AuthForm): Promise<AuthUser | null> => {
    if (mode === "register") {
      if (form.password.length < MIN_PASSWORD_LENGTH) {
        setError(`Mật khẩu phải có ít nhất ${MIN_PASSWORD_LENGTH} ký tự`);
        return null;
      }
      if (form.password !== form.confirmPassword) {
        setError("Mật khẩu xác nhận không khớp");
        return null;
      }
    }
    setLoading(true);
    setError(null);
    try {
      const data = mode === "login"
        ? await api.login({ email: form.email, password: form.password })
        : await api.register({ full_name: form.fullName, email: form.email, password: form.password });
      authStore.set(data.access_token, data.user);
      return data.user;
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Không thể kết nối máy chủ");
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  /** Rời trang hiện tại sang backend — không có giá trị trả về vì trình duyệt điều hướng đi luôn. */
  const googleLogin = useCallback(() => {
    window.location.href = api.googleLoginUrl();
  }, []);

  return { submit, googleLogin, loading, error };
}

/** Gọi backend thu hồi refresh token rồi xoá state phía client. */
export async function logout() {
  try {
    await api.logout();
  } catch {
    // Backend lỗi/không với tới được thì vẫn phải xoá phiên ở client.
  }
  authStore.clear();
}
