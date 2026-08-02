"use client";
export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return <main className="route-loading"><h2>Không thể tải trang</h2><p>Đã xảy ra lỗi trong quá trình hiển thị dữ liệu.</p><button className="button button-primary button-md" onClick={reset}>Thử lại</button></main>;
}
