"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { BrandMark, BrandNames } from "@/components/brand/BrandMark";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { Scene3D } from "@/components/visual/Scene3D";
import { useAuth } from "@/hooks/useAuth";

export function AuthPanel({ mode }: { mode: "login" | "register" }) {
  const router = useRouter();
  const { submit, googleLogin, loading, error } = useAuth();
  const [form, setForm] = useState({ fullName: "", email: "", password: "", confirmPassword: "" });
  const isRegister = mode === "register";
  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    const user = await submit(mode, form);
    if (user) router.push(user.role === "admin" ? "/admin" : "/dashboard");
  }
  return (
    <main className="auth-page">
      <section className="auth-visual">
        <Scene3D kind="login" />
        <div className="visual-copy">
          <span className="eyebrow eyebrow-light">
            <BrandMark size={18} /> HTQT · BỐN GIỌNG MỘT HƯỚNG
          </span>
          <BrandNames />
          <h1>
            Biến mọi cuộc hội thoại thành <em>thông tin hữu ích.</em>
          </h1>
          <p>
            Ghi âm, chuyển giọng nói thành văn bản, tóm tắt và lập kế hoạch — tất cả trong một không gian riêng tư.
          </p>
        </div>
        <div className="login-story">
          <article className="login-tile tile-mic">
            Giọng nói
            <small>Sóng âm 3D</small>
          </article>
          <article className="login-tile tile-text">
            Văn bản
            <small>Transcript + nhãn</small>
          </article>
          <article className="login-tile tile-plan">
            Hành động
            <small>Kế hoạch / hợp đồng</small>
          </article>
        </div>
        <div className="wave-card">
          <div className="wave-meta">
            <span className="play-button">
              <Icon name="play" size={18} />
            </span>
            <span>
              <b>Cuộc họp dự án tuần 08</b>
              <small>Đang được AI phân tích</small>
            </span>
            <strong>02:18</strong>
          </div>
          <div className="wave-bars">
            {Array.from({ length: 35 }).map((_, i) => (
              <span key={i} style={{ height: `${18 + ((i * 17) % 42)}px`, ["--i" as string]: i }} />
            ))}
          </div>
          <div className="wave-progress">
            <span />
          </div>
        </div>
        <p className="visual-quote">“Giúp đội ngũ tiết kiệm hàng giờ ghi chép sau mỗi cuộc họp.”</p>
      </section>
      <section className="auth-form-side">
        <div className="auth-form-aurora" />
        <div className="auth-form-aurora b" />
        <div className="auth-card">
          <Link className="brand auth-brand" href="/">
            <span className="brand-mark">
              <BrandMark size={22} />
            </span>
            <span>
              <b>VinaVoice</b>
              <small>Hùng · Tiến · Quân · Thắng</small>
            </span>
          </Link>
          <div className="auth-mini-icons">
            <span className="i1"><Icon name="mic" size={16} /></span>
            <span className="i2"><Icon name="chat" size={16} /></span>
            <span className="i3"><Icon name="files" size={16} /></span>
            <span className="i4"><Icon name="calendar" size={16} /></span>
          </div>
          <div className="auth-heading">
            <span className="eyebrow">BẮT ĐẦU NGAY</span>
            <h2>{isRegister ? "Tạo tài khoản mới" : "Chào mừng trở lại"}</h2>
            <p>
              {isRegister
                ? "Thiết lập không gian làm việc AI của bạn chỉ trong một phút."
                : "Đăng nhập để tiếp tục công việc của bạn."}
            </p>
          </div>
          <form className="auth-form" onSubmit={onSubmit}>
            {isRegister && (
              <label>
                Họ và tên
                <input required value={form.fullName} onChange={(e) => setForm({ ...form, fullName: e.target.value })} placeholder="Nguyễn Văn A" />
              </label>
            )}
            <label>
              Email
              <input required type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} placeholder="you@example.com" />
            </label>
            <label>
              <span className="label-row">
                Mật khẩu{!isRegister && <a href="#">Quên mật khẩu?</a>}
              </span>
              <input required minLength={8} type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} placeholder="••••••••" />
            </label>
            {isRegister && (
              <label>
                Xác nhận mật khẩu
                <input required minLength={8} type="password" value={form.confirmPassword} onChange={(e) => setForm({ ...form, confirmPassword: e.target.value })} placeholder="••••••••" />
              </label>
            )}
            {error && <p className="form-error">{error}</p>}
            <Button size="lg" type="submit" disabled={loading}>
              {loading ? "Đang xử lý..." : isRegister ? "Tạo tài khoản" : "Đăng nhập"}
              <Icon name="arrow" size={18} />
            </Button>
          </form>
          <div className="divider">
            <span>hoặc tiếp tục với</span>
          </div>
          <Button variant="secondary" size="lg" type="button" disabled={loading} onClick={googleLogin}>
            <Icon name="google" size={19} /> Đăng nhập với Google
          </Button>
          <p className="auth-switch">
            {isRegister ? "Đã có tài khoản?" : "Chưa có tài khoản?"}{" "}
            <Link href={isRegister ? "/login" : "/register"}>{isRegister ? "Đăng nhập" : "Đăng ký miễn phí"}</Link>
          </p>
        </div>
      </section>
    </main>
  );
}
