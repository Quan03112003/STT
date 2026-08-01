/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Chốt thư mục gốc là frontend/ để Next không nhầm sang lockfile ở thư mục khác.
  outputFileTracingRoot: import.meta.dirname,
  // Biến môi trường public phải bắt đầu bằng NEXT_PUBLIC_ mới dùng được ở phía trình duyệt.
  // Khai báo giá trị thật trong frontend/.env.local (xem .env.local.example).
};

export default nextConfig;
