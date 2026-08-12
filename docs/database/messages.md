# Phân tích chi tiết bảng MESSAGES

> Bảng `MESSAGES` lưu toàn bộ tin nhắn của Module Nhắn tin (5.2) — cả tin của **người** lẫn tin của **AI**, cả dạng **text** lẫn dạng **voice**.
> Nó là bảng có lượng ghi lớn nhất hệ thống, nên thiết kế index ở đây ảnh hưởng trực tiếp tới tốc độ cảm nhận được của sản phẩm.

---

## 1. Nhóm Định danh & Vị trí

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh tin nhắn.
  * **Vai trò kỹ thuật:** Được `CITATIONS.source_id` tham chiếu tới khi chatbot trích dẫn một tin nhắn làm nguồn.

* **`conversation_id` (`UUID`, Foreign Key → `CONVERSATIONS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Tin nhắn này thuộc hội thoại nào.
  * **Vai trò kỹ thuật:** Kết hợp với `CONVERSATION_MEMBERS` để kiểm tra quyền đọc. `CASCADE` — xoá cứng hội thoại thì tin nhắn đi theo.

---

## 2. Nhóm Người gửi (Sender) — chỗ dễ hiểu nhầm nhất

* **`sender_id` (`UUID`, Foreign Key → `USERS.id`, *Nullable*, `ON DELETE SET NULL`):**
  * **Ý nghĩa:** Ai gửi tin nhắn này.
  * **Vì sao cho phép `NULL`?** Hai lý do khác nhau:
    1. **AI gửi tin** — AI không phải một dòng trong bảng `USERS`, nên không có `id` để điền.
    2. **Người gửi đã xoá tài khoản** — `SET NULL` giữ lại tin nhắn trong lịch sử nhóm, chỉ mất thông tin ai gửi. Xoá luôn tin nhắn sẽ làm thủng mạch hội thoại của những người còn lại.

* **`sender_role` (`ENUM`: `'user' | 'group_ai' | 'assistant_ai'`):**
  * **Ý nghĩa:** Phân biệt **loại** người gửi — và đây là cột giải quyết sự mập mờ của `sender_id = NULL`.
  * **Vì sao cần cả hai cột?** Nhìn `sender_id = NULL` thì không biết là *"AI gửi"* hay *"user đã xoá tài khoản"*. `sender_role` trả lời dứt điểm:

| `sender_role` | `sender_id` | Nghĩa là |
| :--- | :--- | :--- |
| `user` | có giá trị | Người dùng bình thường gửi |
| `user` | `NULL` | Người gửi đã xoá tài khoản |
| `group_ai` | luôn `NULL` | AI riêng của nhóm trả lời |
| `assistant_ai` | luôn `NULL` | Trợ lý tổng quát bên phải màn hình trả lời |

---

## 3. Nhóm Nội dung (Content) — thiết kế cột dùng chung

* **`type` (`ENUM`: `'text' | 'voice'`):**
  * **Ý nghĩa:** Tin nhắn dạng chữ hay dạng thoại.

* **`content` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** **Dùng chung cho cả hai loại**:
    * `type = 'text'` → nội dung người dùng gõ.
    * `type = 'voice'` → **transcript** do PhoWhisper bóc ra từ file thoại.
  * **Vì sao dùng chung một cột thay vì tách `text_content` và `voice_transcript`?**
    Vì mọi thứ đọc bảng này — tìm kiếm, full-text, RAG, Fact Extractor — đều chỉ quan tâm "chữ là gì", không quan tâm chữ đó gõ tay hay nói ra. Tách hai cột thì **mọi truy vấn** đều phải viết `COALESCE(text_content, voice_transcript)`, và chỉ cần quên một chỗ là tin nhắn thoại biến mất khỏi kết quả tìm kiếm.

* **`audio_object_key` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Khoá file thoại trên Cloudflare R2 (`voice/{conversation_id}/{message_id}.ogg`).
  * **Vai trò kỹ thuật:** Chỉ có giá trị khi `type = 'voice'`. Backend ký Presigned URL từ khoá này để người nghe phát lại.

* **`audio_duration_sec` (`INTEGER`, *Nullable*):**
  * **Ý nghĩa:** Độ dài đoạn thoại (giây).
  * **Vai trò kỹ thuật:** Hiển thị `0:12` trên bong bóng tin nhắn **trước khi** tải file về — nếu không có cột này, frontend phải tải cả file mới biết nó dài bao nhiêu.

---

## 4. Nhóm Vòng đời

* **`deleted_at` (`TIMESTAMPTZ`, *Nullable*) — Soft Delete:**
  * **Ý nghĩa:** `NULL` = tin nhắn còn hiện. Có giá trị = đã thu hồi.
  * **Vì sao xoá mềm?** Người dùng gửi nhầm rồi thu hồi là chuyện xảy ra hằng ngày. Xoá cứng thì mất luôn ngữ cảnh hội thoại xung quanh.
  * ⚠️ Mọi truy vấn tải lịch sử phải có `WHERE deleted_at IS NULL`.

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm gửi — cũng là khoá sắp xếp của toàn bộ hội thoại.

---

## 5. Index quan trọng

* **`INDEX (conversation_id, created_at)`:**
  * **Vì sao là index quan trọng nhất bảng này?** Thao tác chạy nhiều nhất trong cả sản phẩm là *"tải 50 tin nhắn mới nhất của hội thoại X"*. Index kép này khớp chính xác câu truy vấn đó — Postgres đọc thẳng đúng 50 dòng cần, không phải quét rồi sắp xếp.
  * **Thứ tự cột có quan trọng không?** Có. Phải là `(conversation_id, created_at)` chứ không phải ngược lại — lọc bằng cột đầu, sắp xếp bằng cột sau.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`conversation_id`** | `UUID` | Định danh tin và hội thoại chứa nó. |
| **`sender_id`** + **`sender_role`** | `UUID`, `ENUM` | Cặp cột phân biệt rõ: người gửi / AI gửi / user đã xoá tài khoản. |
| **`type`** + **`content`** | `ENUM`, `TEXT` | Một cột `content` dùng chung cho text và transcript của voice → RAG không phải rẽ nhánh. |
| **`audio_object_key`**, **`audio_duration_sec`** | `TEXT`, `INT` | Khoá file R2 và độ dài để hiện lên UI trước khi tải. |
| **`deleted_at`** | `TIMESTAMPTZ` | Thu hồi tin nhắn mà không phá mạch hội thoại. |
| **`INDEX (conversation_id, created_at)`** | Index | Index quan trọng nhất hệ thống — phân trang lịch sử chat. |
