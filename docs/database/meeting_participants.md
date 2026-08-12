# Phân tích chi tiết bảng MEETING_PARTICIPANTS

> Bảng nối nhiều-nhiều giữa `MEETINGS` và `USERS`: ai đã vào cuộc họp nào, vào lúc nào, rời lúc nào.

---

## 1. Nhóm Khoá chính kép

* **`meeting_id` (`UUID`, PK + FK → `MEETINGS.id`, `CASCADE`)**
* **`user_id` (`UUID`, PK + FK → `USERS.id`, `CASCADE`)**
  * **Ý nghĩa:** Hai cột cùng tạo thành khoá chính — một người không thể xuất hiện hai lần trong cùng cuộc họp.
  * **Vì sao không có cột `id` riêng?** Cặp này đã duy nhất theo nghiệp vụ; thêm `id` chỉ tốn chỗ mà không chặn được trùng.

---

## 2. Nhóm Thời gian

* **`joined_at` (`TIMESTAMPTZ`):** thời điểm vào phòng.
* **`left_at` (`TIMESTAMPTZ`, *Nullable*):**
  * **`NULL` = đang trong phòng.** Đây là cách hệ thống biết ai còn online mà không cần bảng trạng thái riêng.
  * **Vai trò kỹ thuật:** `left_at IS NULL` cũng là điều kiện chuyển `MEETINGS.status` sang `ended` — khi không còn ai, cuộc họp kết thúc.

> **Hạn chế đã biết:** khoá chính kép khiến người rời phòng rồi **vào lại** không tạo được dòng mới — chỉ ghi đè `left_at` về `NULL`. Phase 1 chấp nhận: chỉ cần biết "có tham gia hay không", không cần lịch sử ra/vào chi tiết.

---

## 3. Nhóm Trạng thái thiết bị *(Quân, migration `b2c8e4f91a03`)*

* **`is_muted` (`BOOLEAN`, mặc định `false`)** — mic đang tắt hay không.
* **`is_camera_off` (`BOOLEAN`, mặc định `false`)** — camera đang tắt hay không.

  * **Vì sao lưu vào DB mà không giữ trong bộ nhớ server?** Hai lý do: người dùng **F5 hoặc mất
    mạng rồi vào lại** thì trạng thái phải khôi phục đúng; và khi chạy nhiều server instance,
    trạng thái nằm trong RAM của một instance thì instance khác không thấy.
  * **Lưu ý cho tầng AI:** `is_muted = true` nghĩa là người đó **không sinh audio track** — tức
    không có `TRANSCRIPT_SEGMENTS` nào mang `speaker_user_id` của họ trong khoảng thời gian đó.

---

## 4. Vai trò với tính năng nhãn người nói

Đây là bảng cho biết **những `user_id` nào có mặt** trong cuộc họp — tức tập hợp giá trị hợp lệ cho `TRANSCRIPT_SEGMENTS.speaker_user_id`. LiveKit trả về `participant identity`, hệ thống đối chiếu với bảng này để map sang user thật.

---

## 5. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`meeting_id` + `user_id`** | `UUID` (PK kép) | Nối nhiều-nhiều, tự chặn trùng người dự. |
| **`joined_at`** | `TIMESTAMPTZ` | Mốc vào phòng. |
| **`left_at`** | `TIMESTAMPTZ` | `NULL` = đang online; điều kiện để kết thúc cuộc họp. |
| **`is_muted`**, **`is_camera_off`** | `BOOLEAN` | Trạng thái mic/camera, lưu DB để khôi phục khi vào lại phòng. |
| *(vai trò)* | — | Tập `user_id` hợp lệ cho nhãn người nói trong transcript. |
