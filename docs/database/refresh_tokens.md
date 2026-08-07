# Phân tích chi tiết bảng REFRESH_TOKENS

> Bảng `REFRESH_TOKENS` là "sổ đăng ký phiên đăng nhập" — mỗi dòng là một thiết bị/trình duyệt đang đăng nhập.
> Nó tồn tại vì Access Token (JWT) là **stateless**: một khi đã phát ra thì không thu hồi được. Refresh Token thì lưu ở đây nên **thu hồi được bất cứ lúc nào**.

---

## 1. Nhóm Định danh & Chủ sở hữu

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh của một phiên đăng nhập.

* **`user_id` (`UUID`, Foreign Key → `USERS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Phiên này thuộc về ai.
  * **Vai trò kỹ thuật:** Có index riêng để làm được thao tác *"đăng xuất khỏi tất cả thiết bị"* — chỉ cần một câu `UPDATE ... WHERE user_id = ?`.

---

## 2. Nhóm Bảo mật (Security) — phần quan trọng nhất

* **`token_hash` (`VARCHAR(64)`):**
  * **Ý nghĩa:** Mã băm **SHA-256** của refresh token, KHÔNG phải token gốc.
  * **Vì sao chỉ lưu hash?** Nếu database bị lộ, kẻ tấn công cầm được bảng này cũng **không thể** dùng để đăng nhập — vì không đảo ngược được hash về token gốc. Đây là cùng nguyên tắc với `password_hash`.
  * **Vì sao 64 ký tự?** SHA-256 ở dạng hex luôn dài đúng 64 ký tự.
  * **Vai trò kỹ thuật:** Có index riêng vì mỗi lần client gọi `/refresh`, backend phải tra bảng này bằng hash để xác thực.

> **Token gốc nằm ở đâu?** Trong **httpOnly cookie** phía trình duyệt (Secure, SameSite). JavaScript không đọc được → chống XSS đánh cắp token.

* **`expires_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm token hết hạn (7–30 ngày tuỳ cấu hình `REFRESH_TOKEN_EXPIRE_DAYS`).
  * **Vai trò kỹ thuật:** Kiểm tra ở tầng ứng dụng mỗi lần refresh. Cũng dùng để dọn dẹp định kỳ các bản ghi đã chết.

* **`revoked_at` (`TIMESTAMPTZ`, *Nullable*):**
  * **Ý nghĩa:** `NULL` = token còn hiệu lực. Có giá trị = đã bị thu hồi.
  * **Hai trường hợp được set:**
    * **Logout:** người dùng chủ động đăng xuất.
    * **Rotation:** mỗi lần dùng refresh token để lấy access token mới, token cũ bị thu hồi và phát token mới. Nếu ai đó dùng lại token đã thu hồi → dấu hiệu bị đánh cắp, thu hồi toàn bộ phiên của user đó.
  * **Vì sao không xoá thẳng dòng đi?** Giữ lại mới phát hiện được hành vi "dùng lại token đã thu hồi".

---

## 3. Nhóm Truy vết (Audit)

* **`user_agent` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Chuỗi User-Agent của trình duyệt lúc đăng nhập.
  * **Vai trò kỹ thuật:** Hiển thị danh sách *"Thiết bị đang đăng nhập"* cho người dùng tự quản lý (vd: *"Chrome trên Windows — đăng nhập 2 ngày trước"*).

---

## 4. Nhóm Thời gian

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm phiên được tạo (lúc đăng nhập thành công).

---

## 5. Vì sao cần cả hai loại token?

| | Access Token (JWT) | Refresh Token (bảng này) |
| :--- | :--- | :--- |
| Lưu ở đâu | Bộ nhớ frontend (không localStorage) | httpOnly cookie + hash trong DB |
| Sống bao lâu | ~15 phút | 7–30 ngày |
| Thu hồi được không | **Không** (stateless) | **Có** — set `revoked_at` |
| Gửi kèm mỗi request | Có | Không, chỉ khi gọi `/refresh` |

> Access token sống ngắn chính là để bù cho việc không thu hồi được: kể cả bị lộ thì cũng chỉ dùng được tối đa 15 phút.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`user_id`** | `UUID` | Định danh phiên và chủ sở hữu; index `user_id` để logout toàn bộ thiết bị. |
| **`token_hash`** | `VARCHAR(64)` | SHA-256 của token — lộ DB cũng không dùng được. |
| **`expires_at`** | `TIMESTAMPTZ` | Hạn sống của phiên. |
| **`revoked_at`** | `TIMESTAMPTZ` | `NULL` = còn hiệu lực; dùng cho logout và token rotation. |
| **`user_agent`** | `TEXT` | Hiện danh sách thiết bị đang đăng nhập cho người dùng. |
