# Phân tích chi tiết bảng USAGE_LOGS

> Bảng đứng riêng, không thuộc module nào (cross-cutting). Ghi log **mỗi lần gọi STT hoặc LLM** để cộng dồn chi phí.
> Phase 1 **chỉ ghi log** — chưa làm dashboard, chưa cảnh báo, chưa giới hạn hạn mức.

---

## 1. Nhóm Định danh & Chủ thể

* **`id` (`UUID`, Primary Key)**
* **`user_id` (`UUID`, FK → `USERS.id`, *Nullable*, `ON DELETE SET NULL`):**
  * **Vì sao `Nullable`?** Job hệ thống chạy nền (dọn dẹp, backfill embedding) không thuộc về người dùng nào.
  * **Vì sao `SET NULL` chứ không `CASCADE`?** Xoá tài khoản **không được** xoá lịch sử chi phí — tiền đã tiêu rồi, số liệu kế toán phải giữ.

---

## 2. Nhóm Phân loại

* **`kind` (`ENUM`: `'stt' | 'llm'`):** loại tác vụ phát sinh chi phí.
* **`provider` (`VARCHAR(64)`):** nhà cung cấp — `phowhisper`, `deepseek`...
* **`model` (`VARCHAR(128)`, *Nullable*):** tên model cụ thể (`deepseek-chat`, `PhoWhisper-medium-ct2`).
  * **Vì sao tách `provider` và `model`?** Để so sánh chi phí giữa các model trong cùng một nhà cung cấp khi cần tối ưu.

---

## 3. Nhóm Đo lường — ba cột dùng có điều kiện

| Cột | Kiểu | Dùng khi `kind` = | Ý nghĩa |
| :--- | :--- | :--- | :--- |
| `audio_seconds` | `INT` | `stt` | Số giây audio đã bóc băng |
| `input_tokens` | `INT` | `llm` | Token đầu vào |
| `output_tokens` | `INT` | `llm` | Token đầu ra |

* **Vì sao gộp cả STT và LLM vào một bảng dù đơn vị đo khác nhau?** Vì câu hỏi cần trả lời là *"tháng này tốn bao nhiêu tiền"* — gộp một bảng thì chỉ cần `SUM(cost_usd)`. Tách hai bảng thì mọi báo cáo đều phải `UNION`.

* **`cost_usd` (`NUMERIC(10,4)`, *Nullable*):**
  * **Ý nghĩa:** Chi phí ước tính, quy ra USD.
  * **Vì sao `NUMERIC` chứ không `FLOAT`?** Tiền **không được** dùng dấu phẩy động — cộng dồn hàng nghìn dòng `FLOAT` sẽ tích luỹ sai số. `NUMERIC` chính xác tuyệt đối.
  * **Vì sao 4 chữ số thập phân?** Một lần gọi LLM có thể chỉ tốn `$0.0003`.
  * **Ghi chú:** PhoWhisper self-host để `0` — chỉ tốn compute, không tốn phí API.

---

## 4. Nhóm Truy vết (đa hình)

* **`ref_type` (`VARCHAR(32)`, *Nullable*) + `ref_id` (`UUID`, *Nullable*):**
  * **Ý nghĩa:** Chi phí này phát sinh từ đâu — `audio_job` / `message` / `meeting`.
  * **Vai trò kỹ thuật:** Trả lời được *"cuộc họp 2 tiếng hôm qua tốn bao nhiêu?"* — số liệu cần khi quyết định có chuyển bớt tác vụ sang model rẻ hơn không.
  * Quan hệ đa hình, không FK cứng.

---

## 5. Index

* **`(user_id, created_at)`** — chi phí theo từng người theo thời gian.
* **`(kind, created_at)`** — so sánh tổng chi phí STT với LLM theo tháng.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`user_id`** | `UUID` (FK) | `NULL` cho job hệ thống; `SET NULL` để giữ lịch sử chi phí khi xoá tài khoản. |
| **`kind`**, **`provider`**, **`model`** | `ENUM`, `VARCHAR` | Phân loại để so sánh chi phí giữa các model. |
| **`audio_seconds`** / **`input_tokens`** / **`output_tokens`** | `INT` | Đơn vị đo khác nhau, dùng có điều kiện theo `kind`. |
| **`cost_usd`** | `NUMERIC(10,4)` | **`NUMERIC` chứ không `FLOAT`** — tiền không được có sai số tích luỹ. |
| **`ref_type`** + **`ref_id`** | `VARCHAR`, `UUID` | Truy vết đa hình: chi phí này từ cuộc họp/tin nhắn nào. |
