# Database Design — Phase 1

> **Trạng thái:** BẢN THIẾT KẾ (lập kế hoạch) — xem & duyệt trước khi code `src/db/`.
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
| pgvector | **Bật `CREATE EXTENSION vector` ngay Phase 1** | ✅ Nhưng CHƯA tạo bảng embeddings / chưa embedding dữ liệu — pipeline để Phase 2. |
| Theo dõi chi phí | Bảng `usage_logs` **tối giản (chỉ logging)** | ✅ Không dashboard/alert ở Phase 1. |

**Nhóm bảng theo module (build order của claude.md):**

1. 🔐 Auth → `users`, `oauth_accounts`, `refresh_tokens`
2. 💬 Nhắn tin → `conversations`, `conversation_members`, `messages`, `message_summaries`
3. 🎙️ Tóm tắt MP3 → `audio_jobs`, `transcript_segments`, `audio_highlights`
4. 🗂️ Lập kế hoạch → `plans`, `plan_items`, `plan_sources`
5. 📹 Meeting *(làm sau cùng)* → `meetings`, `meeting_participants`, `meeting_notes`
6. 🔎 Vận hành → `usage_logs` *(cross-cutting)*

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

    USERS ||--o{ USAGE_LOGS : "phát sinh chi phí"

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
        timestamptz created_at
        timestamptz completed_at
    }
    TRANSCRIPT_SEGMENTS {
        uuid id PK
        uuid job_id FK
        int chunk_index
        int start_ms
        int end_ms
        text text_raw "PhoWhisper trả về"
        text text_cleaned "sau khi LLM sửa lỗi"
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
        text recording_object_key
        timestamptz started_at
        timestamptz ended_at
    }
    MEETING_PARTICIPANTS {
        uuid meeting_id FK
        uuid user_id FK
        timestamptz joined_at
        timestamptz left_at
    }
    MEETING_NOTES {
        uuid id PK
        uuid meeting_id FK
        text content "note AI theo thời gian thực"
        timestamptz created_at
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
| created_at | timestamptz | NOT NULL | |
| completed_at | timestamptz | NULL | |

### `transcript_segments` — kết quả chia nhỏ + transcribe từng đoạn
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| job_id | uuid | FK → audio_jobs, NOT NULL | ON DELETE CASCADE |
| chunk_index | int | NOT NULL | thứ tự đoạn (chia ~10–15 phút để giảm tải RAM/xử lý song song PhoWhisper) |
| start_ms | int | NOT NULL | timestamp trong file gốc |
| end_ms | int | NOT NULL | |
| text_raw | text | NULL | **PhoWhisper** trả về |
| text_cleaned | text | NULL | **sau bước LLM hậu xử lý** (sửa lỗi giọng địa phương) |

- Index: `(job_id, chunk_index)` để ghép transcript theo thứ tự.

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
| left_at | timestamptz | NULL | |

- **PK kép (meeting_id, user_id)**.

### `meeting_notes` — AI take note real-time
| Cột | Kiểu | Ràng buộc | Ghi chú |
|---|---|---|---|
| id | uuid | PK | |
| meeting_id | uuid | FK → meetings, NOT NULL | ON DELETE CASCADE |
| content | text | NOT NULL | mảnh note AI sinh trong lúc họp |
| created_at | timestamptz | NOT NULL | note theo dòng thời gian |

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

---

## 8. Index quan trọng (hiệu năng)

| Bảng | Index | Lý do |
|---|---|---|
| users | UNIQUE(email) | login |
| oauth_accounts | UNIQUE(provider, provider_account_id) | tránh trùng tài khoản Google |
| refresh_tokens | (user_id), (token_hash) | tra cứu/thu hồi |
| conversation_members | (user_id) | list hội thoại của 1 user |
| messages | (conversation_id, created_at DESC) | load lịch sử phân trang |
| transcript_segments | (job_id, chunk_index) | ghép transcript đúng thứ tự |
| plan_items | (plan_id, order_index) | render đúng thứ tự |
| usage_logs | (user_id, created_at), (kind, created_at) | tổng hợp chi phí |

---

## 9. Migration & mapping sang code — ✅ ĐÃ HIỆN THỰC HÓA

Cấu trúc thực tế trong repo:

```
src/db/
├── __init__.py           # re-export Base, engine, SessionLocal, get_db
├── session.py            # engine, SessionLocal, Base, uuid_pk(), CreatedAtMixin/TimestampMixin, get_db
├── enums.py              # 10 Python Enum + helper pg_enum()
└── models/
    ├── __init__.py       # re-export 17 model (Alembic autogenerate cần cái này)
    ├── user.py           # users, oauth_accounts, refresh_tokens
    ├── chat.py           # conversations, conversation_members, messages, message_summaries
    ├── audio.py          # audio_jobs, transcript_segments, audio_highlights
    ├── plan.py           # plans, plan_items, plan_sources
    ├── meeting.py        # meetings, meeting_participants, meeting_notes  (làm sau)
    └── usage.py          # usage_logs

alembic.ini               # sqlalchemy.url để TRỐNG — env.py đọc DATABASE_URL từ .env
alembic/
├── env.py                # nạp Base.metadata + Settings; compare_type/compare_server_default
├── script.py.mako        # template migration (đã chỉnh cho hợp ruff)
└── versions/
    └── 20260802_1250_8a9d1cf05581_initial_schema_phase_1.py   # 17 bảng + 10 ENUM + pgvector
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
- Postgres **không tự xoá ENUM type** khi `DROP TABLE` → `downgrade()` có bước `DROP TYPE IF EXISTS ...` cho cả 10 enum (nhưng **không** gỡ extension `vector`).

- ORM: mọi model kế thừa `Base(DeclarativeBase)` trong `src/db/session.py`.
- **Lưu ý ranh giới tầng** (theo HUONG_DAN): ORM model ở `src/db/` **khác** Pydantic schema ở `src/models/`. Endpoint không import trực tiếp ORM — đi qua `services/`.

---

## 10. Trạng thái quyết định (chốt ở đợt review này)

| # | Vấn đề | Quyết định |
|---|---|---|
| 1 | Kiểu PK | ✅ **UUID** (`gen_random_uuid()`) toàn bộ bảng |
| 2 | pgvector ở Phase 1 | ✅ **Bật extension ngay**, CHƯA embedding dữ liệu → pipeline + bảng embeddings để Phase 2 |
| 3 | STT | ✅ **PhoWhisper self-host** (miễn phí, tiếng Việt) thay Whisper API; bỏ ràng buộc 25MB |
| 4 | Theo dõi chi phí | ✅ Bảng **`usage_logs` tối giản (chỉ logging)**, không dashboard/alert |

**Còn mở (không chặn việc bắt đầu code):**
- RQ hay Celery cho background job (mặc định đề xuất RQ cho đơn giản).
- Giới hạn thành viên/nhóm chat & người/cuộc họp → chỉ validation ở service, **không đổi schema**.
- Read receipt (đã đọc) — chưa có trong claude.md, chưa thêm. Nếu cần sau: bảng `message_reads`.
- Compute PhoWhisper self-host (GPU vs CPU trên Render) — vấn đề hạ tầng, không ảnh hưởng schema.

---

**Bước tiếp theo sau khi duyệt:** hiện thực hóa `src/db/session.py` + `src/db/enums.py` + `src/db/models/*` + migration Alembic đầu tiên (bật `vector`, tạo nhóm Auth → Nhắn tin theo build order).
