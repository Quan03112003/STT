# P-034 Frontend

Frontend Next.js App Router cho hệ thống Voice Agent, gồm đầy đủ UI và luồng tương tác mock:

- Đăng nhập, đăng ký, đăng nhập Google.
- Dashboard người dùng.
- Upload MP3/WAV/M4A/MP4, tiến trình Speech-to-Text, tóm tắt, transcript.
- Nhắn tin và chatbot AI.
- Kế hoạch tuần, thêm/hoàn thành công việc, tạo gợi ý AI.
- Admin dashboard.
- Quản lý tài khoản: tìm kiếm, lọc, thêm, khóa/mở khóa, xóa.
- Quản lý file: tìm kiếm, lọc, xem chi tiết AI, nghe thử, xóa.
- AI Processing Monitor: lọc job, tiến trình trực tiếp, retry và cancel.

## Chạy dự án

```bash
copy .env.local.example .env.local
npm install
npm run dev
uvicorn src.main:app --reload --port 8000

```

Mở http://localhost:3000.

## Tài khoản mock

- User: `user@p034.vn` / mật khẩu bất kỳ từ 6 ký tự.
- Admin: `admin@p034.vn` / mật khẩu bất kỳ từ 6 ký tự.

## Kết nối FastAPI

Trong `.env.local`:

```env
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_USE_MOCK=false
```

Toàn bộ request nằm trong `lib/api.ts`. Component không gọi `fetch()` trực tiếp. Các endpoint dự kiến:

- `POST /api/v1/auth/login`
- `POST /api/v1/auth/register`
- `POST /api/v1/auth/google`
- `GET /api/v1/auth/me`
- `POST /api/v1/chat`
- `POST /api/v1/voice/transcribe`
- `GET/POST /api/v1/admin/users`
- `PATCH/DELETE /api/v1/admin/users/{id}`
- `GET/DELETE /api/v1/admin/files/{id}`
- `GET /api/v1/admin/jobs`
- `POST /api/v1/admin/jobs/{id}/retry`
- `POST /api/v1/admin/jobs/{id}/cancel`

Tài khoản mock
Tài khoản Admin:

admin@p034.vn
123456

Tài khoản User:

user@p034.vn
123456
