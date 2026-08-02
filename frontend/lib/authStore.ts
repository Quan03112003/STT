/**
 * Nơi giữ access token + thông tin user đang đăng nhập.
 *
 * Theo claude.md §3: access token giữ **trong memory**, KHÔNG lưu localStorage
 * — localStorage bị mọi script trên trang đọc được nên dính XSS là mất token.
 * Đổi lại, mỗi lần F5 biến này mất → phải gọi `POST /api/v1/auth/refresh`
 * để lấy token mới (refresh token nằm trong httpOnly cookie, F5 không mất).
 */

import type { AuthUser } from "@/types/auth";

let accessToken: string | null = null;
let user: AuthUser | null = null;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

export const authStore = {
  getToken: () => accessToken,
  getUser: () => user,

  set(token: string, nextUser: AuthUser) {
    accessToken = token;
    user = nextUser;
    emit();
  },

  clear() {
    accessToken = null;
    user = null;
    emit();
  },

  /** Cho React đăng ký lắng nghe thay đổi (dùng với `useSyncExternalStore`). */
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
};
