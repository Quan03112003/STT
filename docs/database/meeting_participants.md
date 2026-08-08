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

## 3. Vai trò với tính năng nhãn người nói

Đây là bảng cho biết **những `user_id` nào có mặt** trong cuộc họp — tức tập hợp giá trị hợp lệ cho `TRANSCRIPT_SEGMENTS.speaker_user_id`. LiveKit trả về `participant identity`, hệ thống đối chiếu với bảng này để map sang user thật.

---

## 4. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`meeting_id` + `user_id`** | `UUID` (PK kép) | Nối nhiều-nhiều, tự chặn trùng người dự. |
| **`joined_at`** | `TIMESTAMPTZ` | Mốc vào phòng. |
| **`left_at`** | `TIMESTAMPTZ` | `NULL` = đang online; điều kiện để kết thúc cuộc họp. |
| *(vai trò)* | — | Tập `user_id` hợp lệ cho nhãn người nói trong transcript. |
