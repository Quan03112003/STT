# 09 — Sơ đồ Database (Phase 1)

> Bản chốt schema Phase 1: **22 bảng** (17 nền tảng + 4 bộ nhớ AI + `meeting_messages`).
> Mỗi module có sơ đồ riêng để dễ đọc; sơ đồ toàn cảnh ở cuối.
>
> ⬅️ [08 — Chất lượng & Rủi ro](08-chat-luong-va-rui-ro.md) · [Về mục lục](../ARCHITECTURE.md) · ➡️ [10 — Phân tích Database](10-phan-tich-database.md)
>
> Định nghĩa cột chi tiết: [database.md](../../database/database.md) · Câu lệnh tạo bảng mới: [06 §5](06-luu-tru-va-schema.md)

---

## 1. Tình trạng — chốt Phase 1

| Nhóm | Bảng | Trạng thái |
|---|---|---|
| **Auth** | `users`, `oauth_accounts`, `refresh_tokens` | ✅ có sẵn |
| **Nhắn tin** | `conversations`, `conversation_members`, `messages`, `message_summaries` | ✅ có sẵn |
| **Tóm tắt MP3** | `audio_jobs`, `transcript_segments`, `audio_highlights` | ✅ có sẵn · `transcript_segments` **đã thêm 2 cột** |
| **Lập kế hoạch** | `plans`, `plan_items`, `plan_sources` | ✅ có sẵn |
| **Meeting** | `meetings`, `meeting_participants`, `meeting_notes`, `meeting_messages` | 🔨 Quân đang làm — đã thêm `password_hash`, `is_muted`, `is_camera_off`, `meeting_messages` |
| **Chi phí** | `usage_logs` | ✅ có sẵn |
| **AI / Bộ nhớ** | `summary_items`, `citations`, `facts`, `user_profiles` | ✅ đã tạo — migration `c5d8f2b16e07` |

**Trạng thái schema: xong.** Cả 22 bảng đã có ORM model + migration, `alembic check` sạch.

```bash
alembic upgrade head
```

**Việc còn lại với DB** (không phải tạo bảng, mà là làm cho dữ liệu chảy vào):

| # | Việc | Bước |
|---|---|---|
| 1 | Trigger cập nhật `facts.tsv` | Bước 8 — RAG full-text |
| 2 | Backfill `facts.embedding` | Bước 9 — bật vector |
| 3 | Chốt lại schema module Meeting | Khi bắt đầu module 5.4 (xem §8) |

---

## 2. Bản đồ module

```mermaid
graph TB
    AUTH["<b>AUTH</b><br/>users · oauth_accounts<br/>refresh_tokens"]

    CHAT["<b>NHẮN TIN</b><br/>conversations · conversation_members<br/>messages · message_summaries"]
    AUDIO["<b>TÓM TẮT MP3</b><br/>audio_jobs · transcript_segments<br/>audio_highlights · summary_items"]
    MEET["<b>MEETING</b><br/>meetings · meeting_participants<br/>meeting_notes"]

    MEM["<b>BỘ NHỚ AI</b> 🆕<br/>facts · citations<br/>user_profiles"]
    PLAN["<b>LẬP KẾ HOẠCH</b><br/>plans · plan_items · plan_sources"]
    USAGE["<b>CHI PHÍ</b><br/>usage_logs"]

    AUTH --> CHAT
    AUTH --> AUDIO
    AUTH --> MEET
    AUTH --> PLAN

    CHAT -->|"tin nhắn"| MEM
    AUDIO -->|"đoạn transcript"| MEM
    MEET -->|"note realtime"| MEM

    MEM --> PLAN

    AUDIO -.-> USAGE
    CHAT -.-> USAGE
    MEET -.-> USAGE
```

Ba nguồn nội dung (nhắn tin, tóm tắt MP3, meeting) đều đổ vào **Bộ nhớ AI**, và lập kế hoạch
đọc ra từ đó. `usage_logs` đứng riêng, chỉ ghi log.

---

## 3. Auth

