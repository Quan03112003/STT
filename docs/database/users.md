# Phân tích chi tiết bảng USERS

> Bảng `USERS` là bảng thực thể trung tâm của toàn bộ hệ thống.
> Nó lưu trữ hồ sơ cá nhân, thông tin định danh và quyền hạn (`role`) của tất cả người dùng, làm gốc khóa ngoại (`Foreign Key`) cho mọi hoạt động tạo phòng chat, upload audio, tham gia họp và phát sinh log chi phí.

---

## 1. Nhóm Định danh & Bảo mật (Identification & Security)

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh duy nhất của người dùng trong hệ thống.
  * **Vai trò kỹ thuật:** Làm khóa ngoại gốc cho mọi bảng quan hệ khác (`AUDIO_JOBS`, `MEETINGS`, `CONVERSATIONS`, `PLANS`, `USAGE_LOGS`...).

* **`email` (`TEXT`, Unique Key):**
  * **Ý nghĩa:** Địa chỉ email định danh tài khoản, yêu cầu tính duy nhất (`UK`) để không tạo trùng user.
  * **Vai trò kỹ thuật:** Dùng làm định danh chính khi đăng nhập bằng mật khẩu hoặc khớp tài khoản khi đăng nhập qua Google OAuth.

* **`password_hash` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Chuỗi mật khẩu đã được mã hóa một chiều (bcrypt / argon2).
  * **Vì sao cho phép `NULL`?** Nếu người dùng đăng ký/đăng nhập hoàn toàn qua nhà cung cấp thứ ba (OAuth Google), tài khoản không cần và không có mật khẩu nội bộ.

---

## 2. Nhóm Thông tin Hồ sơ (Profile Information)

* **`full_name` (`TEXT`):**
  * **Ý nghĩa:** Họ và tên hiển thị đầy đủ của người dùng.
  * **Vai trò kỹ thuật:** Hiển thị trên giao diện chat, danh sách người tham gia họp (`MEETING_PARTICIPANTS`), và gán nhãn người nói trong các cuộc họp có hệ thống LiveKit.

* **`avatar_url` (`TEXT`):**
  * **Ý nghĩa:** Đường dẫn ảnh đại diện của người dùng (từ Google profile hoặc file upload lên R2).

---

## 3. Nhóm Phân quyền & Trạng thái (Role & Status)

* **`role` (`ENUM`: `'admin' | 'user'`):**
  * **Ý nghĩa:** Vai trò và cấp độ quyền hạn của tài khoản.
  * **Vai trò kỹ thuật:** Phân định quyền truy cập vào các API quản trị hệ thống (admin) và tính năng người dùng cuối (user).

* **`is_active` (`BOOLEAN`):**
  * **Ý nghĩa:** Cờ trạng thái tài khoản đang hoạt động (`true`) hay bị khóa/vô hiệu hóa (`false`).
  * **Vai trò kỹ thuật:** Hệ thống xác thực middleware kiểm tra cờ này trước khi cho phép gọi API; nếu `false`, chặn ngay từ tầng Gateway.

---

## 4. Nhóm Thời gian (Timestamps)

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm người dùng tạo tài khoản (mặc định: `now()`).

---

## 5. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`email`** | `UUID`, `TEXT` | Định danh tài khoản duy nhất, làm gốc cho toàn bộ cơ sở dữ liệu. |
| **`password_hash`** | `TEXT` | Lưu mật khẩu mã hóa (cho phép `NULL` cho luồng OAuth). |
| **`full_name`**, **`avatar_url`** | `TEXT` | Thông tin hiển thị trên UI và báo cáo cuộc họp. |
| **`role`**, **`is_active`** | `ENUM`, `BOOL` | Quản lý phân quyền và khóa/mở tài khoản. |
| **`created_at`** | `TIMESTAMPTZ` | Theo dõi thời điểm gia nhập hệ thống. |