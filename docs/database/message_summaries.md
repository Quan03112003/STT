# Phân tích chi tiết bảng MESSAGE_SUMMARIES

> Bảng `MESSAGE_SUMMARIES` phục vụ đúng một tính năng: người dùng bấm vào **một** tin nhắn cụ thể và yêu cầu AI tóm tắt riêng nó.
> Áp dụng cho cả tin nhắn text dài lẫn tin nhắn thoại (`voice`) — vì `MESSAGES.content` đã chứa transcript nên AI xử lý hai loại y hệt nhau.

---

## 1. Nhóm Định danh & Liên kết

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh bản tóm tắt.

* **`message_id` (`UUID`, Foreign Key → `MESSAGES.id`, **UNIQUE**, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Tin nhắn được tóm tắt.
  * **Vì sao có ràng buộc `UNIQUE`?** Đây chính là thứ biến quan hệ này thành **1 - 1** thay vì 1 - nhiều. Một tin nhắn chỉ có **đúng một** bản tóm tắt; bấm yêu cầu lần thứ hai thì hệ thống trả lại bản đã có (hoặc ghi đè), chứ không sinh thêm dòng mới.
  * **Vai trò kỹ thuật:** Ràng buộc này cũng là cơ chế **chống tốn tiền**: nếu người dùng bấm nút liên tục, DB chặn ngay ở lần chèn thứ hai thay vì gọi LLM thêm lần nữa.
  * **Vì sao `CASCADE`?** Xoá tin nhắn thì bản tóm tắt của nó vô nghĩa.

---

## 2. Nhóm Nội dung

* **`summary_text` (`TEXT`):**
  * **Ý nghĩa:** Nội dung tóm tắt do LLM sinh ra.
  * **Vì sao chỉ là một cột `TEXT` phẳng, không tách ý như `SUMMARY_ITEMS`?**
    Vì phạm vi ở đây là **một tin nhắn**, không phải cả cuộc họp dài 2 tiếng. Một tin nhắn chỉ có một ý, không cần tách từng ý để gắn trích dẫn riêng. So sánh:

| | `MESSAGE_SUMMARIES` | `SUMMARY_ITEMS` |
| :--- | :--- | :--- |
| Tóm tắt cái gì | 1 tin nhắn | Cả cuộc họp (hàng chục phút) |
| Cấu trúc | 1 dòng text phẳng | Nhiều ý, mỗi ý 1 dòng |
| Có trích dẫn nguồn không | Không cần — nguồn chính là tin nhắn đó | Có, qua `CITATIONS` |
| Có `confidence` không | Không | Có — Critic chấm điểm |

---

## 3. Nhóm Thời gian

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm AI sinh ra bản tóm tắt.
  * **Vai trò kỹ thuật:** So với `MESSAGES.created_at` để biết bản tóm tắt có "cũ" hơn tin nhắn không (trường hợp tin nhắn được sửa sau khi đã tóm tắt).

---

## 4. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`** | `UUID` | Định danh bản tóm tắt. |
| **`message_id`** | `UUID` (FK + **UNIQUE**) | Ràng buộc 1-1; đồng thời chặn gọi LLM lặp khi user bấm nhiều lần. |
| **`summary_text`** | `TEXT` | Nội dung tóm tắt của riêng tin nhắn đó. |
| **`created_at`** | `TIMESTAMPTZ` | Thời điểm sinh, để đối chiếu khi tin nhắn bị sửa. |
