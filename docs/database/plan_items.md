# Phân tích chi tiết bảng PLAN_ITEMS

> Bảng `PLAN_ITEMS` lưu **từng đầu việc** trong một kế hoạch. Đây là bảng người dùng tương tác nhiều nhất ở Module 5.3: sửa nội dung, đổi hạn, kéo thả sắp xếp, tick hoàn thành.

---

## 1. Nhóm Định danh & Vị trí

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh đầu việc.

* **`plan_id` (`UUID`, Foreign Key → `PLANS.id`, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Đầu việc này thuộc kế hoạch nào.
  * **Vì sao `CASCADE`?** Xoá kế hoạch thì các đầu việc trong đó không còn ý nghĩa độc lập.

* **`order_index` (`INTEGER`):**
  * **Ý nghĩa:** Thứ tự hiển thị trong danh sách.
  * **Vì sao cần cột riêng?** Hai lý do:
    1. Tất cả đầu việc được ghi trong **cùng một transaction** khi AI sinh kế hoạch → `created_at` gần như bằng nhau, không sắp xếp ổn định được.
    2. Người dùng cần **kéo thả sắp xếp lại** — chỉ cần cập nhật cột này, không đụng tới nội dung.
  * **Lưu ý triển khai:** khi kéo thả, nên cập nhật lại `order_index` cho các dòng bị ảnh hưởng trong một transaction, tránh trạng thái trùng số.

---

## 2. Nhóm Nội dung

* **`title` (`VARCHAR(255)`):**
  * **Ý nghĩa:** Tên đầu việc, viết ngắn gọn (vd: *"Fine-tune PhoWhisper trên tập ViMD"*).
  * **Vì sao giới hạn 255 ký tự?** Ép AI viết ngắn. Đầu việc dài dòng thì không quét mắt được trên danh sách — phần diễn giải để ở `description`.

* **`description` (`TEXT`, *Nullable*):**
  * **Ý nghĩa:** Diễn giải chi tiết, hiện khi người dùng mở rộng đầu việc.
  * **Vì sao `Nullable`?** Nhiều đầu việc đã rõ ngay ở tiêu đề, bắt AI viết thêm mô tả chỉ tạo ra chữ thừa.

---

## 3. Nhóm Theo dõi tiến độ

* **`due_date` (`DATE`, *Nullable*):**
  * **Ý nghĩa:** Hạn hoàn thành.
  * **Cách lấy:** AI sao chép từ `FACTS.due_date` của các fact loại `commitment`. Nếu trong cuộc họp không ai nhắc hạn → để `NULL`, **không bịa**.
  * **Vì sao dùng `DATE` chứ không `TIMESTAMPTZ`?** Kế hoạch công việc tính theo **ngày**, không theo giờ phút. Dùng `TIMESTAMPTZ` sẽ kéo theo rắc rối múi giờ mà không được lợi gì — *"hạn ngày 15/9"* không nên biến thành *"14/9 lúc 17:00"* với người ở múi giờ khác.

* **`is_done` (`BOOLEAN`, mặc định `false`):**
  * **Ý nghĩa:** Đã hoàn thành hay chưa.
  * **Vai trò kỹ thuật:** Người dùng tick trực tiếp trên UI. Dùng để tính tiến độ tổng của kế hoạch (`COUNT(is_done) / COUNT(*)`).
  * **Ghi chú:** Bảng này **không có** cột `completed_at`. Phase 1 chỉ cần biết xong hay chưa, không cần biết xong lúc nào. Nếu sau này cần thống kê thì thêm cột là đủ.

---

## 4. Vì sao bảng này không có `created_at`?

Đây là bảng **không phải append-only** — dòng dữ liệu được sửa liên tục (đổi tên, đổi hạn, tick xong, kéo sắp xếp). Thời điểm dòng được tạo ra không mang thông tin gì hữu ích, vì `PLANS.created_at` đã ghi thời điểm cả kế hoạch được sinh ra rồi.

So sánh với các bảng có `created_at`: `MESSAGES`, `MEETING_NOTES`, `USAGE_LOGS` — tất cả đều append-only, và thời điểm ghi chính là dữ liệu.

---

## 5. Index quan trọng

* **`INDEX (plan_id, order_index)`:**
  * **Vì sao?** Truy vấn duy nhất trên bảng này là *"lấy toàn bộ đầu việc của kế hoạch X theo đúng thứ tự hiển thị"*.

---

## 6. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`**, **`plan_id`** | `UUID` | Định danh đầu việc và kế hoạch chứa nó. |
| **`order_index`** | `INTEGER` | Thứ tự hiển thị; hỗ trợ kéo thả sắp xếp lại. |
| **`title`**, **`description`** | `VARCHAR(255)`, `TEXT` | Tiêu đề ngắn để quét mắt + phần diễn giải mở rộng. |
| **`due_date`** | `DATE` | Hạn theo **ngày**, tránh rắc rối múi giờ; `NULL` nếu họp không nhắc. |
| **`is_done`** | `BOOLEAN` | Tick hoàn thành, dùng tính tiến độ tổng của kế hoạch. |
