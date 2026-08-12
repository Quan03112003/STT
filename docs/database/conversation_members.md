# Phân tích chi tiết bảng CONVERSATION_MEMBERS

> Bảng `CONVERSATION_MEMBERS` là **bảng nối** (junction table) giải quyết quan hệ nhiều-nhiều: một người ở trong nhiều hội thoại, một hội thoại có nhiều người.
> Ngoài vai trò kỹ thuật đó, nó còn là **bảng quyết định quyền xem của toàn hệ thống** — mọi truy vấn RAG đều phải đi qua đây.

---

## 1. Nhóm Khoá chính kép (Composite Primary Key)

* **`conversation_id` (`UUID`, Primary Key + Foreign Key → `CONVERSATIONS.id`, `ON DELETE CASCADE`)**
* **`user_id` (`UUID`, Primary Key + Foreign Key → `USERS.id`, `ON DELETE CASCADE`)**

  * **Ý nghĩa:** Hai cột này **cùng nhau** tạo thành khoá chính.
  * **Vì sao không dùng cột `id` UUID riêng như các bảng khác?** Vì cặp `(conversation_id, user_id)` đã là duy nhất theo bản chất nghiệp vụ. Thêm cột `id` chỉ tốn chỗ mà **không chặn được** việc thêm cùng một người vào nhóm hai lần.
  * **Vai trò kỹ thuật:** Khoá chính kép chính là ràng buộc chống trùng — người dùng bấm "Mời" hai lần thì lần thứ hai bị DB từ chối, không cần code kiểm tra thêm.
  * **Vì sao cả hai đều `CASCADE`?** Xoá nhóm → tư cách thành viên vô nghĩa. Xoá user → tư cách thành viên cũng vô nghĩa. Không có lý do giữ lại dòng mồ côi.

---

## 2. Nhóm Thời gian

* **`joined_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm người này được thêm vào hội thoại.
  * **Vai trò kỹ thuật (dự phòng cho tương lai):** Nếu sau này cần quy tắc *"thành viên mới chỉ đọc được tin nhắn từ lúc họ vào"*, cột này là mốc để so sánh với `MESSAGES.created_at`. Phase 1 chưa áp dụng — mọi thành viên đọc được toàn bộ lịch sử.

---

## 3. Index quan trọng

* **`INDEX (user_id)`:**
  * **Vì sao cần?** Khoá chính là `(conversation_id, user_id)`, nên Postgres đã có index theo thứ tự đó. Nhưng truy vấn dùng nhiều nhất lại đi **ngược chiều**: *"lấy danh sách hội thoại của user X"* — tức lọc theo `user_id` trước. Không có index này thì mỗi lần mở dashboard là một lần quét toàn bảng.

---

## 4. Vai trò bảo mật — phần quan trọng nhất

Bảng này là nguồn sự thật duy nhất trả lời câu hỏi: **"người dùng này được xem những gì?"**

```sql
-- Danh sách hội thoại mà user được phép truy cập
SELECT conversation_id FROM conversation_members WHERE user_id = :me
```

Kết quả đó được đưa thẳng vào mệnh đề lọc của truy vấn RAG:

```sql
SELECT ... FROM facts
WHERE conversation_id = ANY(:allowed_conversation_ids)   -- lọc NGAY TRONG SQL
```

> ⚠️ **Phải lọc trong câu SQL, không lọc sau khi lấy kết quả.** Nếu lấy hết fact rồi mới lọc ở tầng Python, chỉ cần một nhánh code quên lọc là nội dung nhóm A lọt sang nhóm B. Đây là lỗi bảo mật, không phải lỗi chất lượng.

---

## 5. Phase 1 chưa có gì

Bảng này **cố ý không có cột `role`** (owner/admin/member trong nhóm). Theo phạm vi Phase 1, mọi thành viên có quyền ngang nhau: ai cũng mời được người khác, ai cũng đọc được toàn bộ lịch sử. Phân quyền chi tiết trong nhóm để Phase 2.

Nếu cần thêm sau này: chỉ là `ALTER TABLE ... ADD COLUMN role` — không phá vỡ cấu trúc hiện tại.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`conversation_id` + `user_id`** | `UUID` (PK kép) | Nối nhiều-nhiều; khoá kép tự chặn thêm trùng thành viên. |
| **`joined_at`** | `TIMESTAMPTZ` | Mốc gia nhập; dự phòng cho quy tắc giới hạn lịch sử ở Phase 2. |
| **`INDEX (user_id)`** | Index | Tăng tốc truy vấn "hội thoại của tôi" — dùng mỗi lần mở dashboard. |
| *(vai trò hệ thống)* | — | **Nguồn sự thật về quyền xem**, đầu vào cho bộ lọc của mọi truy vấn RAG. |
