# Phân tích chi tiết bảng OAUTH_ACCOUNTS

> Bảng `OAUTH_ACCOUNTS` là "cầu nối danh tính" giữa tài khoản nội bộ (`USERS`) và tài khoản của nhà cung cấp bên ngoài (hiện tại: Google).
> Nó cho phép một người dùng đăng nhập bằng Google mà hệ thống vẫn nhận ra đúng là họ, không tạo thêm tài khoản trùng.

---

## 1. Nhóm Định danh & Liên kết (Identification & Linking)

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh của bản ghi liên kết.
  * **Vai trò kỹ thuật:** Bản thân bản ghi này ít khi được tra cứu trực tiếp bằng `id` — hệ thống thường tìm theo cặp `(provider, provider_account_id)`.

* **`user_id` (`UUID`, Foreign Key → `USERS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Trỏ về tài khoản nội bộ mà tài khoản Google này thuộc về.
  * **Vai trò kỹ thuật:** `CASCADE` — xoá user thì bản ghi liên kết cũng biến mất, không để lại rác trỏ vào hư không.

---

## 2. Nhóm Thông tin Nhà cung cấp (Provider Data)

* **`provider` (`ENUM`: `'google'`):**
  * **Ý nghĩa:** Nhà cung cấp OAuth. Phase 1 chỉ có Google.
  * **Vì sao đã chỉ có 1 giá trị mà vẫn làm ENUM?** Để thêm `facebook`, `microsoft`... sau này chỉ là thêm giá trị vào ENUM, không phải đổi cấu trúc bảng.

* **`provider_account_id` (`TEXT`):**
  * **Ý nghĩa:** ID của người dùng **bên phía Google** — chính là trường `sub` trong ID Token mà Google trả về.
  * **Vì sao dùng `sub` chứ không dùng email?** Người dùng có thể đổi email trên tài khoản Google, nhưng `sub` thì **không bao giờ đổi**. Lấy email làm khoá liên kết là lỗi kinh điển khiến người dùng mất tài khoản sau khi đổi email.

---

## 3. Ràng buộc quan trọng

* **`UNIQUE (provider, provider_account_id)`:**
  * **Ý nghĩa:** Một tài khoản Google chỉ được gắn với **đúng một** user trong hệ thống.
  * **Vai trò kỹ thuật:** Đây là hàng rào cuối cùng chặn lỗi race condition — nếu người dùng bấm "Đăng nhập bằng Google" hai lần liên tiếp, request thứ hai sẽ bị DB từ chối thay vì tạo ra hai tài khoản trùng.

---

## 4. Nhóm Thời gian (Timestamps)

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm người dùng liên kết tài khoản Google lần đầu.

---

## 5. Vì sao tách bảng riêng, không nhét cột `google_id` vào `USERS`?

| Nếu nhét vào `USERS` | Nếu tách bảng (cách đang dùng) |
| :--- | :--- |
| Thêm provider mới → thêm cột mới (`facebook_id`, `microsoft_id`...) | Thêm provider mới → chỉ thêm 1 dòng dữ liệu |
| Bảng `USERS` phình ra toàn cột `NULL` | `USERS` giữ đúng vai trò danh tính |
| Một user chỉ liên kết được 1 tài khoản mỗi loại | Một user liên kết được nhiều tài khoản |

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`** | `UUID` | Định danh bản ghi liên kết. |
| **`user_id`** | `UUID` (FK) | Trỏ về tài khoản nội bộ, `CASCADE` khi xoá user. |
| **`provider`** | `ENUM` | Nhà cung cấp OAuth (Phase 1: chỉ Google). |
| **`provider_account_id`** | `TEXT` | Trường `sub` của Google — không đổi kể cả khi user đổi email. |
| **`UNIQUE(provider, provider_account_id)`** | Ràng buộc | Chặn 1 tài khoản Google gắn vào 2 user khác nhau. |
