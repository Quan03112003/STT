/**
 * Nơi DUY NHẤT gọi API backend.
 *
 * QUY TẮC: component/page KHÔNG được gọi `fetch()` trực tiếp — luôn đi qua file này.
 * Lý do: đổi URL, thêm token, xử lý lỗi... chỉ phải sửa 1 chỗ.
 *
 * Thêm API mới → thêm 1 hàm vào object `api` ở cuối file.
 */

import type { ChatResponse } from "@/types/chat";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Hàm fetch dùng chung: tự nối base URL, tự set header, tự bóc lỗi. */
async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });

  if (!res.ok) {
    // Backend trả lỗi theo dạng {"error": {"code": ..., "message": ...}}
    const body = await res.json().catch(() => null);
    const message = body?.error?.message ?? body?.detail ?? res.statusText;
    throw new ApiError(res.status, String(message));
  }

  return res.json() as Promise<T>;
}

export const api = {
  /** POST /api/v1/chat */
  sendChat: (message: string) =>
    apiFetch<ChatResponse>("/api/v1/chat", {
      method: "POST",
      body: JSON.stringify({ message }),
    }),

  /** GET /api/v1/status */
  getStatus: () => apiFetch<{ status: string; detail: string }>("/api/v1/status"),
};