```mermaid
erDiagram
    users ||--o{ oauth_accounts : "liên kết Google"
    users ||--o{ refresh_tokens : "phiên đăng nhập"

    users {
        uuid id PK
        varchar email UK "320 ký tự"
        text password_hash "NULL nếu chỉ login Google"
        varchar full_name
        text avatar_url
        enum role "admin / user"
        bool is_active
        timestamptz created_at
        timestamptz updated_at
    }

    oauth_accounts {
        uuid id PK
        uuid user_id FK
        enum provider "google"
        varchar provider_account_id UK "sub của Google"
        timestamptz created_at
    }

    refresh_tokens {
        uuid id PK
        uuid user_id FK
        varchar token_hash "SHA-256 hex"
        timestamptz expires_at
        timestamptz revoked_at "set khi logout/rotate"
        text user_agent
        timestamptz created_at
    }
```

> Access token là JWT stateless, **không lưu DB**. Chỉ refresh token có bản hash để thu hồi được.

---

## 4. Nhắn tin

```mermaid
erDiagram
    users ||--o{ conversation_members : "tham gia"
    users ||--o{ messages : "gửi"
    conversations ||--o{ conversation_members : "có thành viên"
    conversations ||--o{ messages : "chứa"
    messages ||--o| message_summaries : "tóm tắt riêng"

    conversations {
        uuid id PK
        enum type "direct / group / assistant"
        varchar name "NULL với direct/assistant"
        uuid created_by FK
        timestamptz deleted_at "soft delete"
        timestamptz created_at
    }

    conversation_members {
        uuid conversation_id PK "FK conversations"
        uuid user_id PK "FK users"
        timestamptz joined_at
    }

    messages {
        uuid id PK
        uuid conversation_id FK
        uuid sender_id FK "NULL khi AI gửi"
        enum sender_role "user / group_ai / assistant_ai"
        enum type "text / voice"
        text content "text, hoặc transcript nếu voice"
        text audio_object_key "R2, chỉ khi voice"
        int audio_duration_sec
        timestamptz deleted_at
        timestamptz created_at
    }

    message_summaries {
        uuid id PK
        uuid message_id FK "UNIQUE"
        text summary_text
        timestamptz created_at
    }
```

> Cả 3 loại hội thoại dùng chung bảng `conversations`, phân biệt bằng `type`.
> `assistant` = chatbot bên phải màn hình (1 user + AI).
>
> `messages.content` chứa text **hoặc** transcript của voice — nhờ vậy tìm kiếm và RAG xử lý
> hai loại y hệt nhau, không cần rẽ nhánh.

---

## 5. Tóm tắt MP3 — trọng tâm phase này

```mermaid
erDiagram
    users ||--o{ audio_jobs : "upload"
    audio_jobs ||--o{ transcript_segments : "chia đoạn"
    audio_jobs ||--o{ audio_highlights : "mốc quan trọng"
    audio_jobs ||--o{ summary_items : "từng ý tóm tắt"
    users ||--o{ transcript_segments : "người nói"

    audio_jobs {
        uuid id PK
        uuid user_id FK
        varchar title
        enum status "pending processing done error"
        text source_object_key "R2 - MP3 gốc"
        bigint file_size_bytes
        int duration_sec
        text summary_text "đoạn mở đầu 3-5 câu"
        text highlight_object_key "R2 - audio highlight"
        text progress_stage "vd: nhan dang giong noi 3/8"
        text error_message
        timestamptz completed_at
        timestamptz created_at
    }

    transcript_segments {
        uuid id PK
        uuid job_id FK "NULL nếu nguồn là cuộc họp"
        uuid meeting_id FK "NULL nếu nguồn là file MP3"
        int chunk_index "NULL với họp realtime"
        int start_ms "mốc trong file gốc"
        int end_ms
        text text_raw "PhoWhisper - Tiến ghi"
        text text_cleaned "Curator - Hùng ghi"
        varchar speaker_label "NULL với MP3, có ở họp"
        uuid speaker_user_id FK "Quân ghi từ LiveKit"
    }

    summary_items {
        uuid id PK "BẢNG MỚI"
        uuid job_id FK
        int order_index
        text topic
        text content
        real confidence "Critic hạ nếu bằng chứng yếu"
        timestamptz created_at
    }

    audio_highlights {
        uuid id PK
        uuid job_id FK
        int order_index
        int start_ms
        int end_ms
        varchar label
    }
```

**Ba điểm cần nhớ ở nhóm này:**

1. `start_ms` / `end_ms` là **nền móng của trích dẫn** — không được đánh mất ở bất kỳ bước nào.
2. `text_raw` vs `text_cleaned` là **ranh giới bàn giao** Tiến ↔ Hùng.
3. `audio_jobs.summary_text` chỉ giữ đoạn mở đầu; **từng ý nằm ở `summary_items`** để gắn được
   trích dẫn riêng cho mỗi ý.

