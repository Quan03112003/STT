# Phân tích chi tiết bảng MEETINGS

> Bảng `MEETINGS` quản lý các cuộc họp trực tuyến của hệ thống (Module 5.4 — **làm sau cùng** trong lộ trình).
>
> **Trạng thái:** Quân đang làm. Migration `b2c8e4f91a03` đã thêm `password_hash`, trạng thái
> mic/camera, và bảng [`meeting_messages`](meeting_messages.md).

---

## 1. Nhóm Định danh & Chủ trì

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh cuộc họp trong hệ thống của mình.

* **`host_id` (`UUID`, Foreign Key → `USERS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Người tạo và chủ trì cuộc họp.
  * **Vai trò kỹ thuật:** Quyết định ai có quyền bắt đầu/kết thúc phòng, bật ghi hình, mời người khác.

* **`title` (`VARCHAR(255)`):**
  * **Ý nghĩa:** Tên cuộc họp hiển thị trên lịch và trong phòng.

---

## 2. Nhóm Tích hợp LiveKit

* **`room_name` (`VARCHAR(255)`, **UNIQUE**):**
  * **Ý nghĩa:** Định danh phòng **bên phía LiveKit** — chuỗi mà SDK dùng để nối client vào đúng phòng.
  * **Vì sao cần cột riêng, không dùng luôn `id`?** Vì `room_name` là **định danh ở hệ thống bên ngoài**. Tách riêng cho phép đổi quy ước đặt tên (thêm tiền tố môi trường như `prod-`, `dev-`) mà không đụng tới khoá chính. Nếu sau này đổi từ LiveKit sang nhà cung cấp khác, chỉ cột này thay đổi ý nghĩa.
  * **Vì sao `UNIQUE`?** Hai cuộc họp cùng `room_name` nghĩa là người của hai cuộc họp khác nhau lọt vào cùng một phòng — sự cố nghiêm trọng về quyền riêng tư. Ràng buộc DB chặn từ gốc.

---

## 3. Nhóm Vòng đời

* **`status` (`ENUM`: `'scheduled' | 'live' | 'ended'`):**

| Trạng thái | Nghĩa là | Chuyển đổi bởi |
| :--- | :--- | :--- |
| `scheduled` | Đã tạo, chưa bắt đầu | Người dùng tạo phòng |
| `live` | Đang diễn ra | Người đầu tiên vào phòng (webhook LiveKit) |
| `ended` | Đã kết thúc | Người cuối rời phòng, hoặc host bấm kết thúc |

  * **Vai trò kỹ thuật:** `status = 'live'` là tín hiệu để worker AI **bật pipeline take-note realtime**. Chuyển sang `ended` là tín hiệu chạy Agent `Analyst` + `Critic` một lần trên toàn bộ nội dung.

* **`started_at` / `ended_at` (`TIMESTAMPTZ`, *Nullable*):**
  * **Ý nghĩa:** Mốc bắt đầu và kết thúc thật (khác với thời điểm tạo phòng).
  * **Vai trò kỹ thuật quan trọng:** `started_at` là **gốc toạ độ của trục thời gian** cho cả cuộc họp. Mọi `start_ms` trong `TRANSCRIPT_SEGMENTS` của cuộc họp này đều tính từ mốc đó — nhờ vậy lời nói, và sau này cả slide (Phase 2), nằm chung một hệ toạ độ.
  * `ended_at - started_at` = thời lượng thật, dùng để ghi `USAGE_LOGS.audio_seconds`.

---

## 4. Nhóm Lưu trữ

* **`password_hash` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Mật khẩu vào phòng, đã băm. `NULL` = phòng không đặt mật khẩu.
  * **Vì sao băm chứ không lưu thẳng?** Cùng nguyên tắc với `USERS.password_hash` — lộ DB thì
    người khác cũng không vào được phòng.

* **`recording_object_key` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Khoá file ghi hình trên Cloudflare R2 (`meetings/{meeting_id}/recording.mp4`).
  * **Vì sao `Nullable`?** Cuộc họp có thể không bật ghi hình; và kể cả có bật, cột này chỉ được điền **sau khi** LiveKit xử lý xong và upload lên — tức là một lúc sau khi họp kết thúc.

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm tạo phòng (khác `started_at` — có thể tạo trước cả tuần).

---

## 5. Hai việc đã chốt, một việc còn mở

**Đã chốt** — migration `d7e9a3c25b18` (phương án A):

1. ✅ **Cuộc họp dùng chung [`TRANSCRIPT_SEGMENTS`](transcript_segments.md)**, không tạo bảng
   riêng. Hai cột `speaker_label`/`speaker_user_id` chính là để phục vụ cuộc họp, và bộ nhớ AI
   chỉ đọc một chỗ duy nhất. Tách bảng riêng thì phải nhân đôi Curator, Analyst, Critic và
   `CITATIONS`.

2. ✅ **Khoá ngoại:** `job_id` và `meeting_id` đều nullable, kèm `CHECK` bắt đúng **một** trong
   hai có giá trị. Chọn cách này thay vì cặp `source_type`/`source_id` đa hình để **giữ được FK
   thật** ở đúng bảng quan trọng nhất của hệ thống.

**Còn mở:**

3. **Chi phí STT khi mỗi người một track.** LiveKit cho mỗi người tham gia một audio track
   riêng — đó là lý do không cần speaker diarization. Nhưng cuộc họp 5 người nghĩa là **5 lần
   compute STT** thay vì 1. Cần cân nhắc khi chốt hạ tầng.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`host_id`**, **`title`** | `UUID`, `VARCHAR` | Định danh cuộc họp và người chủ trì. |
| **`room_name`** | `VARCHAR(255)` **UNIQUE** | Định danh phòng bên LiveKit; `UNIQUE` chặn hai cuộc họp lọt chung phòng. |
| **`status`** | `ENUM` | `live` bật pipeline take-note realtime; `ended` kích hoạt tóm tắt tổng. |
| **`started_at`**, **`ended_at`** | `TIMESTAMPTZ` | `started_at` là **gốc trục thời gian** cho mọi `start_ms` của cuộc họp. |
| **`password_hash`** | `TEXT` | Mật khẩu vào phòng, đã băm; `NULL` = phòng mở. |
| **`recording_object_key`** | `TEXT` | Khoá bản ghi hình trên R2, điền sau khi LiveKit xử lý xong. |
