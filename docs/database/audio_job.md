# Phân tích chi tiết bảng AUDIO_JOBS

> Bảng `AUDIO_JOBS` đóng vai trò là "Sổ theo dõi tổng chỉ huy" cho toàn bộ quy trình xử lý file ghi âm upload lên (Module 5.1)[cite: 2].
> Bảng theo dõi toàn bộ vòng đời của tác vụ từ lúc tải file lên cho đến khi xử lý bóc băng và tóm tắt hoàn tất[cite: 2, 8].

---

## 1. Nhóm Định danh & Phân quyền (Identification & Ownership)

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh duy nhất của tác vụ xử lý file audio.
  * **Vì sao dùng UUID thay vì số tự tăng (`1, 2, 3...`)?** UUID (`a1b2c3...`) bảo mật hơn khi lộ trên URL (`/api/v1/audio-jobs/{id}`), tránh bị người dùng đoán được ID của cuộc họp khác.
  * **Vai trò kỹ thuật:** Backend có thể tự tạo UUID ngay tại API trước khi đẩy job vào hàng đợi Redis Queue[cite: 8].

* **`user_id` (`UUID`, Foreign Key → `USERS.id`):**
  * **Ý nghĩa:** Trỏ về ID của người dùng đã tải file lên.
  * **Vai trò kỹ thuật:** Dùng để kiểm tra quyền truy cập (Authorization) — chỉ chủ sở hữu cuộc họp mới được xem tiến trình, đọc bản tóm tắt hoặc bấm nghe lại audio.

* **`title` (`TEXT`):**
  * **Ý nghĩa:** Tên hiển thị của cuộc họp hoặc file ghi âm (Ví dụ: *"Họp chốt yêu cầu Sprint 1"*).
  * **Cách lấy:** Có thể do người dùng tự đặt trên UI khi upload, hoặc lấy theo tên file MP3 gốc.

---

## 2. Nhóm Theo dõi Trạng thái & Tiến trình (State & Progress Tracker)

* **`status` (`ENUM`: `'pending' | 'processing' | 'done' | 'error'`):**
  * **Ý nghĩa:** Trạng thái hiện tại của tác vụ trong hàng đợi xử lý ngầm[cite: 8].
  * **Vòng đời hoạt động:**
    * `pending`: File vừa upload xong, job đang xếp hàng trong Redis Queue (RQ), chờ worker nhận[cite: 8].
    * `processing`: Worker đã nhận job, đang chạy PhoWhisper (STT) hoặc Multi-Agent (LLM)[cite: 8].
    * `done`: Toàn bộ 4 agent đã hoàn tất thành công, kết quả đã ghi vào DB[cite: 8].
    * `error`: Xảy ra lỗi giữa chừng (lỗi STT, lỗi Pydantic parse, timeout...)[cite: 1, 8].

* **`progress_stage` (`TEXT` — cột bổ sung theo tài liệu 06 §5.3)[cite: 2]:**
  * **Ý nghĩa:** Lưu chuỗi mô tả giai đoạn xử lý chi tiết (Ví dụ: `"nhận dạng giọng nói (3/8)"`)[cite: 2].
  * **Vì sao thêm cột này?** Khi file MP3 dài 1–2 tiếng, xử lý có thể mất vài phút.
  * **Vai trò kỹ thuật:** Cột này cho phép Frontend gọi API (hoặc WebSocket) để hiện tiến trình thực tế bằng chữ cho người dùng, thay vì để một thanh loading câm (dumb spinner)[cite: 2, 8].

* **`error_message` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Ghi lại chi tiết thông báo lỗi hoặc stack trace khi `status = 'error'`[cite: 1].
  * **Vai trò kỹ thuật:** Giúp kỹ sư backend debug ngay lập tức lý do job fail (ví dụ: *"LLM parse JSON fail sau 2 lần retry"*) mà không cần phải lục bới log server cồng kềnh[cite: 1, 8].

---

## 3. Nhóm Quản lý File trên Cloud Storage (R2 References)

> **Quy tắc thiết kế:** Postgres chỉ giữ khóa (Key) của R2, tuyệt đối không giữ URL hay dữ liệu nhị phân[cite: 2].

