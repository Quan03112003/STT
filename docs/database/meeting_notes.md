# Phân tích chi tiết bảng MEETING_NOTES

> Lưu các mảnh ghi chú AI sinh ra **ngay trong lúc họp đang diễn ra** (không phải xử lý sau khi họp xong), xếp theo dòng thời gian.

---

## 1. Nhóm Định danh

* **`id` (`UUID`, Primary Key)**
* **`meeting_id` (`UUID`, FK → `MEETINGS.id`, `ON DELETE CASCADE`):** note này thuộc cuộc họp nào.

---

## 2. Nhóm Nội dung

* **`content` (`TEXT`):**
  * **Ý nghĩa:** Một mảnh ghi chú (vd: *"Vừa chốt: deadline demo 15/9"*).
  * **Cách sinh ra:** Agent `Fact Extractor` chạy trên **cửa sổ trượt 3–5 phút** nội dung mới nhất, không phải mỗi 20 giây.
  * **Vì sao không gọi LLM liên tục?** Phụ đề cập nhật realtime (rẻ, từ STT), nhưng gọi LLM mỗi 20 giây thì vừa đắt vừa nhiễu — AI sẽ "ghi chú" cả những câu chưa nói xong.

---

## 3. Nhóm Thời gian

* **`created_at` (`TIMESTAMPTZ`):**
  * Vừa là thời điểm sinh, vừa là **khoá sắp xếp** — note hiện dần theo dòng thời gian bên cạnh video.
  * Nằm trong index `(meeting_id, created_at)`.

---

## 4. Quan hệ với `FACTS`

Hai bảng dễ nhầm nhưng khác vai trò:

| | `MEETING_NOTES` | `FACTS` |
| :--- | :--- | :--- |
| Mục đích | Hiển thị **tức thời** trong lúc họp | Bộ nhớ **lâu dài** cho RAG |
| Đã kiểm chứng chưa | Chưa — ưu tiên tốc độ | Rồi — qua Agent `Critic` |
| Có embedding không | Không | Có |
| Vòng đời | Đọc trong lúc họp là chính | Giữ vĩnh viễn |

> Khi họp kết thúc, `Analyst` + `Critic` chạy **một lần trên toàn bộ nội dung** để sinh `FACTS` và `SUMMARY_ITEMS` chuẩn. `MEETING_NOTES` là bản nháp thời gian thực, không thay thế cho bước đó.

---

## 5. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`meeting_id`** | `UUID` | Định danh note và cuộc họp chứa nó. |
| **`content`** | `TEXT` | Mảnh ghi chú từ cửa sổ trượt 3–5 phút. |
| **`created_at`** | `TIMESTAMPTZ` | Khoá sắp xếp theo dòng thời gian; có index `(meeting_id, created_at)`. |
| *(phân vai)* | — | Bản nháp realtime — **không** thay thế `FACTS` đã qua kiểm chứng. |
