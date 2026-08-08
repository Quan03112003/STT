# Phân tích chi tiết bảng PLANS

> Bảng `PLANS` là "vỏ" của một kế hoạch do AI đề xuất (Module 5.3). Nó không chứa đầu việc — đầu việc nằm ở bảng con [`PLAN_ITEMS`](plan_items.md).
> Điểm thiết kế cốt lõi: **AI không bao giờ được tự áp dụng kế hoạch**. Mọi kế hoạch sinh ra đều ở trạng thái nháp, chờ người duyệt.

---

## 1. Nhóm Định danh & Sở hữu

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh kế hoạch.

* **`user_id` (`UUID`, Foreign Key → `USERS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Kế hoạch này thuộc về ai.
  * **Vai trò kỹ thuật:** Kiểm tra quyền — chỉ chủ sở hữu mới xem/sửa/duyệt được.
  * **Ghi chú Phase 1:** Kế hoạch thuộc về **một cá nhân**, chưa có kế hoạch chung của nhóm. Nếu Phase 2 cần, thêm cột `conversation_id` là đủ.

* **`title` (`VARCHAR(255)`):**
  * **Ý nghĩa:** Tên kế hoạch (vd: *"Kế hoạch tuần 33 — chuẩn bị demo"*).
  * **Cách lấy:** AI tự đặt dựa trên nội dung, người dùng sửa lại được khi duyệt.

---

## 2. Nhóm Trạng thái — quyết định thiết kế quan trọng nhất

* **`status` (`ENUM`: `'draft' | 'approved'`):**

| Trạng thái | Nghĩa là | Ai đặt |
| :--- | :--- | :--- |
| `draft` | AI vừa đề xuất, **chưa có hiệu lực** | Luôn là AI, ngay lúc sinh |
| `approved` | Người dùng đã xem, sửa (nếu cần) và chấp nhận | Chỉ người dùng |

  * **Vì sao AI không được tạo thẳng ở `approved`?** Đây là ranh giới giữa *"AI hỗ trợ"* và *"AI tự quyết"*. Kế hoạch công việc ảnh hưởng tới người thật, có deadline thật — để AI tự áp dụng mà không ai xem là rủi ro không tương xứng với lợi ích.
  * **Vai trò kỹ thuật:** Frontend hiển thị hai khu vực tách biệt: *"AI đề xuất (chờ duyệt)"* và *"Kế hoạch của tôi"*. Chỉ mục thứ hai mới đưa vào nhắc việc/thông báo.
  * **Vì sao chỉ có 2 giá trị, không có `rejected`?** Từ chối = xoá thẳng. Giữ lại bản nháp bị từ chối không phục vụ mục đích nào ở Phase 1.

---

## 3. Nhóm Thời gian

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm AI sinh ra bản nháp.

* **`updated_at` (`TIMESTAMPTZ`, tự cập nhật khi `UPDATE`):**
  * **Ý nghĩa:** Lần cuối kế hoạch bị sửa.
  * **Vì sao bảng này cần `updated_at` mà nhiều bảng khác không?** Vì `PLANS` là **một trong số ít bảng người dùng thực sự sửa nhiều lần** — đổi tên, duyệt, sửa đầu việc. Các bảng như `MESSAGES` hay `TRANSCRIPT_SEGMENTS` ghi một lần rồi thôi (append-only), nên chỉ cần `created_at`.

---

## 4. Quan hệ với các bảng khác

```
USERS  ||--o{  PLANS
PLANS  ||--o{  PLAN_ITEMS     (các đầu việc cụ thể)
PLANS  ||--o{  PLAN_SOURCES   (AI dựa vào đâu để đề xuất)
```

Cặp `PLAN_ITEMS` + `PLAN_SOURCES` chia rõ hai câu hỏi:

* *"Kế hoạch gồm những việc gì?"* → [`PLAN_ITEMS`](plan_items.md)
* *"AI dựa vào đâu mà đề xuất thế?"* → [`PLAN_SOURCES`](plan_sources.md)

Câu hỏi thứ hai là thứ tạo ra sự tin tưởng: người dùng thấy kế hoạch và biết nó bắt nguồn từ cuộc họp nào, tin nhắn nào — chứ không phải AI bịa ra.

---

## 5. Nguồn dữ liệu đầu vào

Agent `Planner` **không đọc trực tiếp** transcript hay tin nhắn. Nó đọc [`FACTS`](facts.md) đã được trích và kiểm chứng sẵn, chủ yếu loại `commitment` và `decision`.

> Đây là ví dụ điển hình của nguyên tắc *"mọi thứ tốn kém phải làm xong ở luồng ghi"*: khi người dùng bấm "Lập kế hoạch", hệ thống không phân tích lại hàng giờ transcript — nó chỉ truy hồi các fact có sẵn rồi sắp xếp lại.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`user_id`** | `UUID` | Định danh kế hoạch và chủ sở hữu. |
| **`title`** | `VARCHAR(255)` | Tên kế hoạch, AI đặt và người dùng sửa được. |
| **`status`** | `ENUM` | **`draft` → `approved`** — AI không bao giờ tự áp dụng kế hoạch. |
| **`created_at`**, **`updated_at`** | `TIMESTAMPTZ` | Có `updated_at` vì đây là bảng người dùng sửa nhiều lần. |
