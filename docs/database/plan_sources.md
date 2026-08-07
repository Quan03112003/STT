# Phân tích chi tiết bảng PLAN_SOURCES

> Bảng `PLAN_SOURCES` trả lời câu hỏi: **"AI dựa vào đâu mà đề xuất kế hoạch này?"**
> Nó không phục vụ tính năng nào của kế hoạch, mà phục vụ **sự tin tưởng** — người dùng nhìn thấy kế hoạch và biết nó bắt nguồn từ cuộc họp nào, tin nhắn nào, chứ không phải AI bịa ra.

---

## 1. Nhóm Định danh & Liên kết

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh bản ghi truy vết.

* **`plan_id` (`UUID`, Foreign Key → `PLANS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Bản ghi này thuộc kế hoạch nào.

---

## 2. Nhóm Nguồn (đa hình)

* **`source_type` (`ENUM` `plan_source_type`: `'audio_job' | 'message'`):**
  * **Ý nghĩa:** Loại nguồn dữ liệu.

* **`source_id` (`UUID`):**
  * **Ý nghĩa:** ID của bản ghi trong bảng tương ứng.

| `source_type` | `source_id` trỏ tới | Nghĩa là |
| :--- | :--- | :--- |
| `audio_job` | `AUDIO_JOBS.id` | Kế hoạch dựa vào nội dung một cuộc họp đã tóm tắt |
| `message` | `MESSAGES.id` | Kế hoạch dựa vào một tin nhắn (text hoặc voice) |

  * **Đây là quan hệ đa hình** — `source_id` **không** có `FOREIGN KEY` vì nó trỏ tới hai bảng khác nhau. Ràng buộc toàn vẹn phải kiểm ở tầng service.

> **Điểm khác biệt cần lưu ý:** ở bảng này `source_type` dùng **PostgreSQL ENUM**, còn ở [`CITATIONS`](citations.md) và [`FACTS`](facts.md) thì dùng `VARCHAR`. Đây là sự thiếu nhất quán còn tồn tại — `plan_sources` được thiết kế từ đợt schema đầu tiên, trước khi có quy ước "để `VARCHAR` cho dễ mở rộng". Không gây lỗi, nhưng nếu Phase 2 cần thêm nguồn mới cho kế hoạch thì sẽ phải `ALTER TYPE`.

---

## 3. Index quan trọng

* **`INDEX (source_type, source_id)`:**
  * **Vì sao?** Phục vụ truy vấn **ngược**: *"cuộc họp này đã sinh ra những kế hoạch nào?"* Hữu ích khi người dùng đang xem một cuộc họp và muốn biết nó đã dẫn tới hành động gì.

---

## 4. So sánh với `CITATIONS` — hai mức truy vết

Hai bảng cùng ý tưởng "truy vết nguồn" nhưng ở hai độ phân giải khác nhau:

| | `PLAN_SOURCES` | `CITATIONS` |
| :--- | :--- | :--- |
| Độ chi tiết | **Thô** — "dựa vào cuộc họp nào" | **Mịn** — "dựa vào câu nào, giây thứ mấy" |
| Có `quote` không | Không | Có (nguyên văn câu gốc) |
| Có `start_ms` không | Không | Có → nghe lại được |
| Gắn vào cái gì | Cả kế hoạch | Từng ý/từng fact |

> Vì sao kế hoạch chỉ cần truy vết thô? Vì một kế hoạch được tổng hợp từ **nhiều fact rải rác qua nhiều cuộc họp** — gắn trích dẫn nguyên văn cho cả kế hoạch sẽ ra một danh sách dài vô dụng. Muốn xem chi tiết thì đi từ `FACTS` (bản thân fact đã có `CITATIONS` riêng).

---

## 5. Luồng dữ liệu thực tế

```
FACTS (type = commitment | decision)
   │  Agent Planner truy hồi
   ▼
PLANS + PLAN_ITEMS          ← kết quả kế hoạch
   │
   └── PLAN_SOURCES         ← ghi lại: các fact dùng đến bắt nguồn từ những job/message nào
```

Cụ thể: Planner lấy các `FACTS` liên quan, đọc `facts.source_type` + `facts.source_id` của chúng, **khử trùng lặp**, rồi ghi vào `PLAN_SOURCES`. Ba fact cùng từ một cuộc họp thì chỉ sinh ra một dòng nguồn.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`plan_id`** | `UUID` | Định danh bản ghi và kế hoạch chứa nó. |
| **`source_type`** | `ENUM` | `audio_job` hoặc `message` — loại nguồn. |
| **`source_id`** | `UUID` | Đa hình, không FK cứng — kiểm toàn vẹn ở tầng service. |
| **`INDEX (source_type, source_id)`** | Index | Truy vấn ngược: *"cuộc họp này dẫn tới kế hoạch nào?"* |
| *(vai trò hệ thống)* | — | Tạo **sự tin tưởng**: kế hoạch có nguồn gốc, không phải AI bịa. |
