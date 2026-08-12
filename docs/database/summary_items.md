# Phân tích chi tiết bảng SUMMARY_ITEMS

> Bảng `SUMMARY_ITEMS` lưu **từng ý** trong bản tóm tắt cuộc họp, do Agent `Analyst` sinh ra.
> Bảng này tồn tại vì đúng một lý do: **để mỗi ý gắn được trích dẫn nguồn của riêng nó**. Nếu tóm tắt chỉ là một khối văn bản trong `AUDIO_JOBS.summary_text` thì không có chỗ nào neo `citation` vào.

---

## 1. Nhóm Định danh & Vị trí

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh một ý tóm tắt.
  * **Vai trò kỹ thuật:** Được `CITATIONS.claim_id` trỏ tới (với `claim_type = 'summary_item'`). Đây là đầu "claim" của mối nối trích dẫn.

* **`job_id` (`UUID`, Foreign Key → `AUDIO_JOBS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Ý này thuộc bản tóm tắt của cuộc họp nào.

* **`order_index` (`INTEGER`):**
  * **Ý nghĩa:** Thứ tự hiển thị của ý trên giao diện.
  * **Vì sao cần cột riêng thay vì sắp theo `created_at`?** Vì tất cả các ý được ghi vào DB trong **cùng một transaction**, `created_at` gần như bằng nhau tới từng mili-giây → không sắp xếp ổn định được. `order_index` cho thứ tự tường minh, và cho phép người dùng kéo thả sắp xếp lại sau này.

---

## 2. Nhóm Nội dung (AI Output)

* **`topic` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Chủ đề của ý (vd: *"Tiến độ"*, *"Rủi ro kỹ thuật"*, *"Phân công"*).
  * **Vai trò kỹ thuật:** Cho phép frontend **nhóm** các ý cùng chủ đề lại với nhau, thay vì đổ ra một danh sách phẳng dài dằng dặc.
  * **Vì sao `Nullable`?** Với cuộc họp ngắn chỉ có 2–3 ý, bắt LLM bịa ra chủ đề là thừa và gây nhiễu.

* **`content` (`TEXT`):**
  * **Ý nghĩa:** Nội dung ý tóm tắt (vd: *"Chốt deadline demo ngày 15/9"*).
  * **Quy tắc viết:** Mỗi ý phải **tự đứng được** khi đọc riêng, không phụ thuộc ý phía trước. Người dùng có thể lọc/tìm kiếm và chỉ thấy đúng một ý.

---

## 3. Nhóm Kiểm chứng (Trust) — cột đặc trưng của hệ thống

* **`confidence` (`REAL`, mặc định `1.0`):**
  * **Ý nghĩa:** Độ tin cậy của ý này, do Agent `Critic` chấm sau khi kiểm chứng.
  * **Cách Critic quyết định:**

| Kết quả kiểm chứng | Xử lý |
| :--- | :--- |
| Có `segment_id` thật + `quote` khớp text gốc + đoạn đó đúng là nói điều này | Giữ `1.0` |
| Có bằng chứng nhưng đoạn gốc không thực sự khẳng định điều đó | Hạ xuống `~0.3` |
| Bịa mã đoạn, hoặc bịa lời | **Loại thẳng**, không ghi vào bảng |

  * **Vai trò kỹ thuật:** Frontend đọc cột này để gắn nhãn *"⚠️ AI suy luận, chưa có trong bản ghi"* khi `confidence < 1.0`.
  * **Vì sao hạ điểm thay vì xoá?** Xoá quá tay thì bản tóm tắt cụt lủn, người dùng kêu thiếu ý. Hạ điểm + gắn nhãn giữ được thông tin mà vẫn trung thực về mức độ chắc chắn.
  * **Ghi chú kỹ thuật:** cột này khai báo `server_default="1.0"` ở **cả ORM model lẫn migration** — nếu chỉ đặt `default` phía Python thì `alembic check` sẽ báo lệch schema mãi.

---

## 4. Nhóm Thời gian

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm Agent `Analyst` sinh ra ý này.

---

## 5. Vì sao tách khỏi `AUDIO_JOBS.summary_text`?

`AUDIO_JOBS.summary_text` vẫn tồn tại, nhưng chỉ giữ **đoạn mở đầu 3–5 câu** (overview). Phân vai rõ ràng:

| | `AUDIO_JOBS.summary_text` | `SUMMARY_ITEMS` |
| :--- | :--- | :--- |
| Nội dung | Overview tổng quan | Từng ý chi tiết |
| Số dòng | 1 (là một cột) | Nhiều dòng |
| Gắn trích dẫn được không | **Không** | **Có** — qua `CITATIONS` |
| Có điểm tin cậy không | Không | Có (`confidence`) |
| Hiển thị ở đâu | Đầu trang, đọc lướt | Danh sách bên dưới, bấm được |

---

## 6. Index quan trọng

* **`INDEX (job_id, order_index)`:**
  * **Vì sao?** Truy vấn duy nhất chạy trên bảng này là *"lấy toàn bộ ý của job X theo đúng thứ tự hiển thị"*. Index kép khớp chính xác câu đó.

---

## 7. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`** | `UUID` | Định danh ý; là đầu "claim" mà `CITATIONS` trỏ tới. |
| **`job_id`** | `UUID` (FK) | Thuộc bản tóm tắt của cuộc họp nào. |
| **`order_index`** | `INTEGER` | Thứ tự hiển thị ổn định (không dựa vào `created_at`). |
| **`topic`**, **`content`** | `TEXT` | Chủ đề để nhóm ý + nội dung ý tự đứng được. |
| **`confidence`** | `REAL` | Điểm tin cậy do Agent `Critic` chấm; `< 1.0` → UI gắn nhãn "AI suy luận". |
