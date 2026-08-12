# Phân tích chi tiết bảng USER_PROFILES

> Bảng `USER_PROFILES` lưu **hồ sơ mềm** của người dùng — những gì AI học được hoặc người dùng tự khai để bản tóm tắt được cá nhân hoá.
> Trạng thái: bảng đã tạo sẵn, **chưa dùng tới** — phục vụ Agent `Personalizer` ở giai đoạn sau.

---

## 1. Vì sao tách khỏi `USERS` thay vì thêm cột?

Đây là câu hỏi hợp lý, và câu trả lời nằm ở **bản chất dữ liệu**:

| | `USERS` | `USER_PROFILES` |
| :--- | :--- | :--- |
| Dữ liệu là gì | **Danh tính** — sự thật cứng | **Suy đoán** — AI tích luỹ dần |
| Ai ghi | Người dùng, luồng đăng ký/OAuth | Chủ yếu là AI, cập nhật liên tục |
| Sai thì sao | Nghiêm trọng (sai email = mất tài khoản) | Không sao (đoán sai sở thích thì sửa) |
| Tần suất ghi | Rất hiếm | Thường xuyên |

Trộn hai loại vào một bảng nghĩa là **mỗi lần AI cập nhật sở thích lại phải `UPDATE` vào bảng danh tính** — bảng mà mọi phiên đăng nhập đều đọc. Tách ra thì hai luồng ghi không tranh nhau, và cũng dễ xoá sạch dữ liệu suy đoán nếu người dùng yêu cầu mà không đụng tới tài khoản.

---

## 2. Nhóm Khoá chính — quan hệ 1-1

* **`user_id` (`UUID`, **Primary Key** + Foreign Key → `USERS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Vừa là khoá chính, vừa là khoá ngoại.
  * **Vì sao khoá ngoại lại làm khoá chính?** Đây chính là cách khai báo quan hệ **1 - 1** ở tầng database: mỗi user có tối đa **một** hồ sơ, và không cần cột `id` riêng.
  * **Vì sao `CASCADE`?** Xoá tài khoản thì hồ sơ cá nhân hoá phải biến mất theo — đây cũng là yêu cầu về quyền riêng tư.

> Bảng này **không có** dòng nào cho tới khi Personalizer chạy lần đầu. Truy vấn phải dùng `LEFT JOIN` và xử lý được trường hợp hồ sơ chưa tồn tại.

---

## 3. Nhóm Nội dung Hồ sơ

* **`role_note` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Mô tả ngắn vai trò của người này trong nhóm (vd: *"phụ trách STT"*, *"quản lý dự án"*).
  * **Cách lấy:** Người dùng tự khai, hoặc AI suy ra từ các `FACTS` có `owner_user_id` trỏ về họ.
  * **Vai trò kỹ thuật:** Đưa vào prompt của `Personalizer` để AI biết **cái gì là liên quan tới người này**. Người phụ trách STT thì quan tâm quyết định về model, không quan tâm quyết định về màu sắc giao diện.

* **`interests` (`TEXT[]`, *Nullable*):**
  * **Ý nghĩa:** Danh sách chủ đề người này quan tâm.
  * **Vì sao dùng mảng `TEXT[]` mà không tạo bảng con `user_interests`?** Vì đây là dữ liệu **chỉ đọc theo cả cụm** — không bao giờ cần truy vấn *"ai quan tâm chủ đề X"*, chỉ cần *"người này quan tâm gì"*. Tạo bảng con cho nhu cầu đó là thừa một `JOIN` mà không được lợi gì.
  * **Ghi chú kỹ thuật:** `TEXT[]` là kiểu **chỉ Postgres mới có**. Model dùng `.with_variant(Text(), "sqlite")` để test cục bộ trên SQLite vẫn chạy.

* **`tone` (`VARCHAR(32)`, *Nullable*):**
  * **Ý nghĩa:** Người này thích đọc bản tóm tắt kiểu nào — `ngắn gọn` hay `chi tiết`.
  * **Vai trò kỹ thuật:** Cùng một cuộc họp, cùng một tập `FACTS`, nhưng `Personalizer` diễn đạt lại khác nhau tuỳ giá trị cột này.

---

## 4. Nhóm Thời gian

* **`updated_at` (`TIMESTAMPTZ`, tự cập nhật khi `UPDATE`):**
  * **Ý nghĩa:** Lần cuối hồ sơ được cập nhật.
  * **Vì sao bảng này có `updated_at` mà không có `created_at`?** Vì dữ liệu ở đây **luôn là bản mới nhất**, không có giá trị lịch sử. Biết hồ sơ được tạo lần đầu khi nào không dùng vào việc gì; biết nó có bị bỏ bê quá lâu không thì có (để chạy lại pipeline suy luận).

---

## 5. Tính năng mà bảng này phục vụ

**Lăng kính cá nhân** — cùng một cuộc họp, mỗi người nhận một bản tóm tắt khác nhau:

> *"Phần liên quan tới bạn: bạn nhận việc fine-tune PhoWhisper, hạn 15/9. Có 1 quyết định ảnh hưởng tới bạn: đổi sang DeepSeek. Bạn có 1 câu hỏi chưa được trả lời trong cuộc họp."*

Điều đáng chú ý: tính năng này **gần như không tốn hạ tầng mới**. Nó chỉ là:

```
FACTS (lọc owner_user_id = tôi)  +  USER_PROFILES (tone, role_note)  →  Personalizer diễn đạt lại
```

Toàn bộ dữ liệu đã nằm sẵn trong `FACTS` từ lúc trích xuất. Bảng này chỉ bổ sung phần "diễn đạt cho hợp với người đọc".

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`user_id`** | `UUID` (PK + FK) | Khoá ngoại làm khoá chính → khai báo quan hệ 1-1 ở tầng DB. |
| **`role_note`** | `TEXT` | Vai trò trong nhóm, giúp AI biết cái gì liên quan tới người này. |
| **`interests`** | `TEXT[]` | Chủ đề quan tâm; mảng thay vì bảng con vì luôn đọc theo cả cụm. |
| **`tone`** | `VARCHAR(32)` | `ngắn gọn` / `chi tiết` — quyết định cách Personalizer diễn đạt. |
| **`updated_at`** | `TIMESTAMPTZ` | Bảng chỉ giữ bản mới nhất, không có giá trị lịch sử. |