---

## 6. Bộ nhớ AI 🆕

```mermaid
erDiagram
    users ||--o{ facts : "người chịu trách nhiệm"
    users ||--|| user_profiles : "hồ sơ cá nhân hoá"
    conversations ||--o{ facts : "phạm vi quyền xem"

    summary_items }o..o{ citations : "claim (đa hình)"
    facts }o..o{ citations : "claim (đa hình)"
    transcript_segments }o..o{ citations : "nguồn (đa hình)"
    messages }o..o{ citations : "nguồn (đa hình)"

    facts {
        uuid id PK "BẢNG MỚI"
        enum type "decision commitment open_question risk info"
        text content "1 ý trọn vẹn, tự đứng được"
        uuid owner_user_id FK
        date due_date
        real confidence
        text source_type "audio_job message meeting"
        uuid source_id "đa hình - không FK cứng"
        uuid conversation_id FK "lọc quyền truy cập"
        vector embedding "1024 chiều - NULL được"
        tsvector tsv "full-text tiếng Việt"
        timestamptz created_at
    }

    citations {
        uuid id PK "BẢNG MỚI"
        text claim_type "summary_item fact chat_answer"
        uuid claim_id "đa hình"
        text source_type "transcript_segment message"
        uuid source_id "đa hình"
        text quote "nguyên văn - hiện ở trích dẫn cấp 1"
        int start_ms "cho trích dẫn nghe được - cấp 2"
        int end_ms
        timestamptz created_at
    }

    user_profiles {
        uuid user_id PK "FK users - BẢNG MỚI"
        text role_note "phụ trách STT"
        text_array interests
        text tone "ngắn gọn / chi tiết"
        timestamptz updated_at
    }
```

> **Đường nét đứt `..` = quan hệ đa hình**, không có FK cứng trong DB. `citations` và `facts`
> trỏ tới nhiều loại nguồn khác nhau qua cặp `source_type` + `source_id`.
>
> Đây là lý do hai cột đó để kiểu `text` chứ không phải ENUM: thêm nguồn mới (ví dụ
> `slide_frame` ở Phase 2) chỉ là thêm một giá trị chuỗi, **không cần migration**.

---

## 7. Lập kế hoạch

```mermaid
erDiagram
    users ||--o{ plans : "sở hữu"
    plans ||--o{ plan_items : "đầu việc"
    plans ||--o{ plan_sources : "nguồn dữ liệu"
    audio_jobs }o..o{ plan_sources : "đa hình"
    messages }o..o{ plan_sources : "đa hình"

    plans {
        uuid id PK
        uuid user_id FK
        varchar title
        enum status "draft / approved"
        timestamptz created_at
        timestamptz updated_at
    }

    plan_items {
        uuid id PK
        uuid plan_id FK
        varchar title
        text description
        int order_index
        date due_date
        bool is_done
    }

    plan_sources {
        uuid id PK
        uuid plan_id FK
        enum source_type "audio_job / message"
        uuid source_id "đa hình"
    }
```

> AI luôn tạo ở `status=draft`; người dùng duyệt/sửa rồi mới thành `approved`.

---

## 8. Meeting ⚠️ *(schema tạm — chốt lại khi làm module 5.4)*

```mermaid
erDiagram
    users ||--o{ meetings : "chủ trì"
    users ||--o{ meeting_participants : "tham gia"
    meetings ||--o{ meeting_participants : "có người dự"
    meetings ||--o{ meeting_notes : "AI note realtime"
    meetings ||--o{ meeting_messages : "chat trong phòng"
    meetings ||--o{ transcript_segments : "transcript cuộc họp"

    meetings {
        uuid id PK
        uuid host_id FK
        varchar title
        varchar room_name UK "định danh phòng LiveKit"
        enum status "scheduled / live / ended"
        text password_hash "mật khẩu vào phòng"
        text recording_object_key "R2"
        timestamptz started_at "GỐC TRỤC THỜI GIAN của cuộc họp"
        timestamptz ended_at
        timestamptz created_at
    }

    meeting_participants {
        uuid meeting_id PK "FK meetings"
        uuid user_id PK "FK users"
        timestamptz joined_at
        timestamptz left_at "NULL = đang trong phòng"
        bool is_muted
        bool is_camera_off
    }

    meeting_messages {
        uuid id PK
        uuid meeting_id FK
        uuid sender_id FK
        text content "chat trong lúc họp"
        timestamptz created_at
    }

    meeting_notes {
        uuid id PK
        uuid meeting_id FK
        text content
        timestamptz created_at
    }
```

