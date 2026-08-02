"use client";

import { useState } from "react";
import { ApiError, api } from "@/lib/api";
import type { AuthUser } from "@/types/auth";

function persist(accessToken: string, user: AuthUser) {
  localStorage.setItem("access_token", accessToken);
  localStorage.setItem("auth_user", JSON.stringify(user));
}

export function useAuth() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(mode: "login" | "register", form: { fullName: string; email: string; password: string; confirmPassword: string }): Promise<AuthUser | null> {
    if (mode === "register" && form.password !== form.confirmPassword) { setError("Mật khẩu xác nhận không khớp"); return null; }
    setLoading(true); setError(null);
    try {
      const data = mode === "login"
        ? await api.login({ email: form.email, password: form.password })
        : await api.register({ full_name: form.fullName, email: form.email, password: form.password });
      persist(data.access_token, data.user);
      return data.user;
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Không thể kết nối máy chủ");
      return null;
    } finally { setLoading(false); }
  }

  async function googleLogin(): Promise<AuthUser | null> {
    setLoading(true); setError(null);
    try {
      const data = await api.googleLogin("google-credential-placeholder");
      persist(data.access_token, data.user);
      return data.user;
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Đăng nhập Google thất bại");
      return null;
    } finally { setLoading(false); }
  }

  return { submit, googleLogin, loading, error };
}
