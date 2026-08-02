/**
 * Kiểu dữ liệu của domain "auth".
 *
 * QUY ƯỚC: các interface ở đây phải KHỚP với Pydantic schema bên backend
 * (`src/models/auth.py`). Backend đổi field → sửa file này ngay.
 */

/** Khớp với `LoginRequest` trong src/models/auth.py */
export interface LoginRequest {
  email: string;
  password: string;
}

/** Khớp với `RegisterRequest` — backend yêu cầu mật khẩu tối thiểu 8 ký tự. */
export interface RegisterRequest {
  full_name: string;
  email: string;
  password: string;
}

/** Backend trả role dạng chữ thường (`UserRole` StrEnum: "admin" | "user"). */
export type UserRole = "admin" | "user";

/** Khớp với `UserResponse` trong src/models/auth.py */
export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  avatar_url: string | null;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

/**
 * Khớp với `TokenResponse`.
 *
 * KHÔNG có `refresh_token` — backend đặt nó vào httpOnly cookie,
 * JavaScript cố tình không đọc được (xem claude.md §3).
 */
export interface AuthResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}
