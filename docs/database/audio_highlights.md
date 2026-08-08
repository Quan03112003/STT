# Phân tích chi tiết bảng AUDIO_HIGHLIGHTS

> Bảng `AUDIO_HIGHLIGHTS` lưu danh sách **mốc thời gian** mà Agent `Highlighter` chấm là "đắt giá nhất" trong cuộc họp.
> Đây là dữ liệu đầu vào cho `ffmpeg` để tạo ra **bản tóm tắt dạng giọng nói** — một trong hai đầu ra bắt buộc của Module 5.1.

---

## 1. Quyết định thiết kế nền: cắt audio gốc, KHÔNG dùng TTS

> Bản tóm tắt giọng nói **không** được tạo bằng cách đọc lại văn bản tóm tắt bằng giọng máy (Text-to-Speech). Thay vào đó, hệ thống **cắt trực tiếp các đoạn quan trọng từ file gốc** rồi ghép lại.

| | Cắt file gốc (cách đang dùng) | Tổng hợp giọng TTS |
| :--- | :--- | :--- |
| Người nghe nghe thấy | **Giọng thật của đồng nghiệp**, đúng ngữ điệu, đúng nhấn nhá | Giọng máy đều đều |
| Độ tin cậy | Tuyệt đối — đó là lời nói thật | Phụ thuộc bản tóm tắt có đúng không |
| Chi phí | Gần bằng 0 (`ffmpeg` cắt file) | Tốn API TTS |
| Rủi ro | Không có | TTS đọc sai bản tóm tắt đã sai sẵn → sai chồng sai |

Bảng này chính là "bản chỉ dẫn cắt" cho quyết định đó.

---

## 2. Nhóm Định danh & Thứ tự

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh một mốc highlight.

* **`job_id` (`UUID`, Foreign Key → `AUDIO_JOBS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Mốc này thuộc file ghi âm nào.

* **`order_index` (`INTEGER`):**
  * **Ý nghĩa:** Thứ tự các đoạn trong bản highlight ghép cuối cùng.
  * **Vì sao không sắp theo `start_ms` là đủ?** Thường thì trùng nhau, nhưng cột riêng cho phép **sắp xếp theo mức độ quan trọng** thay vì theo dòng thời gian — ví dụ đưa kết luận cuối buổi lên đầu bản highlight. Sắp theo `start_ms` thì không làm được điều đó.

---

## 3. Nhóm Mốc thời gian

* **`start_ms` (`INTEGER`)** và **`end_ms` (`INTEGER`):**
  * **Ý nghĩa:** Cắt file gốc từ mili-giây nào tới mili-giây nào.
  * **Cách sinh ra:** Agent `Highlighter` đọc transcript đã đánh số (`[S12 | 04:31] ...`) và trả về các mã đoạn đắt giá nhất; worker tra ngược `TRANSCRIPT_SEGMENTS` để lấy mốc thời gian thật.
  * **Vai trò kỹ thuật:** Worker dựng lệnh `ffmpeg` cắt từng đoạn rồi nối lại, upload lên R2 và ghi khoá vào `AUDIO_JOBS.highlight_object_key`.
  * **Lưu ý thực tế:** nên **nới nhẹ biên** (vd lùi `start_ms` 300ms) để câu nói không bị cắt cụt âm đầu.

---

## 4. Nhóm Hiển thị

* **`label` (`VARCHAR(255)`, *Nullable*):**
  * **Ý nghĩa:** Nhãn ngắn mô tả đoạn này nói về gì (vd: *"Chốt deadline"*).
  * **Vai trò kỹ thuật:** Hiển thị dạng chương (chapter) trên thanh audio player — người dùng nhìn thấy bản highlight gồm những phần nào và nhảy thẳng tới phần muốn nghe.
  * **Vì sao `Nullable`?** Nếu LLM không đặt được nhãn gọn gàng, để trống vẫn hơn là một nhãn vô nghĩa.

---

## 5. Phân biệt với `SUMMARY_ITEMS` và `CITATIONS`

Ba bảng này đều gắn với mốc thời gian, rất dễ nhầm:

| Bảng | Trả lời câu hỏi | Dùng để |
| :--- | :--- | :--- |
| `SUMMARY_ITEMS` | *"Cuộc họp nói những ý gì?"* | Hiển thị bản tóm tắt chữ |
| `CITATIONS` | *"Ý này lấy từ câu nào?"* | Bấm vào ý → xem/nghe câu gốc |
| **`AUDIO_HIGHLIGHTS`** | *"Đoạn nào đáng nghe lại nhất?"* | **Tạo file MP3 highlight** |

> Một ý tóm tắt có thể trích dẫn một đoạn mà đoạn đó **không** nằm trong highlight, và ngược lại. Hai cơ chế độc lập nhau.

---

## 6. Index quan trọng

* **`INDEX (job_id, order_index)`:** lấy danh sách mốc của một job theo đúng thứ tự ghép.

---

## 7. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`job_id`** | `UUID` | Định danh mốc và file ghi âm chứa nó. |
| **`order_index`** | `INTEGER` | Thứ tự ghép — cho phép sắp theo độ quan trọng, không bắt buộc theo thời gian. |
| **`start_ms`**, **`end_ms`** | `INTEGER` | Toạ độ để `ffmpeg` cắt file gốc. |
| **`label`** | `VARCHAR(255)` | Nhãn chương hiển thị trên audio player. |
| *(quyết định thiết kế)* | — | Cắt giọng thật từ file gốc, **không** tổng hợp giọng TTS. |
