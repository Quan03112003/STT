# Phân tích chi tiết bảng CONVERSATIONS

> Bảng `CONVERSATIONS` là "cái khung chứa tin nhắn". Nó không giữ nội dung, chỉ định nghĩa **một không gian hội thoại** và ai được vào.
> Điểm đáng chú ý nhất: **cả 3 loại hội thoại của sản phẩm đều dùng chung bảng này**, phân biệt bằng cột `type`.

---

## 1. Nhóm Định danh & Phân loại

* **`id` (`UUID`, Primary Key):**
  * **Ý nghĩa:** Mã định danh không gian hội thoại.
  * **Vai trò kỹ thuật:** Đây là khoá được dùng nhiều nhất trong toàn hệ thống AI — `FACTS.conversation_id` dùng nó để **giới hạn phạm vi quyền xem** khi truy hồi RAG.

* **`type` (`ENUM`: `'direct' | 'group' | 'assistant'`):**
  * **Ý nghĩa:** Loại hội thoại, quyết định hành vi của AI trong đó.

| `type` | Là gì | AI hoạt động ra sao |
| :--- | :--- | :--- |
| `direct` | Chat 1-1 giữa 2 người | Không có AI trong hội thoại |
| `group` | Nhóm nhiều người | **AI riêng của nhóm**, ngữ cảnh giới hạn trong lịch sử nhóm đó |
| `assistant` | Chatbot bên phải màn hình (1 user + AI) | **Trợ lý tổng quát**, độc lập với AI của các nhóm |

  * **Vì sao gộp 3 loại vào 1 bảng thay vì tách 3 bảng?** Vì cả ba đều có cùng cấu trúc: có thành viên, có tin nhắn theo dòng thời gian, có phân trang lịch sử. Tách ra thì phải viết 3 lần cùng một logic tải tin nhắn, 3 lần WebSocket handler, 3 lần truy vấn tìm kiếm.

---

## 2. Nhóm Thông tin Hiển thị

* **`name` (`VARCHAR(255)`, *Nullable*):**
  * **Ý nghĩa:** Tên nhóm chat do người dùng đặt.
  * **Vì sao cho phép `NULL`?** Chỉ `group` mới cần tên. Với `direct`, frontend hiển thị tên của người đối diện; với `assistant`, tên luôn là "Trợ lý AI". Ép nhập tên cho hai loại đó là thừa.

* **`created_by` (`UUID`, Foreign Key → `USERS.id`, *Nullable*, `ON DELETE SET NULL`):**
  * **Ý nghĩa:** Ai là người tạo ra hội thoại này.
  * **Vì sao `SET NULL` chứ không `CASCADE`?** Nếu người tạo nhóm xoá tài khoản, **cả nhóm chat không được biến mất** — những thành viên còn lại vẫn cần đọc lịch sử. Cột chỉ chuyển thành `NULL`.

---

## 3. Nhóm Vòng đời (Lifecycle)

* **`deleted_at` (`TIMESTAMPTZ`, *Nullable*) — Soft Delete:**
  * **Ý nghĩa:** `NULL` = còn hoạt động. Có giá trị = đã bị xoá (nhưng dữ liệu vẫn nằm trong DB).
  * **Vì sao xoá mềm thay vì `DELETE` thật?** Xoá nhầm một nhóm chat sẽ kéo theo `CASCADE` toàn bộ tin nhắn — mất vĩnh viễn. Xoá mềm cho phép khôi phục.
  * **Vai trò kỹ thuật:** ⚠️ Mọi truy vấn lấy danh sách hội thoại **bắt buộc** phải có `WHERE deleted_at IS NULL`. Quên một chỗ là hội thoại đã xoá hiện lại trên UI.

* **`created_at` (`TIMESTAMPTZ`):**
  * **Ý nghĩa:** Thời điểm tạo hội thoại.

---

## 4. Quan hệ với các bảng khác

```
CONVERSATIONS ||--o{ CONVERSATION_MEMBERS   (ai được vào)
CONVERSATIONS ||--o{ MESSAGES               (nội dung bên trong)
CONVERSATIONS ||--o{ FACTS                  (phạm vi quyền xem của bộ nhớ AI)
```

Quan hệ thứ ba là quan hệ quan trọng nhất về mặt bảo mật: khi chatbot truy hồi `FACTS`, câu SQL phải lọc theo danh sách `conversation_id` mà người dùng thực sự là thành viên. Xem [`facts.md`](facts.md).

---

## 5. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`id`** | `UUID` | Định danh không gian hội thoại; là khoá phân quyền của bộ nhớ AI. |
| **`type`** | `ENUM` | Gộp 3 loại hội thoại (1-1 / nhóm / trợ lý) vào một cấu trúc chung. |
| **`name`** | `VARCHAR(255)` | Tên nhóm; `NULL` với `direct` và `assistant`. |
| **`created_by`** | `UUID` (FK) | Người tạo; `SET NULL` để nhóm không mất khi người tạo xoá tài khoản. |
| **`deleted_at`** | `TIMESTAMPTZ` | Xoá mềm — khôi phục được khi xoá nhầm. |