* **`source_object_key` (`TEXT`):**
  * **Ý nghĩa:** Đường dẫn (Key) lưu file MP3 gốc trên Cloudflare R2[cite: 2].
  * **Định dạng chuẩn:** `audio/{user_id}/{job_id}/source.mp3`[cite: 2].
  * **Cách dùng:** Khi người dùng bấm 🔊 để nghe lại trích dẫn, Backend sẽ lấy khóa này để sinh ra Presigned URL có hạn 1 giờ[cite: 2].

* **`highlight_object_key` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Đường dẫn lưu file audio highlight trên Cloud R2 (`audio/{user_id}/{job_id}/highlight.mp3`)[cite: 2].
  * **Cách sinh ra:** Sau khi Agent `Highlighter` chọn được các mốc thời gian đắt giá nhất của cuộc họp, worker sẽ gọi công cụ `ffmpeg` để cắt ghép các đoạn đó thành 1 file MP3 highlight ngắn rồi upload lên R2[cite: 2, 8].

* **`file_size_bytes` (`BIGINT`):**
  * **Ý nghĩa:** Dung lượng file MP3 gốc (tính bằng Byte).
  * **Vai trò kỹ thuật:** Dùng để kiểm tra giới hạn upload (ví dụ: tối đa 500 MB/file) và theo dõi hạn mức lưu trữ (tối ưu quota 10 GB free tier của Cloud R2)[cite: 2].

* **`duration_sec` (`INTEGER`):**
  * **Ý nghĩa:** Tổng thời lượng file ghi âm (tính bằng Giây).
  * **Vai trò kỹ thuật:** Dùng để hiển thị lên thanh Audio Player của Frontend, ước tính thời gian chạy AI, và tính toán log chi phí trong bảng `USAGE_LOGS.audio_seconds`.

---

## 4. Nhóm Kết quả Tóm tắt (AI Output)

* **`summary_text` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Lưu đoạn mở đầu tóm tắt tổng quan (Overview 3–5 câu) của toàn bộ cuộc họp do Agent `Analyst` sinh ra[cite: 2, 8].
  * **Vì sao chỉ lưu đoạn mở đầu ở đây?** Vì các ý tóm tắt chi tiết (`SummaryItem`) cần gán trích dẫn nguồn riêng (`start_ms`, `end_ms`), nên hệ thống tách chúng ra lưu ở bảng con `SUMMARY_ITEMS` (với quan hệ 1 - Nhiều: `AUDIO_JOBS ||--o{ SUMMARY_ITEMS`)[cite: 2].

---

## 5. Nhóm Thời gian (Timestamps)

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm người dùng tạo tác vụ / tải file lên (mặc định: `now()`)[cite: 2].

* **`completed_at` (`TIMESTAMPTZ`, *Nullable*):**
  * **Ý nghĩa:** Thời điểm tác vụ hoàn thành (`status` chuyển sang `done` hoặc `error`).
  * **Vai trò kỹ thuật:** Giúp đo lường hiệu năng thực tế của hệ thống (Ví dụ: kiểm tra KPI xem thời gian xử lý 1 giờ audio có đạt dưới ngưỡng `< 10 phút` như bảng chỉ số chất lượng đề ra hay không)[cite: 1].

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`user_id`**, **`title`** | `UUID`, `TEXT` | Định danh job và phân quyền chủ sở hữu[cite: 2]. |
| **`status`**, **`progress_stage`**, **`error_message`** | `ENUM`, `TEXT` | Quản lý trạng thái hàng đợi RQ và hiển thị tiến trình thực tế lên UI[cite: 2, 8]. |
| **`source_object_key`**, **`highlight_object_key`** | `TEXT` | Lưu Key trỏ lên Cloudflare R2 (không lưu URL hay MP3 trong Postgres)[cite: 2]. |
| **`file_size_bytes`**, **`duration_sec`** | `BIGINT`, `INTEGER` | Validate dung lượng file và tính log chi phí STT. |
| **`summary_text`** | `TEXT` | Lưu đoạn tổng quan 3–5 câu của Agent `Analyst`[cite: 2, 8]. |
| **`created_at`**, **`completed_at`** | `TIMESTAMPTZ` | Đo thời gian xử lý E2E của hệ thống[cite: 1, 2]. |