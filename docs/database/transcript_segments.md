# Phân tích chi tiết bảng TRANSCRIPT_SEGMENTS

> **Đây là bảng quan trọng nhất của Phase này.**
> Nó vừa là nơi lưu kết quả bóc băng (STT), vừa là **ranh giới bàn giao công việc** giữa Tiến (tầng tiếng nói) và Hùng (tầng hiểu), vừa là **nền móng của toàn bộ tính năng trích dẫn nguồn**.
> Mất cột `start_ms` ở bảng này là mất luôn tính năng khác biệt lớn nhất của sản phẩm.

---

## 1. Nhóm Định danh & Thứ tự

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh một đoạn transcript.
  * **Vai trò kỹ thuật:** Được `CITATIONS.source_id` trỏ tới. Khi người dùng bấm vào một ý tóm tắt, hệ thống lần theo `id` này để tìm ra câu gốc.

* **`job_id` (`UUID`, Foreign Key → `AUDIO_JOBS.id`, *Nullable*, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Đoạn này thuộc file ghi âm nào. `NULL` nếu nguồn là cuộc họp.

* **`meeting_id` (`UUID`, Foreign Key → `MEETINGS.id`, *Nullable*, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Đoạn này thuộc cuộc họp nào. `NULL` nếu nguồn là file MP3.
  * **Ràng buộc `CHECK ck_transcript_segments_one_source`:**
    `(job_id IS NOT NULL) <> (meeting_id IS NOT NULL)` — DB tự chặn hai lỗi: đoạn **không thuộc
    về gì cả**, và đoạn **thuộc về cả hai** cùng lúc.
  * **Vì sao dùng chung một bảng cho hai nguồn?** Toàn bộ tầng agent (Curator → Analyst →
    Critic) và bảng `CITATIONS` đọc `transcript_segments`. Tách bảng riêng cho cuộc họp thì
    phải nhân đôi tất cả những thứ đó. Xem migration `d7e9a3c25b18` (phương án A).

* **`chunk_index` (`INTEGER`, *Nullable*):**
  * **Ý nghĩa:** Số thứ tự của đoạn trong file gốc (0, 1, 2...). `NULL` với cuộc họp realtime —
    ghi theo cửa sổ trượt, không chia file thành chunk.
  * **Vì sao cần?** File dài được **chia nhỏ ~6–8 phút** rồi đưa vào PhoWhisper **song song** để giảm tải RAM và rút ngắn thời gian. Chạy song song thì kết quả về không theo thứ tự — `chunk_index` là thứ dùng để ghép lại đúng mạch.
  * **Vai trò kỹ thuật:** Nằm trong index `(job_id, chunk_index)`.

---

## 2. Nhóm Mốc thời gian (Timestamps) — **linh hồn của bảng**

* **`start_ms` (`INTEGER`)** và **`end_ms` (`INTEGER`):**
  * **Ý nghĩa:** Đoạn này bắt đầu và kết thúc ở mili-giây thứ mấy **tính từ đầu file gốc**.
  * **Vì sao dùng mili-giây (`INT`) chứ không dùng giây (`FLOAT`)?** Số nguyên so sánh và sắp xếp chính xác tuyệt đối, không có sai số dấu phẩy động. `271000` luôn là `271000`.
  * **Vai trò kỹ thuật — ba tính năng phụ thuộc trực tiếp vào hai cột này:**
    1. **Trích dẫn cấp 1 (text):** hiển thị `[04:31]` bên cạnh mỗi ý tóm tắt.
    2. **Trích dẫn cấp 2 (nghe được):** sinh URL `...#t=271,289` để trình duyệt phát đúng đoạn.
    3. **Cắt audio highlight:** `ffmpeg` đọc mốc thời gian để cắt file gốc.

> ⚠️ **Cảnh báo thực tế:** hàm `transcribe_audio()` trong [`src/services/transcription.py`](../../src/services/transcription.py) hiện đang nối các segment của `faster-whisper` thành một chuỗi text và **vứt bỏ `.start`/`.end`**. Đây là việc phải sửa đầu tiên trong lộ trình — xem [Bước 1](../architecture/detail/07-lo-trinh-trien-khai.md).

---

## 3. Nhóm Nội dung — ranh giới bàn giao Tiến ↔ Hùng

* **`text_raw` (`TEXT`, *Nullable*) — Tiến ghi:**
  * **Ý nghĩa:** Chuỗi thô do **PhoWhisper** trả về, chưa qua xử lý.
  * **Đặc điểm:** Thường không có dấu câu, viết thường toàn bộ, sai tên riêng, sai số/ngày tháng — đặc biệt với giọng địa phương.

* **`text_cleaned` (`TEXT`, *Nullable*) — Hùng ghi:**
  * **Ý nghĩa:** Chuỗi sau khi Agent **Curator** (LLM) chấm câu, viết hoa, sửa tên riêng và chuẩn hoá số/ngày.
  * **Quy tắc bắt buộc:** Curator **không được** gộp hay tách dòng — số dòng `text_cleaned` phải khớp 1-1 với `text_raw`, và `start_ms` không được xê dịch. Nếu vi phạm, mọi trích dẫn sẽ trỏ sai chỗ.

> **Vì sao tách hai cột thay vì ghi đè?**
> 1. **Hai người làm song song không giẫm chân nhau** — Tiến chỉ ghi cột trái, Hùng chỉ ghi cột phải.
> 2. **Truy vết được lỗi** — khi tóm tắt sai, so hai cột là biết lỗi do STT nghe nhầm hay do LLM sửa hỏng.
> 3. **Chạy lại được** — cải tiến prompt Curator thì chạy lại từ `text_raw`, không cần bóc băng lại (tốn hàng chục phút GPU).

---

## 4. Nhóm Nhãn người nói (Speaker) — *2 cột bổ sung*

* **`speaker_label` (`VARCHAR(255)`, *Nullable*):**
  * **Ý nghĩa:** Tên hiển thị của người đang nói trong đoạn này.

* **`speaker_user_id` (`UUID`, Foreign Key → `USERS.id`, *Nullable*, `ON DELETE SET NULL`):**
  * **Ý nghĩa:** Nếu người nói là user trong hệ thống thì trỏ về đó.
  * **Vai trò kỹ thuật:** Đây là cột nối sang tính năng **cá nhân hoá** — biết ai nói câu nào thì mới lọc ra được *"phần liên quan tới bạn"*.

**Khi nào có giá trị, khi nào `NULL`:**

| Nguồn | `speaker_label` | Vì sao |
| :--- | :--- | :--- |
| **File MP3 upload (5.1)** | Luôn `NULL` | Một luồng audio đã trộn sẵn, không tách được ai nói. Phase 1 **không làm** speaker diarization |
| **Cuộc họp của hệ thống (5.4)** | Tên người | LiveKit cho **mỗi người một audio track riêng** → biết chắc chắn 100%, không phải đoán |

> **Quy tắc hiển thị:** chỉ hiện tên khi `speaker_label IS NOT NULL`. Tuyệt đối **không** để LLM đoán tên người nói từ ngữ cảnh — gán nhầm lời cho người khác là kiểu sai tệ nhất trong một biên bản họp.

---

## 5. Index quan trọng

* **`INDEX (job_id, chunk_index)`:** lấy toàn bộ transcript của một file MP3 theo đúng thứ tự,
  để dựng prompt cho LLM hoặc hiển thị bản đầy đủ trên UI.
* **`INDEX (meeting_id, start_ms)`:** cùng mục đích nhưng cho cuộc họp — sắp theo mốc thời gian
  vì cuộc họp không có `chunk_index`.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`** | `UUID` | Định danh đoạn; là đầu "nguồn" mà `CITATIONS` trỏ tới. |
| **`job_id`** / **`meeting_id`** | `UUID` (FK) | Hai nguồn, `CHECK` bắt đúng **một** có giá trị. |
| **`chunk_index`** | `INTEGER` | Ghép lại đúng thứ tự sau khi PhoWhisper chạy song song. |
| **`start_ms`**, **`end_ms`** | `INTEGER` | **Nền móng của trích dẫn** — text, nghe lại, và cắt highlight đều dựa vào đây. |
| **`text_raw`** | `TEXT` | Đầu ra thô của PhoWhisper — **Tiến** phụ trách. |
| **`text_cleaned`** | `TEXT` | Sau khi Agent Curator chuẩn hoá — **Hùng** phụ trách. |
| **`speaker_label`**, **`speaker_user_id`** | `VARCHAR`, `UUID` | Nhãn người nói: `NULL` với MP3, có giá trị với cuộc họp qua LiveKit. |
