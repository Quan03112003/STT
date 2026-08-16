# Phân tích chi tiết bảng FACTS

> Bảng `FACTS` là **bộ nhớ tổ chức** của sản phẩm — thứ biến hệ thống từ "công cụ tóm tắt" thành "nơi lưu trữ tri thức của nhóm".
> Mỗi dòng là **một sự kiện trọn vẹn, tự đứng được**: một quyết định đã chốt, một cam kết ai đó nhận, một câu hỏi còn bỏ ngỏ, một rủi ro được nêu.
> Đây cũng là bảng mà RAG truy hồi trên đó.

---

## 1. Quyết định thiết kế nền: embed SỰ KIỆN, không embed đoạn văn

RAG thông thường cắt transcript thành chunk ~500 từ rồi embed từng chunk. Với hội thoại nhiều người, cách này rất nhiễu.

| | Chunk transcript (cách thông thường) | Trích fact rồi embed (cách đang dùng) |
| :--- | :--- | :--- |
| Một bản ghi chứa gì | Lẫn lộn 4 người nói, 3 chủ đề, nửa câu đầu nửa câu cuối | **Đúng một ý trọn vẹn** |
| Đọc riêng có hiểu không | Thường là không | Có — đó là yêu cầu bắt buộc khi sinh fact |
| Truy hồi ra kết quả | Nhiễu, phải đọc cả chunk mới biết có liên quan không | Sạch, đọc là biết ngay |
| Chi phí | Rẻ (không cần LLM) | Tốn 1 lần gọi LLM lúc ghi |

> Chi phí tăng nằm ở **luồng ghi** (chạy nền, không ai đợi), còn lợi ích thu về nằm ở **luồng đọc** (người dùng đang nhìn màn hình). Đó là đánh đổi đúng chiều.

---

## 2. Nhóm Nội dung sự kiện

* **`id` (`UUID`, Primary Key):**
  * **Vai trò kỹ thuật:** Được `CITATIONS.claim_id` trỏ tới với `claim_type = 'fact'`.

* **`type` (`ENUM` `fact_type`: `'decision' | 'commitment' | 'open_question' | 'risk' | 'info'`):**
  * **Ý nghĩa:** Phân loại sự kiện — quyết định cách hệ thống sử dụng nó.

| Giá trị | Là gì | Được dùng để |
| :--- | :--- | :--- |
| `decision` | Điều đã chốt | Trả lời *"dự án đã chốt những gì?"* |
| `commitment` | Ai đó nhận việc | Đầu vào chính cho Agent `Planner`; nhắc việc theo `due_date` |
| `open_question` | Còn bỏ ngỏ, chưa ai trả lời | Nhắc ở cuộc họp sau; hiện trong "phần liên quan tới bạn" |
| `risk` | Rủi ro được nêu | Tổng hợp thành danh sách rủi ro của dự án |
| `info` | Thông tin nền | Ngữ cảnh cho chatbot, ít khi hiển thị trực tiếp |

  * **Vì sao cột này dùng ENUM thật, trong khi `source_type` lại dùng `VARCHAR`?** Vì tập giá trị này **đã đóng** — nó phản ánh cách con người vận hành một cuộc họp, không phải danh sách kỹ thuật sẽ mở rộng. Còn `source_type` chắc chắn sẽ có thêm giá trị mới (`slide_frame` ở Phase 2).

* **`content` (`TEXT`):**
  * **Ý nghĩa:** Nội dung sự kiện.
  * **Quy tắc viết (bắt buộc):** Phải hiểu được khi **đọc riêng, tách hẳn khỏi ngữ cảnh**.
    * ❌ *"Anh ấy đồng ý với đề xuất đó"* — đọc riêng không hiểu ai, đề xuất gì.
    * ✅ *"Nam đồng ý chuyển sang dùng DeepSeek thay OpenRouter"*
  * **Vì sao quy tắc này quan trọng?** Vì khi truy hồi, hệ thống chỉ đưa fact này cho LLM chứ không đưa cả cuộc họp. Fact không tự đứng được thì LLM đọc cũng không hiểu.

---

## 3. Nhóm Truy vết & Trách nhiệm

* **`owner_user_id` (`UUID`, Foreign Key → `USERS.id`, *Nullable*, `ON DELETE SET NULL`):**
  * **Ý nghĩa:** Ai chịu trách nhiệm cho sự kiện này (chủ yếu dùng với `commitment`).
  * **Vì sao `Nullable`?** LLM chỉ trích ra được **tên** trong transcript (*"anh Tiến"*), chưa chắc khớp được sang một `user_id` cụ thể. Không map được thì để `NULL` còn hơn gán bừa cho nhầm người.
  * **Vai trò kỹ thuật:** Đây là cột làm nên tính năng **cá nhân hoá** — lọc `owner_user_id = tôi` là ra ngay danh sách *"việc của tôi"*.

* **`due_date` (`DATE`, *Nullable*):**
  * **Ý nghĩa:** Hạn hoàn thành, nếu trong cuộc họp có nhắc tới.
  * **Vai trò kỹ thuật:** Nằm trong index `(owner_user_id, due_date)` để truy vấn *"việc của tôi sắp đến hạn"* chạy nhanh.

* **`source_type` (`VARCHAR(32)`) + `source_id` (`UUID`):**
  * **Ý nghĩa:** Fact này được trích ra từ đâu — `audio_job` | `message` | `meeting`.
  * **Quan hệ đa hình**, không có FK cứng (cùng lý do như [`citations.md`](citations.md)).

---

