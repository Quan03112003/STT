# 06 — Lưu trữ & Schema

> Tài liệu gốc lưu ở đâu, bản tóm tắt lưu ở đâu, giữ bao lâu, và các bảng cần thêm.
>
> ⬅️ [05 — RAG & Truy hồi](05-rag-va-truy-hoi.md) · [Về mục lục](../ARCHITECTURE.md) · ➡️ [07 — Lộ trình](07-lo-trinh-trien-khai.md)

---

## 1. Nguyên tắc phân chia

Chỉ có **hai kho**, ranh giới rất rõ:

| Kho | Chứa gì | Vì sao |
|---|---|---|
| **PostgreSQL (Neon)** | Mọi thứ là **văn bản, quan hệ, hoặc cần truy vấn** | Transcript, tóm tắt, fact, trích dẫn đều cần `WHERE`/`JOIN`/full-text/vector. Nhét vào file thì mất hết khả năng đó |
| **Cloudflare R2** | Mọi thứ là **nhị phân lớn** | Audio gốc, audio highlight, ghi hình. Không tính phí egress → nghe lại bao nhiêu lần cũng được |

**Ba quy tắc đi kèm:**

1. **Không lưu chéo.** Không nhét transcript vào R2 dạng file `.txt`, không nhét audio vào
   Postgres dạng `bytea`. Vi phạm quy tắc này là nguồn gốc của mọi rắc rối về sau.
2. **Cái gì suy ra được thì đừng lưu.** Transcript đầy đủ = nối `transcript_segments` theo
   `chunk_index`. Lưu thêm một bản "full transcript" là tự tạo hai nguồn sự thật, và chắc
   chắn có ngày chúng lệch nhau.
3. **Postgres chỉ giữ *khoá* của R2, không giữ URL.** Cột lưu `audio/uuid/source.mp3`, không
   lưu `https://...`. URL là thứ sinh ra lúc cần (presigned, có hạn), không phải thứ lưu trữ.

---

## 2. Từng thứ nằm ở đâu

### Cuộc họp từ file MP3 (module 5.1)

| Thứ | Nằm ở | Cột / bảng |
|---|---|---|
| 📼 **File MP3 gốc** | **R2** | `audio_jobs.source_object_key` |
| Các đoạn 6–8 phút cắt ra | **không lưu** | Đĩa tạm của worker, xoá ngay sau khi transcribe |
| 📝 **Transcript thô** (Tiến) | **Postgres** | `transcript_segments.text_raw` + `start_ms`/`end_ms` |
| 📝 **Transcript đã làm sạch** (Curator) | **Postgres** | `transcript_segments.text_cleaned` |
| Transcript đầy đủ dạng một khối | **không lưu** | Nối từ segments khi cần |
| 📄 **Tóm tắt — đoạn mở đầu** | **Postgres** | `audio_jobs.summary_text` |
| 📄 **Tóm tắt — từng ý** | **Postgres** | `summary_items` *(bảng mới, §5)* |
| 🔗 **Trích dẫn nguồn** | **Postgres** | `citations` *(bảng mới)* |
| 🧠 **Fact + embedding** | **Postgres** | `facts` *(bảng mới)* |
| ⏱️ Mốc thời gian highlight | **Postgres** | `audio_highlights` |
| 🔊 **File audio highlight** (ffmpeg ghép) | **R2** | `audio_jobs.highlight_object_key` |
| Trạng thái xử lý | **Postgres** | `audio_jobs.status` + `progress_stage` |

### Các module khác

| Thứ | Nằm ở | Cột / bảng |
|---|---|---|
| Tin nhắn text | Postgres | `messages.content` |
| File voice message | **R2** | `messages.audio_object_key` |
| Transcript của voice message | Postgres | `messages.content` *(dùng chung cột)* |
| Tóm tắt riêng 1 tin nhắn | Postgres | `message_summaries.summary_text` |
| Kế hoạch AI đề xuất | Postgres | `plans` + `plan_items` |
| Ghi hình cuộc họp (5.4) | **R2** | `meetings` |
| Log chi phí | Postgres | `usage_logs` |

> **Chú ý cột dùng chung**: `messages.content` chứa text nếu `type=text`, chứa **transcript**
> nếu `type=voice`. Thiết kế này đã có sẵn trong
> [`chat.py:70`](../../../src/db/models/chat.py) và nó **đúng** — nhờ vậy tìm kiếm và RAG xử lý
> hai loại tin nhắn y hệt nhau, không cần rẽ nhánh.

---

## 3. Cách đặt khoá trên R2

```
audio/{user_id}/{job_id}/source.mp3        ← MP3 gốc người dùng upload
audio/{user_id}/{job_id}/highlight.mp3     ← bản audio highlight ffmpeg ghép
voice/{conversation_id}/{message_id}.ogg   ← tin nhắn thoại
meetings/{meeting_id}/recording.mp4        ← ghi hình cuộc họp
```

Đặt theo cây như vậy để xoá theo người dùng / theo job chỉ cần xoá prefix, không phải quét
từng khoá.

**Truy cập luôn qua presigned URL có hạn** (1 giờ), sinh ra ở backend sau khi kiểm tra quyền.

> 🔒 **Bucket để private.** Audio họp là dữ liệu nhạy cảm nhất của sản phẩm này, và một khoá
> bị lộ là lộ vĩnh viễn.

---

## 4. Giữ bao lâu — vấn đề có thật

R2 free tier **10 GB**. Với giới hạn 500 MB/file trong `.claude/claude.md` §5.1, **20 file là
đầy**. Đây không phải rủi ro xa vời mà là thứ sẽ xảy ra trong vài tuần chạy thử.

