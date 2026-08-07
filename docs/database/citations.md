# Phân tích chi tiết bảng CITATIONS

> Bảng `CITATIONS` là **tính năng khác biệt lớn nhất của sản phẩm**, gói gọn trong một bảng nhỏ.
> Nhiệm vụ của nó: nối **một câu AI nói ra** về **đúng chỗ nó lấy ra**. Nhờ bảng này, mọi ý trong bản tóm tắt đều bấm vào được để xem nguyên văn câu gốc — và về sau là nghe lại đúng giây đó.

---

## 1. Vì sao bảng này quan trọng

Hầu hết sản phẩm cùng đề tài nối transcript thành một khối văn bản, đưa cho LLM, rồi in ra đoạn tóm tắt. Kết quả **đọc thì mượt nhưng không kiểm chứng được** — người dùng không có cách nào biết AI lấy thông tin đó ở đâu, hay tự bịa ra.

Bảng `CITATIONS` là hạ tầng biến "AI nói" thành "AI **chỉ được** nguồn".

---

## 2. Nhóm Đầu CLAIM — thứ được trích dẫn

* **`claim_type` (`VARCHAR(32)`):**
  * **Ý nghĩa:** Loại nội dung đang được trích dẫn.
  * **Giá trị hiện có:** `summary_item` | `fact` | `chat_answer`

* **`claim_id` (`UUID`):**
  * **Ý nghĩa:** ID của bản ghi tương ứng trong bảng mà `claim_type` chỉ định.

| `claim_type` | `claim_id` trỏ tới | Tình huống |
| :--- | :--- | :--- |
| `summary_item` | `SUMMARY_ITEMS.id` | Một ý trong bản tóm tắt cuộc họp |
| `fact` | `FACTS.id` | Một sự kiện trong bộ nhớ tổ chức |
| `chat_answer` | ID câu trả lời của chatbot | Chatbot trả lời từ RAG |

---

## 3. Nhóm Đầu SOURCE — nguồn gốc

* **`source_type` (`VARCHAR(32)`):**
  * **Giá trị hiện có:** `transcript_segment` | `message`

* **`source_id` (`UUID`):**
  * **Ý nghĩa:** ID của đoạn transcript hoặc tin nhắn gốc.

* **`quote` (`TEXT`):**
  * **Ý nghĩa:** **Nguyên văn** câu gốc, sao chép nguyên xi.
  * **Vì sao lưu lại chuỗi thay vì mỗi lần cần thì JOIN sang bảng nguồn?** Ba lý do:
    1. **Hiển thị nhanh** — không phải JOIN mỗi lần render danh sách trích dẫn.
    2. **Agent `Critic` dùng để kiểm chứng** — so `quote` với `text_raw` xem LLM có bịa lời không. Nếu chuỗi không nằm trong đoạn gốc → loại thẳng.
    3. **Bằng chứng đóng băng** — nếu về sau `text_cleaned` được chạy lại và đổi chữ, `quote` vẫn giữ đúng thứ AI đã nhìn thấy lúc đó.

* **`start_ms` (`INTEGER`, *Nullable*)** và **`end_ms` (`INTEGER`, *Nullable*):**
  * **Ý nghĩa:** Mốc thời gian trong file audio gốc.
  * **Vì sao `Nullable`?** Nếu nguồn là **tin nhắn text** thì không có mốc thời gian nào để nghe lại. Chỉ nguồn `transcript_segment` (và voice message) mới có.
  * **Vai trò kỹ thuật:** Đây là hai cột phục vụ **trích dẫn cấp 2** — frontend dựng `<audio src="...#t=271,289">`, trình duyệt tự tua tới giây 271 và tự dừng ở giây 289.

---

## 4. Vì sao dùng quan hệ đa hình (polymorphic) mà không có Foreign Key?

Cả `claim_id` lẫn `source_id` đều là `UUID` **trần**, không khai báo `FOREIGN KEY`. Đây là quyết định có chủ đích:

| Được | Mất |
| :--- | :--- |
| Một bảng phục vụ được 3 loại claim và nhiều loại nguồn | Postgres **không tự chặn** `source_id` trỏ vào bản ghi không tồn tại |
| Phase 2 thêm nguồn `slide_frame` chỉ là thêm một chuỗi — **không cần migration** | Không `JOIN` trực tiếp được, phải rẽ nhánh theo `source_type` |
| Không phải tạo 6 bảng trích dẫn riêng cho 6 tổ hợp | **Phải kiểm tra toàn vẹn ở tầng service** |

> Đây cũng là lý do `claim_type`/`source_type` để kiểu `VARCHAR` chứ **không** phải PostgreSQL `ENUM`. Nếu làm ENUM, thêm loại nguồn mới sẽ cần `ALTER TYPE` — tức là một migration cho một thay đổi lẽ ra chỉ là dữ liệu.

Danh sách giá trị hợp lệ vẫn được khai báo trong code dưới dạng `StrEnum` tại [`src/db/enums.py`](../../src/db/enums.py) (`ClaimType`, `CitationSourceType`) để lập trình viên không gõ sai chuỗi.

---

## 5. Hai cấp trích dẫn dùng chung một bảng

| | Cấp 1 — Trích dẫn text | Cấp 2 — Trích dẫn nghe được |
| :--- | :--- | :--- |
| Dùng cột nào | `quote` | `start_ms`, `end_ms` |
| Người dùng thấy gì | Nguyên văn câu gốc + `[04:31]` | Bấm 🔊 → nghe đúng 18 giây đó |
| Phụ thuộc | Không gì cả | R2 + audio gốc còn giữ |
| Làm ở bước nào | Bước 6 | Bước 10 |

> Điểm quan trọng: **cấp 2 không cần sửa lại schema**. Vì `start_ms` đã được ghi ngay từ cấp 1, thêm tính năng nghe lại chỉ là việc của frontend + một endpoint ký URL.

---

## 6. Index quan trọng

* **`INDEX (claim_type, claim_id)`:** truy vấn chính — *"lấy các trích dẫn của ý tóm tắt #3"*.
* **`INDEX (source_type, source_id)`:** truy vấn ngược — *"đoạn transcript này đã bị trích dẫn ở những đâu"*. Hữu ích khi cần xoá/sửa nguồn và muốn biết ảnh hưởng tới cái gì.

---

## 7. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`claim_type`** + **`claim_id`** | `VARCHAR(32)`, `UUID` | Đầu "claim" đa hình: ý tóm tắt / fact / câu chatbot trả lời. |
| **`source_type`** + **`source_id`** | `VARCHAR(32)`, `UUID` | Đầu "nguồn" đa hình: đoạn transcript / tin nhắn. |
| **`quote`** | `TEXT` | Nguyên văn câu gốc — vừa để hiển thị, vừa để Critic kiểm chứng LLM có bịa lời không. |
| **`start_ms`**, **`end_ms`** | `INTEGER` | Toạ độ cho tính năng nghe lại; `NULL` khi nguồn là tin nhắn text. |
| *(thiết kế đa hình)* | — | Không FK cứng → Phase 2 thêm nguồn `slide_frame` không cần migration. |
