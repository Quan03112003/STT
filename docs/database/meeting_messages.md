# Phân tích chi tiết bảng MEETING_MESSAGES

> Chat bằng chữ **trong lúc cuộc họp đang diễn ra** — kiểu khung chat bên cạnh video của Zoom/Meet.
> Bảng này do Quân thêm (migration `b2c8e4f91a03`) khi làm module 5.4.

---

## 1. Nhóm Định danh & Liên kết

* **`id` (`UUID`, Primary Key)**

* **`meeting_id` (`UUID`, Foreign Key → `MEETINGS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Tin nhắn này thuộc cuộc họp nào.
  * **Vì sao `CASCADE`?** Chat trong phòng chỉ có nghĩa trong phạm vi cuộc họp đó.

* **`sender_id` (`UUID`, Foreign Key → `USERS.id`, NOT NULL, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Ai gửi.
  * **Khác `MESSAGES.sender_id`:** ở đây **NOT NULL** vì chat trong phòng họp luôn do người
    thật gửi — AI không tham gia khung chat này. Bên module Nhắn tin thì `sender_id` cho phép
    `NULL` để AI gửi được.

---

## 2. Nhóm Nội dung

* **`content` (`TEXT`, NOT NULL):**
  * **Ý nghĩa:** Nội dung tin nhắn.
  * **Chỉ có text**, không có `type`/`audio_object_key` như bảng `MESSAGES` — đang họp thì
    người ta nói bằng mic, không gửi tin nhắn thoại.

---

## 3. Nhóm Thời gian

* **`created_at` (`TIMESTAMPTZ`):**
  * Vừa là thời điểm gửi, vừa là khoá sắp xếp. Nằm trong index `(meeting_id, created_at)`.

---

## 4. Vì sao không dùng chung bảng `MESSAGES`?

Đây là câu hỏi hợp lý, vì hai bảng trông rất giống nhau.

| | `MESSAGES` | `MEETING_MESSAGES` |
| :--- | :--- | :--- |
| Thuộc về | `conversations` | `meetings` |
| Vòng đời | Vĩnh viễn, có soft delete | Gắn với cuộc họp |
| Loại nội dung | text **và** voice | chỉ text |
| AI gửi được không | Có (`sender_id` NULL) | Không |
| Có tóm tắt riêng không | Có (`message_summaries`) | Không |

Điểm quyết định là **`conversation_id`**: chat trong phòng họp không thuộc `conversations` nào.
Nhét vào `MESSAGES` thì phải tạo một `conversation` giả cho mỗi cuộc họp, hoặc cho
`conversation_id` nullable — cả hai đều làm hỏng ý nghĩa của bảng `MESSAGES` và của
`CONVERSATION_MEMBERS` (bảng quyết định quyền xem).

---

## 5. Quan hệ với bộ nhớ AI

Hiện tại `MEETING_MESSAGES` **chưa được đưa vào `FACTS`**. Nếu về sau muốn (ví dụ có người
gõ *"chốt deadline 15/9"* vào khung chat thay vì nói ra miệng), chỉ cần thêm `meeting_message`
vào các giá trị hợp lệ của `facts.source_type` — **không cần migration**, vì cột đó để kiểu
`text` chứ không phải ENUM.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`meeting_id`** | `UUID` | Định danh tin và cuộc họp chứa nó. |
| **`sender_id`** | `UUID` (FK, **NOT NULL**) | Luôn là người thật — AI không tham gia khung chat này. |
| **`content`** | `TEXT` | Chỉ text; đang họp thì nói bằng mic, không gửi voice. |
| **`created_at`** | `TIMESTAMPTZ` | Khoá sắp xếp; index `(meeting_id, created_at)`. |
| *(thiết kế)* | — | Tách khỏi `MESSAGES` vì không thuộc `conversations` nào. |