| Dữ liệu | Kích thước | Đề nghị giữ |
|---|---|---|
| MP3 gốc | Lớn nhất | **30–90 ngày**, sau đó xoá |
| Audio highlight | Nhỏ (vài MB) | Giữ lâu — đây mới là thứ người ta nghe lại |
| Transcript + tóm tắt + fact | Rất nhỏ (text) | **Giữ vĩnh viễn** |

Điểm hay của thiết kế: **xoá MP3 gốc không mất bản tóm tắt, không mất trích dẫn text, không
mất trí nhớ của chatbot** — tất cả đã nằm trong Postgres. Chỉ mất khả năng *nghe lại* đoạn
gốc. Nên UI cần hiện rõ *"Audio gốc đã hết hạn lưu trữ"* thay vì để nút 🔊 bấm vào lỗi.

> Nén MP3 gốc xuống **32 kbps mono** khi lưu (ffmpeg — giọng nói không cần hơn) giảm khoảng
> 80% dung lượng mà không ảnh hưởng chất lượng nghe lại.

---

## 5. Schema bổ sung

Bảng hiện có (`transcript_segments`, `messages`, `audio_jobs`, `plans`) giữ nguyên.

### 5.1 Đã làm — nhãn người nói

Migration [`b3c7e1a94f22`](../../../alembic/versions/20260806_1200_b3c7e1a94f22_add_speaker_to_transcript_segments.py)
đã thêm 2 cột vào `transcript_segments`:

```sql
speaker_label    varchar(255)   -- "Nam" | NULL
speaker_user_id  uuid           -- FK users(id) ON DELETE SET NULL
```

Chi tiết cách điền: [03 — Trích dẫn nguồn §5](03-trich-dan-nguon.md).

### 5.2 Cần làm — bốn bảng mới

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- ①  Từng ý trong bản tóm tắt — để mỗi ý gắn được trích dẫn riêng
--    (audio_jobs.summary_text chỉ giữ đoạn mở đầu 3-5 câu)
CREATE TABLE summary_items (
    id           uuid PRIMARY KEY,
    job_id       uuid NOT NULL REFERENCES audio_jobs(id) ON DELETE CASCADE,
    order_index  integer NOT NULL,
    topic        text,
    content      text NOT NULL,
    confidence   real NOT NULL DEFAULT 1.0,   -- Critic hạ nếu bằng chứng yếu
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON summary_items (job_id, order_index);

-- ②  Trích dẫn nguồn — dùng chung cho cấp 1 (text) và cấp 2 (nghe được)
CREATE TABLE citations (
    id            uuid PRIMARY KEY,
    -- claim được trích dẫn (đa hình: 1 ý tóm tắt, 1 fact, 1 câu chatbot trả lời)
    claim_type    text NOT NULL,     -- 'summary_item' | 'fact' | 'chat_answer'
    claim_id      uuid NOT NULL,
    -- nguồn
    source_type   text NOT NULL,     -- 'transcript_segment' | 'message'
    source_id     uuid NOT NULL,
    quote         text NOT NULL,     -- nguyên văn — hiển thị ở cấp 1
    start_ms      integer,           -- NULL nếu nguồn là tin nhắn text — dùng ở cấp 2
    end_ms        integer,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON citations (claim_type, claim_id);

-- ③  Bộ nhớ dạng sự kiện — trái tim của RAG
CREATE TYPE fact_type AS ENUM ('decision','commitment','open_question','risk','info');

CREATE TABLE facts (
    id              uuid PRIMARY KEY,
    type            fact_type   NOT NULL,
    content         text        NOT NULL,
    owner_user_id   uuid        REFERENCES users(id) ON DELETE SET NULL,
    due_date        date,
    confidence      real        NOT NULL DEFAULT 1.0,
    source_type     text        NOT NULL,     -- 'audio_job' | 'message' | 'meeting'
    source_id       uuid        NOT NULL,
    conversation_id uuid        REFERENCES conversations(id) ON DELETE CASCADE,  -- phạm vi quyền
    embedding       vector(1024),             -- NULL được — bật RAG dần dần
    tsv             tsvector,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON facts USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON facts USING gin (tsv);
CREATE INDEX ON facts (conversation_id, created_at DESC);
CREATE INDEX ON facts (owner_user_id, due_date);       -- cho Personalizer

-- ④  Hồ sơ cá nhân hoá
CREATE TABLE user_profiles (
    user_id     uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    role_note   text,        -- "phụ trách STT"
    interests   text[],
    tone        text,        -- 'ngắn gọn' | 'chi tiết'
    updated_at  timestamptz NOT NULL DEFAULT now()
);
```

**Vì sao `facts.embedding` cho phép NULL**: hệ thống chạy được bằng full-text thuần trong lúc
chờ dựng embedding worker. Trích fact có giá trị ngay cả khi chưa có vector search. Thiết kế
này cho phép bật RAG **dần dần** thay vì phải xong hết mới dùng được.

### 5.3 Một cột nhỏ nên thêm

```sql
ALTER TABLE audio_jobs ADD COLUMN progress_stage text;   -- "nhận dạng giọng nói (3/8)"
```

Chi phí gần bằng 0, nhưng frontend hiện được tiến trình thật thay vì một thanh loading câm.

---

## Đọc tiếp

- [07 — Lộ trình](07-lo-trinh-trien-khai.md) — bước nào tạo bảng nào
- [database.md](../../database/database.md) — schema chi tiết 17 bảng hiện có