**Ba việc đã chốt** — migration `d7e9a3c25b18`, phương án A:

1. ✅ Meeting **dùng chung** `transcript_segments`, không tạo bảng riêng. Nhờ vậy Curator,
   Analyst, Critic và bảng `citations` chỉ đọc một bảng, không phải rẽ nhánh theo nguồn.
2. ✅ `job_id` và `meeting_id` đều nullable, kèm `CHECK` bắt đúng **một** trong hai có giá trị:
   `(job_id IS NOT NULL) <> (meeting_id IS NOT NULL)`. `chunk_index` cũng nullable vì họp
   realtime ghi theo cửa sổ trượt, không chia file thành chunk.
3. ✅ Trục thời gian: `start_ms` tính từ `meetings.started_at` — **không** dùng giờ thực tế hay
   timestamp riêng của từng audio track. Một trục duy nhất cho cả lời nói lẫn slide (Phase 2).

---

## 9. Toàn cảnh

```mermaid
erDiagram
    users ||--o{ oauth_accounts : ""
    users ||--o{ refresh_tokens : ""
    users ||--o{ conversation_members : ""
    users ||--o{ messages : ""
    users ||--o{ audio_jobs : ""
    users ||--o{ plans : ""
    users ||--o{ meetings : ""
    users ||--o{ meeting_participants : ""
    users ||--o{ facts : ""
    users ||--o{ transcript_segments : "người nói"
    users ||--|| user_profiles : ""
    users ||--o{ usage_logs : ""

    conversations ||--o{ conversation_members : ""
    conversations ||--o{ messages : ""
    conversations ||--o{ facts : "phạm vi"
    messages ||--o| message_summaries : ""

    audio_jobs ||--o{ transcript_segments : ""
    audio_jobs ||--o{ audio_highlights : ""
    audio_jobs ||--o{ summary_items : ""

    plans ||--o{ plan_items : ""
    plans ||--o{ plan_sources : ""

    meetings ||--o{ meeting_participants : ""
    meetings ||--o{ meeting_notes : ""
    meetings ||--o{ meeting_messages : ""
    meetings ||--o{ transcript_segments : "nguồn thứ 2"

    summary_items }o..o{ citations : "đa hình"
    facts }o..o{ citations : "đa hình"
    transcript_segments }o..o{ citations : "đa hình"
```

---

## 10. Ba quyết định thiết kế đáng chú ý

**10.1 Quan hệ đa hình không dùng FK cứng.** `plan_sources`, `citations`, `facts` đều dùng cặp
`source_type` + `source_id`. Đánh đổi: mất ràng buộc toàn vẹn ở tầng DB, phải kiểm tra ở tầng
service. Đổi lại: thêm loại nguồn mới không cần migration — và Phase 2 chắc chắn sẽ thêm
(slide, tài liệu đính kèm).

**10.2 `facts.embedding` cho phép NULL.** Hệ thống chạy được bằng full-text thuần trong lúc
chờ dựng embedding worker. Cho phép bật RAG **dần dần** thay vì phải xong hết mới dùng được.

**10.3 `transcript_segments` có hai nguồn, ràng buộc bằng `CHECK`.** File MP3 điền `job_id`,
cuộc họp điền `meeting_id`; DB tự chặn trường hợp điền cả hai hoặc không điền gì. Chọn cách này
thay vì tách bảng riêng cho meeting — tách bảng thì phải nhân đôi Curator, Analyst, Critic và
`citations`.

**10.4 Soft delete chỉ ở `conversations` và `messages`.** Những bảng khác xoá thật. Lý do:
tin nhắn xoá nhầm là chuyện thường, còn transcript/fact thì xoá theo cascade của job cha.

---

## Đọc tiếp

- [06 — Lưu trữ & Schema](06-luu-tru-va-schema.md) — câu lệnh `CREATE TABLE` đầy đủ
- [database.md](../../database/database.md) — định nghĩa cột chi tiết 17 bảng có sẵn
- [10 — Phân tích Database](10-phan-tich-database.md) — bảng nào để làm gì, cột nào quan trọng
- [07 — Lộ trình](07-lo-trinh-trien-khai.md) — bước nào tạo bảng nào
