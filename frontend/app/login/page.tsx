"use client";

/**
 * Trang đăng nhập — URL: /login
 *
 * Có form + useState nên phải là Client Component → dòng "use client" ở đầu file.
 * TODO: nối vào API thật (thêm `login` vào lib/api.ts + endpoint /api/v1/auth/login).
 */

import { useState } from "react";

import { Button } from "@/components/ui/Button";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);

    // TODO: gọi api.login({ email, password }) rồi router.push("/dashboard")
    setError("Chức năng đăng nhập chưa được nối với backend.");
  }

  return (
    <div className="page page-narrow">
      <h1>Đăng nhập</h1>

      <form className="form" onSubmit={handleSubmit}>
        <label>
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </label>

        <label>
          Mật khẩu
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>

        {error && <p className="error">{error}</p>}

        <Button type="submit">Đăng nhập</Button>
      </form>
    </div>
  );
}