## 4. Nhóm Kiểm chứng

* **`confidence` (`REAL`, mặc định `1.0`):**
  * **Ý nghĩa:** Điểm tin cậy do Agent `Critic` chấm.
  * **Vai trò kỹ thuật:** Fact có `confidence` thấp vẫn được truy hồi nhưng phải gắn nhãn *"AI suy luận"* khi hiển thị. Cũng có thể dùng làm hệ số nhân trong điểm xếp hạng của RAG.

---

## 5. Nhóm Phân quyền — cột nhạy cảm nhất

* **`conversation_id` (`UUID`, Foreign Key → `CONVERSATIONS.id`, *Nullable*, `ON DELETE CASCADE`):**
  * **Ý nghĩa:** Fact này thuộc phạm vi hội thoại nào — tức **ai được phép nhìn thấy nó**.

> ⚠️ **Quy tắc bắt buộc:** cột này phải được lọc **ngay trong câu SQL**, không lọc sau khi đã lấy kết quả về Python.
>
> ```sql
> SELECT ... FROM facts
> WHERE conversation_id = ANY(:allowed_conversation_ids)   -- ✅ đúng
> ```
>
> Nếu lấy hết fact rồi mới lọc ở tầng ứng dụng, chỉ cần **một** nhánh code quên lọc là nội dung nhóm A lọt sang nhóm B. Đây là lỗi bảo mật, không phải lỗi chất lượng — và cần có test riêng cho đúng tình huống này.

Danh sách `allowed_conversation_ids` lấy từ [`CONVERSATION_MEMBERS`](conversation_members.md).

---

## 6. Nhóm Truy hồi (RAG) — hai cột song song

* **`embedding` (`VECTOR(1024)`, *Nullable*):**
  * **Ý nghĩa:** Vector ngữ nghĩa của `content`, sinh bởi model embedding tiếng Việt self-host (BGE-M3 / `Vietnamese_Embedding`).
  * **Vì sao 1024 chiều?** Đó là số chiều của model đã chọn. Đổi sang model có số chiều khác thì **phải migration lại cột và dựng lại index** — nên hằng số này khai báo một chỗ duy nhất (`EMBEDDING_DIM` trong [`src/db/models/ai_memory.py`](../../src/db/models/ai_memory.py)).
  * **Vì sao cho phép `NULL`?** Đây là quyết định quan trọng: hệ thống **chạy được bằng full-text thuần** trong lúc chưa dựng xong embedding worker. Nhờ vậy RAG bật được **dần dần** thay vì phải xong hết mới dùng được.
  * **Ghi chú hạ tầng:** DeepSeek **không có API embedding**, nên bước này bắt buộc self-host.

* **`tsv` (`TSVECTOR`, *Nullable*):**
  * **Ý nghĩa:** Chỉ mục full-text tiếng Việt, sinh bằng `to_tsvector('simple', unaccent(content))`.
  * **Vì sao cần cả full-text bên cạnh vector?** Vector search hay **trượt** đúng những thứ quan trọng nhất trong họp hành: tên người, tên dự án, mã số, ngày tháng (*"P-034"*, *"anh Tiến"*, *"15/9"*). Full-text bắt chính xác các chuỗi đó.
  * **Vì sao dùng `unaccent`?** Để gõ *"tien do"* vẫn tìm ra *"tiến độ"*.
  * **Trạng thái hiện tại:** cột đã có nhưng **trigger cập nhật chưa tạo** — dựng ở bước làm RAG full-text. Hiện luôn `NULL`, không ảnh hưởng gì.

**Hai cột này được hợp nhất bằng RRF** (Reciprocal Rank Fusion) — xem [05 — RAG & Truy hồi](../architecture/detail/05-rag-va-truy-hoi.md).

---

## 7. Index quan trọng

| Index | Kiểu | Phục vụ |
| :--- | :--- | :--- |
| `(conversation_id, created_at)` | B-tree | Truy hồi trong phạm vi một nhóm, ưu tiên gần đây |
| `(owner_user_id, due_date)` | B-tree | Cá nhân hoá: *"việc của tôi sắp đến hạn"* |
| `(source_type, source_id)` | B-tree | Tra ngược: *"cuộc họp này sinh ra những fact nào"* |
| `(embedding vector_cosine_ops)` | **HNSW** | Vector search — chỉ tạo trên Postgres |
| `(tsv)` | **GIN** | Full-text search — chỉ tạo trên Postgres |

---

## 8. Bảng tổng hợp nhanh (Để bảo vệ trước Hội đồng)

| Cột | Kiểu dữ liệu | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`type`** | `ENUM` | 5 loại sự kiện; `commitment` là đầu vào chính cho Planner. |
| **`content`** | `TEXT` | Một ý trọn vẹn **tự đứng được** — điều kiện để truy hồi chính xác. |
| **`owner_user_id`**, **`due_date`** | `UUID`, `DATE` | Ai chịu trách nhiệm, hạn khi nào → nền của cá nhân hoá. |
| **`source_type`** + **`source_id`** | `VARCHAR`, `UUID` | Truy vết đa hình về cuộc họp/tin nhắn gốc. |
| **`conversation_id`** | `UUID` (FK) | **Phạm vi quyền xem** — phải lọc ngay trong SQL. |
| **`embedding`** | `VECTOR(1024)` | Vector search; `NULL` được → bật RAG dần dần. |
| **`tsv`** | `TSVECTOR` | Full-text tiếng Việt có `unaccent` — bắt tên riêng, ngày tháng mà vector hay trượt. |
