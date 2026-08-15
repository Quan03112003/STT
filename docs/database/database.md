# Database Design — Phase 1

> **Trạng thái:** ĐÃ HIỆN THỰC HÓA — **22 bảng** (17 nền tảng + 4 bộ nhớ AI + `meeting_messages`).
> Sơ đồ ER theo từng module dễ đọc hơn: [`docs/architecture/09-so-do-database.md`](../architecture/detail/09-so-do-database.md).
> **Nguồn:** bám sát `.claude/claude.md` (phạm vi Phase 1). Mọi thứ ngoài Phase 1 → không đưa vào đây.
> **DB:** PostgreSQL (Neon) · ORM: SQLAlchemy `DeclarativeBase` · Migration: Alembic.

---

## 0. Quy ước chung (đọc trước)

| Hạng mục | Quyết định | Ghi chú |
|---|---|---|
| Khóa chính (PK) | **`UUID`** (`gen_random_uuid()`) | ✅ ĐÃ CHỐT. PG13+ có sẵn `gen_random_uuid()`, không cần extension riêng. |
| Kiểu thời gian | `TIMESTAMPTZ` (UTC) | Luôn kèm timezone. |
| Cột chuẩn mỗi bảng | `created_at`, `updated_at` | `updated_at` tự cập nhật (trigger hoặc ORM `onupdate`). |
| Xóa dữ liệu | **Soft delete** ở `messages`, `conversations` (`deleted_at NULL`) | Các bảng khác xóa cứng. |
| File audio | DB **chỉ lưu `*_object_key`** (đường dẫn trên Cloudflare R2), **không lưu binary** | Xem mục 6 của claude.md. |
| Enum | Dùng **PostgreSQL ENUM type** (hoặc `VARCHAR + CHECK`) | Liệt kê ở [§7](#7-danh-sách-enum). |
| Tên bảng | số nhiều, `snake_case` | `users`, `conversation_members`… |
| STT | **PhoWhisper** (VinAI, self-host, tiếng Việt, miễn phí) | ✅ Thay Whisper API — không còn giới hạn 25MB. DB chỉ lưu transcript. |
| pgvector | **Bật `CREATE EXTENSION vector`** + cột `facts.embedding vector(1024)` | ✅ Cột cho phép `NULL` → chạy RAG bằng full-text trước, bật vector sau. |
| unaccent | **Bật `CREATE EXTENSION unaccent`** | Cho full-text tiếng Việt (bỏ dấu khi so khớp) ở `facts.tsv`. |
| Quan hệ đa hình | `source_type`/`claim_type` để **`text`, KHÔNG dùng ENUM** | Thêm loại nguồn mới (slide ở Phase 2) chỉ là thêm chuỗi, không cần migration. |
| Theo dõi chi phí | Bảng `usage_logs` **tối giản (chỉ logging)** | ✅ Không dashboard/alert ở Phase 1. |

**Nhóm bảng theo module (build order của claude.md):**

1. 🔐 Auth → `users`, `oauth_accounts`, `refresh_tokens`
2. 💬 Nhắn tin → `conversations`, `conversation_members`, `messages`, `message_summaries`
3. 🎙️ Tóm tắt MP3 → `audio_jobs`, `transcript_segments`, `audio_highlights`
4. 🗂️ Lập kế hoạch → `plans`, `plan_items`, `plan_sources`
5. 📹 Meeting *(Quân đang làm)* → `meetings`, `meeting_participants`, `meeting_notes`, `meeting_messages`
6. 🔎 Vận hành → `usage_logs` *(cross-cutting)*
7. 🧠 **Bộ nhớ AI** → `summary_items`, `citations`, `facts`, `user_profiles` — xem [§6.6](#66--module-bộ-nhớ-ai-trích-dẫn--rag)

---

## 1. Sơ đồ ER tổng quan

```mermaid
erDiagram
    USERS ||--o{ OAUTH_ACCOUNTS : "liên kết"
    USERS ||--o{ REFRESH_TOKENS : "phát hành"

    USERS ||--o{ CONVERSATION_MEMBERS : "tham gia"
    CONVERSATIONS ||--o{ CONVERSATION_MEMBERS : "gồm"
    CONVERSATIONS ||--o{ MESSAGES : "chứa"
    USERS ||--o{ MESSAGES : "gửi (nếu là người)"
    MESSAGES ||--o| MESSAGE_SUMMARIES : "tóm tắt riêng"

    USERS ||--o{ AUDIO_JOBS : "upload"
    AUDIO_JOBS ||--o{ TRANSCRIPT_SEGMENTS : "chia đoạn"
    AUDIO_JOBS ||--o{ AUDIO_HIGHLIGHTS : "cắt highlight"

    USERS ||--o{ PLANS : "sở hữu"
    PLANS ||--o{ PLAN_ITEMS : "gồm việc"
    PLANS ||--o{ PLAN_SOURCES : "nguồn dữ liệu"

    USERS ||--o{ MEETINGS : "chủ trì"
    MEETINGS ||--o{ MEETING_PARTICIPANTS : "có"
    USERS ||--o{ MEETING_PARTICIPANTS : "dự"
    MEETINGS ||--o{ MEETING_NOTES : "ghi chú AI"
    MEETINGS ||--o{ MEETING_MESSAGES : "chat trong phòng"
    MEETINGS ||--o{ TRANSCRIPT_SEGMENTS : "transcript cuộc họp"

    USERS ||--o{ USAGE_LOGS : "phát sinh chi phí"

    AUDIO_JOBS ||--o{ SUMMARY_ITEMS : "có các ý tóm tắt"
    USERS ||--o| USER_PROFILES : "có hồ sơ AI"
    USERS ||--o{ FACTS : "người phụ trách (owner)"
    CONVERSATIONS ||--o{ FACTS : "phạm vi quyền xem"
    USERS ||--o{ TRANSCRIPT_SEGMENTS : "người nói (chỉ ở meeting)"
    SUMMARY_ITEMS }o..o{ CITATIONS : "claim (đa hình)"
    FACTS }o..o{ CITATIONS : "claim (đa hình)"
    TRANSCRIPT_SEGMENTS }o..o{ CITATIONS : "nguồn (đa hình)"

    USERS {
        uuid id PK
        text email UK
        text password_hash "NULL nếu chỉ OAuth"
        text full_name
        text avatar_url
        enum role "admin | user"
        bool is_active
        timestamptz created_at
    }
    OAUTH_ACCOUNTS {
        uuid id PK
        uuid user_id FK
        enum provider "google"
        text provider_account_id
        timestamptz created_at
    }
    REFRESH_TOKENS {
        uuid id PK
        uuid user_id FK
        text token_hash "chỉ lưu hash"
        timestamptz expires_at
        timestamptz revoked_at "NULL nếu còn hiệu lực"
    }
    CONVERSATIONS {
        uuid id PK
        enum type "direct | group | assistant"
        text name "NULL cho direct/assistant"
        uuid created_by FK
        timestamptz created_at
        timestamptz deleted_at
    }
    CONVERSATION_MEMBERS {
        uuid conversation_id FK
        uuid user_id FK
        timestamptz joined_at
    }
    MESSAGES {
        uuid id PK
        uuid conversation_id FK
        uuid sender_id FK "NULL nếu AI gửi"
        enum sender_role "user | group_ai | assistant_ai"
        enum type "text | voice"
        text content "text hoặc transcript voice"
        text audio_object_key "R2, chỉ voice"
        int audio_duration_sec
        timestamptz created_at
        timestamptz deleted_at
    }
    MESSAGE_SUMMARIES {
        uuid id PK
        uuid message_id FK
        text summary_text
        timestamptz created_at
    }
    AUDIO_JOBS {
        uuid id PK
        uuid user_id FK
        text title
        enum status "pending | processing | done | error"
        text source_object_key "mp3 gốc trên R2"
        bigint file_size_bytes
        int duration_sec
        text summary_text "kết quả tóm tắt text"
        text highlight_object_key "audio highlight ghép"
        text error_message
        text progress_stage "vd: nhận dạng giọng nói (3/8)"
        timestamptz created_at
        timestamptz completed_at
    }
    TRANSCRIPT_SEGMENTS {
        uuid id PK
        uuid job_id FK "NULL nếu nguồn là cuộc họp"
        uuid meeting_id FK "NULL nếu nguồn là file MP3"
        int chunk_index "NULL với họp realtime"
        int start_ms
        int end_ms
        text text_raw "PhoWhisper trả về"
        text text_cleaned "sau khi LLM sửa lỗi"
        text speaker_label "NULL với MP3; có ở meeting"
        uuid speaker_user_id FK "NULL nếu không phải user hệ thống"
    }
    AUDIO_HIGHLIGHTS {
        uuid id PK
        uuid job_id FK
        int order_index
        int start_ms
        int end_ms
        text label
    }
    PLANS {
        uuid id PK
        uuid user_id FK
        text title
        enum status "draft | approved"
        timestamptz created_at
        timestamptz updated_at
    }
    PLAN_ITEMS {
        uuid id PK
        uuid plan_id FK
        text title
        text description
        int order_index
        date due_date
        bool is_done
    }
    PLAN_SOURCES {
        uuid id PK
        uuid plan_id FK
        enum source_type "audio_job | message"
        uuid source_id "id bảng nguồn"
    }
    MEETINGS {
        uuid id PK
        uuid host_id FK
        text title
        text room_name "phòng LiveKit"
        enum status "scheduled | live | ended"
        text password_hash "mật khẩu vào phòng"
        text recording_object_key
        timestamptz started_at "GỐC trục thời gian cuộc họp"
        timestamptz ended_at
    }
    MEETING_PARTICIPANTS {
        uuid meeting_id FK
        uuid user_id FK
        timestamptz joined_at
        timestamptz left_at "NULL = đang trong phòng"
        bool is_muted
        bool is_camera_off
    }
    MEETING_MESSAGES {
        uuid id PK
        uuid meeting_id FK
        uuid sender_id FK
        text content "chat trong lúc họp"
        timestamptz created_at
    }
    MEETING_NOTES {
        uuid id PK
        uuid meeting_id FK
        text content "note AI theo thời gian thực"
        timestamptz created_at
    }
    SUMMARY_ITEMS {
        uuid id PK
        uuid job_id FK
        int order_index
        text topic
        text content
        real confidence "Critic hạ nếu bằng chứng yếu"
        timestamptz created_at
    }
    CITATIONS {
        uuid id PK
        text claim_type "summary_item / fact / chat_answer"
        uuid claim_id "đa hình, không FK cứng"
        text source_type "transcript_segment / message"
        uuid source_id "đa hình, không FK cứng"
        text quote "nguyên văn câu gốc"
        int start_ms "NULL nếu nguồn là tin nhắn text"
        int end_ms
        timestamptz created_at
    }
    FACTS {
        uuid id PK
        enum type "decision / commitment / open_question / risk / info"
        text content "1 ý trọn vẹn tự đứng được"
        uuid owner_user_id FK "NULL được"
        date due_date
        real confidence
        text source_type "audio_job / message / meeting"
        uuid source_id "đa hình"
        uuid conversation_id FK "lọc quyền — PHẢI lọc trong SQL"
        vector embedding "1024 chiều, NULL được"
        tsvector tsv "full-text tiếng Việt"
        timestamptz created_at
    }
    USER_PROFILES {
        uuid user_id PK
        text role_note "vd: phụ trách STT"
        text_array interests
        text tone "ngắn gọn / chi tiết"
        timestamptz updated_at
    }
    USAGE_LOGS {
        uuid id PK
        uuid user_id FK
        enum kind "stt | llm"
        text provider "phowhisper | openrouter"
        int audio_seconds "cho STT"
        int input_tokens "cho LLM"
        int output_tokens "cho LLM"
        numeric cost_usd "ước tính; 0 nếu self-host"
        timestamptz created_at
    }
```

---

## 2. 🔐 Module Auth

### `users`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| email | text | UNIQUE, NOT NULL | lowercase khi lưu |
| password_hash | text | NULL | `NULL` nếu user chỉ đăng nhập Google (chưa đặt mật khẩu). Hash bằng bcrypt/argon2 |
| full_name | text | NOT NULL | |
| avatar_url | text | NULL | lấy từ Google hoặc user upload |
| role | enum `user_role` | NOT NULL, default `user` | `admin` \| `user` (cấp hệ thống) |
| is_active | bool | NOT NULL, default true | khóa tài khoản = false |
| created_at | timestamptz | NOT NULL | |
| updated_at | timestamptz | NOT NULL | |

### `oauth_accounts` — liên kết Google OAuth với user
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| user_id | uuid | FK → users, NOT NULL | ON DELETE CASCADE |
| provider | enum `oauth_provider` | NOT NULL | Phase 1: chỉ `google` |
| provider_account_id | text | NOT NULL | `sub` của Google |
| created_at | timestamptz | NOT NULL | |

- **UNIQUE (provider, provider_account_id)** — 1 tài khoản Google chỉ gắn 1 user.

### `refresh_tokens` — hỗ trợ rotation + thu hồi
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| user_id | uuid | FK → users, NOT NULL | ON DELETE CASCADE |
| token_hash | text | NOT NULL | **chỉ lưu hash** (SHA-256), không lưu token gốc |
| expires_at | timestamptz | NOT NULL | 7–30 ngày |
| revoked_at | timestamptz | NULL | set khi logout / rotate |
| user_agent | text | NULL | (tùy chọn) audit thiết bị |
| created_at | timestamptz | NOT NULL | |

> Access token **không lưu DB** (stateless JWT, giữ trong memory ở FE). Refresh token nằm httpOnly cookie, DB chỉ giữ hash để kiểm tra/thu hồi.

---

## 3. 💬 Module Nhắn tin

**Ý tưởng mô hình hóa:** gộp cả 3 loại hội thoại vào 1 bảng `conversations` phân biệt bằng `type`:
- `direct` — chat 1-1 giữa 2 người (2 dòng trong `conversation_members`).
- `group` — nhóm nhiều người, **có AI riêng** (ngữ cảnh giới hạn trong lịch sử nhóm).
- `assistant` — **chatbot bên phải** (trợ lý tổng quát, độc lập): 1 user + AI.

AI cũng "gửi" tin nhắn → lưu chung ở `messages`, phân biệt bằng `sender_role`. Khi AI gửi thì `sender_id = NULL`.

### `conversations`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| type | enum `conversation_type` | NOT NULL | `direct` \| `group` \| `assistant` |
| name | text | NULL | tên nhóm; NULL với direct/assistant |
| created_by | uuid | FK → users | người tạo |
| created_at | timestamptz | NOT NULL | |
| deleted_at | timestamptz | NULL | soft delete |

### `conversation_members`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| conversation_id | uuid | FK → conversations | ON DELETE CASCADE |
| user_id | uuid | FK → users | ON DELETE CASCADE |
| joined_at | timestamptz | NOT NULL | |

- **PK kép (conversation_id, user_id)**. Phase 1 chưa cần role owner/member trong nhóm (để Phase 2).

### `messages`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| conversation_id | uuid | FK → conversations, NOT NULL | |
| sender_id | uuid | FK → users, NULL | NULL khi AI gửi |
| sender_role | enum `message_sender_role` | NOT NULL | `user` \| `group_ai` \| `assistant_ai` |
| type | enum `message_type` | NOT NULL | `text` \| `voice` |
| content | text | NULL | text tin nhắn; với voice = **transcript PhoWhisper** |
| audio_object_key | text | NULL | R2 key file voice (chỉ khi `type=voice`) |
| audio_duration_sec | int | NULL | |
| created_at | timestamptz | NOT NULL | |
| deleted_at | timestamptz | NULL | soft delete |

- Index: `(conversation_id, created_at DESC)` để load lịch sử nhanh.
- Voice message transcribe qua **PhoWhisper** → điền `content` để phục vụ tóm tắt/tìm kiếm về sau.

### `message_summaries` — tóm tắt riêng 1 tin nhắn (theo yêu cầu người dùng)
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| message_id | uuid | FK → messages, NOT NULL, UNIQUE | 1 tin ↔ 1 tóm tắt |
| summary_text | text | NOT NULL | LLM (OpenRouter) sinh |
| created_at | timestamptz | NOT NULL | |

> Áp dụng cho cả text lẫn voice message (mục 5.2 claude.md).

---

## 4. 🎙️ Module Tóm tắt cuộc họp từ MP3

Xử lý **bất đồng bộ** (Celery/RQ). `audio_jobs` là 1 "job", trạng thái cập nhật dần cho FE hiển thị. STT dùng **PhoWhisper self-host** (không giới hạn 25MB).

### `audio_jobs`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| user_id | uuid | FK → users, NOT NULL | |
| title | text | NOT NULL | tên do user đặt |
| status | enum `audio_job_status` | NOT NULL, default `pending` | `pending`→`processing`→`done`/`error` |
| source_object_key | text | NOT NULL | mp3 gốc trên R2 (≤500MB) |
| file_size_bytes | bigint | NULL | |
| duration_sec | int | NULL | |
| summary_text | text | NULL | **kết quả tóm tắt dạng text** |
| highlight_object_key | text | NULL | **audio highlight** (ffmpeg cắt+ghép đoạn gốc, không TTS) |
| error_message | text | NULL | điền khi `status=error` |
| progress_stage | text | NULL | bước đang chạy, vd `nhận dạng giọng nói (3/8)` — FE hiện tiến trình thật thay vì thanh loading câm |
| created_at | timestamptz | NOT NULL | |
| completed_at | timestamptz | NULL | |

### `transcript_segments` — kết quả chia nhỏ + transcribe từng đoạn
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| job_id | uuid | FK → audio_jobs, **NULL** | có giá trị khi nguồn là file MP3 (module 5.1) |
| meeting_id | uuid | FK → meetings, **NULL** | có giá trị khi nguồn là cuộc họp (module 5.4) |
| chunk_index | int | **NULL** | thứ tự đoạn khi chia nhỏ file MP3; họp realtime để NULL |
| start_ms | int | NOT NULL | timestamp trong file gốc |
| end_ms | int | NOT NULL | |
| text_raw | text | NULL | **PhoWhisper** trả về |
| text_cleaned | text | NULL | **sau bước LLM hậu xử lý** (sửa lỗi giọng địa phương) |
| speaker_label | varchar(255) | NULL | tên hiển thị người nói |
| speaker_user_id | uuid | FK → users, NULL, ON DELETE SET NULL | chỉ có khi người nói là user hệ thống |

- Index: `(job_id, chunk_index)` ghép transcript MP3 theo thứ tự; `(meeting_id, start_ms)` cho cuộc họp.
- **Ràng buộc `CHECK ck_transcript_segments_one_source`**: `(job_id IS NOT NULL) <> (meeting_id IS NOT NULL)`

**Hai nguồn, một bảng** (migration `d7e9a3c25b18` — phương án A):

| Nguồn | `job_id` | `meeting_id` | `chunk_index` | `speaker_label` |
|---|---|---|---|---|
| Upload MP3 (5.1) | có | NULL | 0,1,2… | NULL |
| Cuộc họp LiveKit (5.4) | NULL | có | NULL | tên người nói |

> Dùng chung bảng thay vì tạo `meeting_transcript_segments` riêng: toàn bộ tầng agent
> (Curator → Analyst → Critic) và bảng `citations` đọc `transcript_segments`. Tách bảng thì
> phải nhân đôi tất cả. `CHECK` để DB tự chặn đoạn không thuộc về gì, hoặc thuộc cả hai.

**Về nhãn người nói** (2 cột cuối):

| Nguồn | `speaker_label` | Vì sao |
|---|---|---|
| File MP3 (module này) | **luôn NULL** | 1 luồng audio trộn sẵn; Phase 1 KHÔNG làm speaker diarization |
| Cuộc họp hệ thống (§6) | tên hiển thị | LiveKit cho **mỗi người 1 track riêng** → biết chắc chắn, không phải đoán |

> Quy tắc hiển thị: chỉ hiện tên khi `speaker_label IS NOT NULL`. Đừng để LLM đoán tên từ ngữ
> cảnh — gán sai lời cho người khác là kiểu sai tệ nhất trong biên bản họp.

### `audio_highlights` — các đoạn LLM chọn là "ý chính" để cắt audio
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| job_id | uuid | FK → audio_jobs, NOT NULL | ON DELETE CASCADE |
| order_index | int | NOT NULL | thứ tự trong bản highlight |
| start_ms | int | NOT NULL | mốc cắt trong file gốc |
| end_ms | int | NOT NULL | |
| label | text | NULL | nhãn ngắn cho đoạn (tùy chọn) |

> `highlight_object_key` (file ghép cuối) nằm ở `audio_jobs`; bảng này lưu **danh sách mốc** ffmpeg dùng để cắt.

---

## 5. 🗂️ Module Lập kế hoạch AI

AI đề xuất kế hoạch từ dữ liệu **đã có** (tóm tắt MP3 + tin nhắn). User xem/sửa trước khi áp dụng → dùng `status = draft | approved`.

### `plans`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| user_id | uuid | FK → users, NOT NULL | |
| title | text | NOT NULL | |
| status | enum `plan_status` | NOT NULL, default `draft` | `draft`→`approved` |
| created_at | timestamptz | NOT NULL | |
| updated_at | timestamptz | NOT NULL | |

### `plan_items` — từng đầu việc trong kế hoạch
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| plan_id | uuid | FK → plans, NOT NULL | ON DELETE CASCADE |
| title | text | NOT NULL | |
| description | text | NULL | |
| order_index | int | NOT NULL | thứ tự hiển thị |
| due_date | date | NULL | |
| is_done | bool | NOT NULL, default false | |

### `plan_sources` — truy vết nguồn dữ liệu AI dựa vào (polymorphic)
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| plan_id | uuid | FK → plans, NOT NULL | ON DELETE CASCADE |
| source_type | enum `plan_source_type` | NOT NULL | `audio_job` \| `message` |
| source_id | uuid | NOT NULL | id ở bảng tương ứng (không đặt FK cứng vì đa hình) |

---

## 6. 📹 Module Meeting (làm SAU CÙNG)

> ⚠️ **Schema đề xuất — CHỐT LẠI khi bắt đầu implement** (phụ thuộc quyết định LiveKit self-host vs Cloud). Đưa vào đây cho đủ bức tranh, có thể chưa tạo migration ở đợt đầu.

### `meetings`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| host_id | uuid | FK → users, NOT NULL | người chủ trì |
| title | text | NOT NULL | |
| room_name | text | UNIQUE | định danh phòng LiveKit |
| password_hash | text | NULL | mật khẩu vào phòng (migration `b2c8e4f91a03`) |
| status | enum `meeting_status` | NOT NULL | `scheduled` \| `live` \| `ended` |
| recording_object_key | text | NULL | bản ghi âm trên R2 (xem lại/tóm tắt sau) |
| started_at | timestamptz | NULL | |
| ended_at | timestamptz | NULL | |
| created_at | timestamptz | NOT NULL | |

### `meeting_participants`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| meeting_id | uuid | FK → meetings | ON DELETE CASCADE |
| user_id | uuid | FK → users | |
| joined_at | timestamptz | NOT NULL | |
| left_at | timestamptz | NULL | `NULL` = đang trong phòng |
| is_muted | bool | NOT NULL, default `false` | trạng thái mic |
| is_camera_off | bool | NOT NULL, default `false` | trạng thái camera |

- **PK kép (meeting_id, user_id)**.

### `meeting_notes` — AI take note real-time
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| meeting_id | uuid | FK → meetings, NOT NULL | ON DELETE CASCADE |
| content | text | NOT NULL | mảnh note AI sinh trong lúc họp |
| created_at | timestamptz | NOT NULL | note theo dòng thời gian |

---

### `meeting_messages` — chat trong lúc họp *(Quân, migration `b2c8e4f91a03`)*
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| meeting_id | uuid | FK → meetings, NOT NULL | ON DELETE CASCADE |
| sender_id | uuid | FK → users, NOT NULL | ON DELETE CASCADE |
| content | text | NOT NULL | nội dung tin nhắn |
| created_at | timestamptz | NOT NULL | |

- Index: `(meeting_id, created_at)` để tải lịch sử chat theo thời gian.

> Khác `messages` (module Nhắn tin): đây là chat **trong phòng họp**, vòng đời gắn với cuộc
> họp, không thuộc `conversations` nào.

---

## 6.5. 🔎 Theo dõi chi phí — `usage_logs` (tối giản)

Chỉ **ghi log** mỗi lần gọi STT/LLM để cộng dồn chi phí sau này. **Không** dashboard/cảnh báo/giới hạn ở Phase 1 (theo quyết định đã chốt).

### `usage_logs`
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| user_id | uuid | FK → users, NULL | ai phát sinh (NULL nếu job hệ thống) |
| kind | enum `usage_kind` | NOT NULL | `stt` \| `llm` |
| provider | text | NOT NULL | ví dụ `phowhisper`, `openrouter` |
| model | text | NULL | tên model cụ thể (vd `PhoWhisper-large`, model OpenRouter) |
| audio_seconds | int | NULL | dùng cho `stt` |
| input_tokens | int | NULL | dùng cho `llm` |
| output_tokens | int | NULL | dùng cho `llm` |
| cost_usd | numeric(10,4) | NULL | ước tính; PhoWhisper self-host có thể để `0` (chỉ tốn compute) |
| ref_type | text | NULL | (tùy chọn) loại đối tượng liên quan: `audio_job`/`message`/`meeting` |
| ref_id | uuid | NULL | (tùy chọn) id đối tượng liên quan |
| created_at | timestamptz | NOT NULL | |

- Index: `(user_id, created_at)`, `(kind, created_at)` để tổng hợp chi phí theo user/loại.

---

## 6.6. 🧠 Module Bộ nhớ AI (trích dẫn + RAG)

Bốn bảng phục vụ tầng hiểu: mỗi câu AI nói ra đều **chỉ được về nguồn**, và mọi thứ đã trích
ra được **tích luỹ lại** để trả lời câu hỏi/lập kế hoạch về sau.
Thiết kế đầy đủ: [`docs/architecture/`](docs/architecture/).

### `summary_items` — từng ý trong bản tóm tắt
`audio_jobs.summary_text` chỉ giữ đoạn mở đầu 3–5 câu; **từng ý tách riêng ở đây** để gắn được trích dẫn cho mỗi ý.

| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| job_id | uuid | FK → audio_jobs, NOT NULL | ON DELETE CASCADE |
| order_index | int | NOT NULL | thứ tự hiển thị |
| topic | text | NULL | chủ đề của ý |
| content | text | NOT NULL | nội dung ý tóm tắt |
| confidence | real | NOT NULL, default `1.0` | Critic hạ xuống khi bằng chứng yếu; `< 1.0` → FE gắn nhãn "AI suy luận" |
| created_at | timestamptz | NOT NULL | |

- Index: `(job_id, order_index)`.

### `citations` — nối claim về nguồn *(đa hình)*
Dùng chung cho **cả 2 cấp trích dẫn**: cấp 1 hiển thị `quote`, cấp 2 dùng `start_ms`/`end_ms` để phát lại đúng đoạn audio gốc.

| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| claim_type | varchar(32) | NOT NULL | `summary_item` \| `fact` \| `chat_answer` |
| claim_id | uuid | NOT NULL | **không FK cứng** (đa hình) |
| source_type | varchar(32) | NOT NULL | `transcript_segment` \| `message` |
| source_id | uuid | NOT NULL | **không FK cứng** (đa hình) |
| quote | text | NOT NULL | nguyên văn câu gốc — hiển thị ở trích dẫn cấp 1 |
| start_ms | int | NULL | NULL khi nguồn là tin nhắn text |
| end_ms | int | NULL | |
| created_at | timestamptz | NOT NULL | |

- Index: `(claim_type, claim_id)` lấy trích dẫn của 1 ý; `(source_type, source_id)` tra ngược.

### `facts` — bộ nhớ dạng sự kiện *(nền của RAG)*
Mỗi bản ghi là **1 ý trọn vẹn, tự đứng được** khi tách khỏi ngữ cảnh. RAG embed bảng này, **KHÔNG** chunk transcript rồi embed: hội thoại nhiều người mà cắt theo số từ thì mỗi chunk lẫn nhiều người, nhiều chủ đề → truy hồi rất nhiễu.

| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| type | enum `fact_type` | NOT NULL | `decision` \| `commitment` \| `open_question` \| `risk` \| `info` |
| content | text | NOT NULL | 1 ý trọn vẹn |
| owner_user_id | uuid | FK → users, NULL, ON DELETE SET NULL | người chịu trách nhiệm; NULL khi chưa map được tên sang user |
| due_date | date | NULL | hạn, nếu có nhắc tới |
| confidence | real | NOT NULL, default `1.0` | Critic hạ khi bằng chứng yếu |
| source_type | varchar(32) | NOT NULL | `audio_job` \| `message` \| `meeting` |
| source_id | uuid | NOT NULL | **không FK cứng** (đa hình) |
| conversation_id | uuid | FK → conversations, NULL, ON DELETE CASCADE | **phạm vi quyền xem** |
| embedding | vector(1024) | NULL | NULL được → chạy full-text trước, bật vector sau |
| tsv | tsvector | NULL | điền bằng trigger `to_tsvector('simple', unaccent(content))` |
| created_at | timestamptz | NOT NULL | |

- Index: `(conversation_id, created_at)`, `(owner_user_id, due_date)`, `(source_type, source_id)`,
  **HNSW** `(embedding vector_cosine_ops)`, **GIN** `(tsv)`.

> ⚠️ **`conversation_id` phải được lọc NGAY TRONG CÂU SQL**, không lọc sau khi lấy kết quả.
> Người dùng không được thấy fact từ nhóm chat họ không tham gia — đây là lỗi bảo mật, không
> phải lỗi chất lượng.

> Trigger cập nhật `tsv` **chưa tạo** — dựng ở bước làm RAG full-text. Hiện cột luôn NULL, không ảnh hưởng gì.

### `user_profiles` — hồ sơ cá nhân hoá *(dùng ở bước Personalizer, làm sau)*
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| user_id | uuid | PK, FK → users, ON DELETE CASCADE | 1 user ↔ 1 hồ sơ |
| role_note | text | NULL | vd `phụ trách STT` |
| interests | text[] | NULL | chủ đề quan tâm, tích luỹ dần |
| tone | varchar(32) | NULL | `ngắn gọn` \| `chi tiết` |
| updated_at | timestamptz | NOT NULL | |

---

## 7. Danh sách ENUM

| Enum type | Giá trị | Dùng ở |
|---|---|---|
| `user_role` | `admin`, `user` | users.role |
| `oauth_provider` | `google` | oauth_accounts.provider |
| `conversation_type` | `direct`, `group`, `assistant` | conversations.type |
| `message_sender_role` | `user`, `group_ai`, `assistant_ai` | messages.sender_role |
| `message_type` | `text`, `voice` | messages.type |
| `audio_job_status` | `pending`, `processing`, `done`, `error` | audio_jobs.status |
| `plan_status` | `draft`, `approved` | plans.status |
| `plan_source_type` | `audio_job`, `message` | plan_sources.source_type |
| `meeting_status` | `scheduled`, `live`, `ended` | meetings.status |
| `usage_kind` | `stt`, `llm` | usage_logs.kind |
| `fact_type` | `decision`, `commitment`, `open_question`, `risk`, `info` | facts.type |

**Cố ý KHÔNG dùng ENUM** (để `varchar`, giá trị hợp lệ khai báo ở `src/db/enums.py` dạng `StrEnum` để dùng trong code):

| Cột | Giá trị hiện có | Vì sao không ENUM |
|---|---|---|
| `citations.claim_type` | `summary_item`, `fact`, `chat_answer` | Thêm loại claim mới không cần migration |
| `citations.source_type` | `transcript_segment`, `message` | Phase 2 sẽ thêm `slide_frame` |
| `facts.source_type` | `audio_job`, `message`, `meeting` | Như trên |

---

## 8. Index quan trọng (hiệu năng)

| Bảng | Index | Lý do |
|---|---|---|
| users | UNIQUE(email) | login |
| oauth_accounts | UNIQUE(provider, provider_account_id) | tránh trùng tài khoản Google |
| refresh_tokens | (user_id), (token_hash) | tra cứu/thu hồi |
| conversation_members | (user_id) | list hội thoại của 1 user |
| messages | (conversation_id, created_at DESC) | load lịch sử phân trang |
| transcript_segments | (job_id, chunk_index) | ghép transcript MP3 đúng thứ tự |
| transcript_segments | (meeting_id, start_ms) | transcript cuộc họp theo dòng thời gian |
| transcript_segments | CHECK một nguồn | chặn đoạn không thuộc về gì / thuộc cả hai |
| meeting_messages | (meeting_id, created_at) | tải lịch sử chat trong phòng |
| plan_items | (plan_id, order_index) | render đúng thứ tự |
| usage_logs | (user_id, created_at), (kind, created_at) | tổng hợp chi phí |
| summary_items | (job_id, order_index) | render đúng thứ tự ý tóm tắt |
| citations | (claim_type, claim_id) | lấy trích dẫn của 1 ý |
| citations | (source_type, source_id) | tra ngược: đoạn này bị trích ở đâu |
| facts | (conversation_id, created_at) | truy hồi trong phạm vi 1 nhóm |
| facts | (owner_user_id, due_date) | Personalizer: việc của tôi, sắp đến hạn |
| facts | **HNSW** (embedding vector_cosine_ops) | vector search (chỉ Postgres) |
| facts | **GIN** (tsv) | full-text tiếng Việt (chỉ Postgres) |

---

## 9. Migration & mapping sang code — ✅ ĐÃ HIỆN THỰC HÓA

Cấu trúc thực tế trong repo:

```
src/db/
├── __init__.py           # re-export Base, engine, SessionLocal, get_db
├── session.py            # engine, SessionLocal, Base, uuid_pk(), CreatedAtMixin/TimestampMixin, get_db
├── enums.py              # 14 Python Enum + helper pg_enum()
└── models/
    ├── __init__.py       # re-export 22 model (Alembic autogenerate cần cái này)
    ├── user.py           # users, oauth_accounts, refresh_tokens
    ├── chat.py           # conversations, conversation_members, messages, message_summaries
    ├── audio.py          # audio_jobs, transcript_segments, audio_highlights
    ├── ai_memory.py      # summary_items, citations, facts, user_profiles
    ├── plan.py           # plans, plan_items, plan_sources
    ├── meeting.py        # meetings, meeting_participants, meeting_notes, meeting_messages
    └── usage.py          # usage_logs

alembic.ini               # sqlalchemy.url để TRỐNG — env.py đọc DATABASE_URL từ .env
alembic/
├── env.py                # nạp Base.metadata + Settings; compare_type/compare_server_default
├── script.py.mako        # template migration (đã chỉnh cho hợp ruff)
└── versions/
    ├── 20260802_1250_8a9d1cf05581_initial_schema_phase_1.py   # 17 bảng + 10 ENUM + pgvector
    ├── 20260806_1040_b2c8e4f91a03_meeting_password_messages.py # Quân: password, mic/cam, meeting_messages
    ├── 20260806_1200_b3c7e1a94f22_add_speaker_to_transcript_segments.py
    ├── 20260806_1400_c5d8f2b16e07_add_ai_memory_tables.py     # 4 bảng AI + progress_stage
    └── 20260807_1100_d7e9a3c25b18_transcript_segments_meeting_source.py  # phương án A
```

**Lệnh dùng hằng ngày** (hoặc `make migrate`, `make migration m="..."`, `make downgrade`, `make migrate-sql`):

```bash
alembic upgrade head                      # áp lên DB trong DATABASE_URL
alembic revision --autogenerate -m "..."  # sinh migration mới sau khi sửa model
alembic downgrade -1                      # lùi 1 bước
alembic upgrade head --sql                # chỉ in SQL, KHÔNG kết nối DB (review trước khi chạy trên Neon)
alembic check                             # model và migration đã khớp chưa
```

**Ghi chú kỹ thuật của migration đầu tiên:**

- Bật extension trước khi tạo bảng (chỉ chạy khi dialect là Postgres):
  ```sql
  CREATE EXTENSION IF NOT EXISTS vector;   -- pgvector: bật sẵn Phase 1, CHƯA dùng
  ```
  > pgvector chỉ bật extension; **chưa tạo bảng embeddings, chưa embedding dữ liệu** — để dành pipeline cho Phase 2.
- **UUID sinh ở tầng Python** (`default=uuid.uuid4`) thay vì `server_default=gen_random_uuid()`, để model/migration chạy được cả trên SQLite khi viết test; cột trên Postgres vẫn là kiểu `UUID`.
- `created_at`/`updated_at` dùng `sa.func.now()` → compile ra `now()` trên Postgres, `CURRENT_TIMESTAMP` trên SQLite.
- Postgres **không tự xoá ENUM type** khi `DROP TABLE` → `downgrade()` có bước `DROP TYPE IF EXISTS ...` (nhưng **không** gỡ extension `vector`).

**Ghi chú của 2 migration sau:**

- `b3c7e1a94f22` dùng `op.batch_alter_table()` chứ không phải `op.create_foreign_key()`:
  SQLite **không hỗ trợ** `ALTER ... ADD CONSTRAINT`, mà SQLite là DB dùng khi chạy test cục bộ.
  Batch mode chạy được cả hai (Postgres `ALTER` thẳng, SQLite copy-and-move).
- `c5d8f2b16e07` có nhánh `if _is_postgres()` cho các kiểu chỉ Postgres mới có
  (`vector`, `tsvector`, `text[]`) — trên SQLite chúng thành `TEXT`. Model dùng
  `.with_variant(Text(), "sqlite")` để khớp.
- Index **HNSW** và **GIN** tạo bằng `op.execute()` raw SQL, chỉ trên Postgres.
- Cột `confidence` khai báo `server_default="1.0"` ở **cả model lẫn migration** — nếu chỉ đặt
  `default=1.0` phía Python thì `alembic check` sẽ báo lệch mãi.

- ORM: mọi model kế thừa `Base(DeclarativeBase)` trong `src/db/session.py`.
- **Lưu ý ranh giới tầng** (theo HUONG_DAN): ORM model ở `src/db/` **khác** Pydantic schema ở `src/models/`. Endpoint không import trực tiếp ORM — đi qua `services/`.

---

## 10. Trạng thái quyết định (chốt ở đợt review này)

| # | Vấn đề | Quyết định |
|---|---|---|
| 1 | Kiểu PK | ✅ **UUID** (`gen_random_uuid()`) toàn bộ bảng |
| 2 | pgvector ở Phase 1 | ✅ **Bật extension + tạo cột `facts.embedding`** (NULL được). Pipeline embedding bật sau, RAG chạy full-text trước |
| 5 | Bộ nhớ AI | ✅ **4 bảng**: `summary_items`, `citations`, `facts`, `user_profiles` |
| 6 | Nhãn người nói | ✅ 2 cột ở `transcript_segments`; **KHÔNG** làm speaker diarization ở Phase 1 — meeting dùng per-track của LiveKit |
| 7 | Quan hệ đa hình | ✅ `source_type`/`claim_type` để **`text`**, không ENUM, để Phase 2 thêm nguồn mới không cần migration |
| 3 | STT | ✅ **PhoWhisper self-host** (miễn phí, tiếng Việt) thay Whisper API; bỏ ràng buộc 25MB |
| 4 | Theo dõi chi phí | ✅ Bảng **`usage_logs` tối giản (chỉ logging)**, không dashboard/alert |

**Còn mở (không chặn việc bắt đầu code):**
- RQ hay Celery cho background job (mặc định đề xuất RQ cho đơn giản).
- Giới hạn thành viên/nhóm chat & người/cuộc họp → chỉ validation ở service, **không đổi schema**.
- Read receipt (đã đọc) — chưa có trong claude.md, chưa thêm. Nếu cần sau: bảng `message_reads`.
- Compute PhoWhisper self-host (GPU vs CPU trên Render) — vấn đề hạ tầng, không ảnh hưởng schema.

---

**Trạng thái hiện tại:** toàn bộ 22 bảng đã có model + migration, `alembic check` sạch.

> ⚠️ **Chuỗi migration là tuyến tính**: migration của Quân (`b2c8e4f91a03`) nằm **dưới** 3
> migration của develop. Nhánh nào thêm migration mới phải nối sau `d7e9a3c25b18`, nếu
> không alembic sẽ có 2 head và `upgrade` báo lỗi.

**Việc còn lại với DB** (làm theo lộ trình ở [`docs/architecture/07-lo-trinh-trien-khai.md`](../architecture/detail/07-lo-trinh-trien-khai.md)):

| Việc | Khi nào |
|---|---|
| Trigger cập nhật `facts.tsv` | Bước 8 — RAG full-text |
| Backfill `facts.embedding` | Bước 9 — bật vector |
| ~~Chốt lại schema module Meeting~~ | ✅ xong — phương án A (`d7e9a3c25b18`) |
