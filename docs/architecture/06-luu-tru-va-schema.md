# 06 — Lưu trữ & schema

> 27 bảng, cái nào là nguồn sự thật, file nằm ở đâu.
>
> ⬅️ [05](05-rag-va-truy-hoi.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [07](07-trien-khai.md)

Sơ đồ chi tiết từng cột: [`docs/database/`](../database/README.md).

---

## 1. Ba kho, ba vai trò

| Kho | Giữ gì | Vì sao chỗ đó |
|---|---|---|
| **PostgreSQL (Neon)** | Toàn bộ dữ liệu nghiệp vụ + vector | pgvector cho phép truy hồi lai ngay trong SQL, không cần vector DB riêng |
| **Cloudflare R2** | Audio gốc, ghi âm họp, mẫu `.docx` | Miễn phí egress — audio được nghe lại nhiều lần; S3 tính tiền mỗi lượt tải |
| **Redis** | Hàng đợi RQ, pub/sub WebSocket, Stream STT | Dữ liệu tạm, mất được |

Đĩa server **không** là nguồn sự thật: `data/meeting_recordings/` chỉ là bộ đệm, redeploy là mất.

## 2. Nhóm bảng

**Người dùng & phiên** — `users` · `refresh_tokens` · `oauth_accounts` · `user_profiles` · `persons`

**Hội thoại** — `conversations` · `conversation_members` · `messages` · `message_summaries`

**Audio** — `audio_jobs` · `transcript_segments` · `audio_highlights`

**Họp** — `meetings` · `meeting_participants` · `meeting_messages` · `meeting_notes` · `meeting_invites`

**Bộ nhớ AI** — `facts` · `summary_items` · `citations`

**Sinh tài liệu** — `contract_templates` · `template_fields` · `filled_documents` ·
`filled_document_fields` · `filled_document_field_candidates`

**Vận hành** — `agent_invocations` · `usage_logs`

## 3. Bốn bảng AI đọc/ghi

Tách khỏi dữ liệu nghiệp vụ thuần vì vòng đời khác hẳn: xoá tin nhắn không được xoá fact đã
rút ra từ nó.

| Bảng | Vai trò |
|---|---|
| `facts` | Bộ nhớ sự kiện — **embed cái này** |
| `summary_items` | Từng ý trong tóm tắt (`audio_jobs.summary_text` chỉ giữ đoạn mở đầu) |
| `citations` | Nối mỗi ý/fact về câu gốc + mili-giây |
| `user_profiles` | Hồ sơ cá nhân hoá |

## 4. Ràng buộc phải nhớ

**`EMBEDDING_DIM = 1024`** (`src/db/models/ai_memory.py`). Đổi model embedding sang số chiều
khác thì **phải migration cột + dựng lại index**, không phải đổi biến môi trường là xong.

**Đa hình không có FK cứng.** `citations.claim_id` / `source_id` trỏ nhiều bảng. Toàn vẹn
kiểm ở tầng service. Đổi lại thêm loại nguồn mới không cần migration.

**Kiểu chỉ có trên Postgres** (`Vector`, `TSVECTOR`, `ARRAY`) đều khai `.with_variant(Text(), "sqlite")`
để test cục bộ chạy được. Hệ quả: **hai test trong `test_audio_pipeline_facts.py` fail trên
SQLite** vì `facts.embedding` nhận `list` — lỗi có sẵn, không phải hồi quy.

**`facts.needs_review`** là ACL truy hồi, không phải cờ hiển thị. Xem [05](05-rag-va-truy-hoi.md) §3.

## 5. Migration

Alembic, một head. Kiểm trước khi đụng schema:

```bash
.venv/bin/alembic heads      # phải khớp alembic_version trong DB
.venv/bin/alembic upgrade head
```

`meetings.mode` ánh xạ vào cột **`meeting_mode`** — viết SQL thô theo tên thuộc tính Python
sẽ báo `column "mode" does not exist`.

## 6. Múi giờ

DB lưu **UTC** (`timestamptz`). Chỉ đổi sang giờ hiển thị ở **mép ngoài**, qua
`settings.display_timezone` (mặc định `Asia/Ho_Chi_Minh`). Đây không phải chuyện làm đẹp:
`strftime` thẳng trên giá trị UTC từng làm biên bản ghi *"22 giờ ngày 29/08"* cho cuộc họp
lúc 05:26 sáng 30/08 — **sai hẳn một ngày**, và biên bản sai ngày thì vô giá trị.
