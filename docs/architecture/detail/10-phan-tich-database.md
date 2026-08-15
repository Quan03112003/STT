# 10 — Phân tích Database

> Mỗi bảng để làm gì, cột nào đáng chú ý, và các bảng nối với nhau ra sao.
> Đây là bản **giải thích**; định nghĩa cột đầy đủ ở [database.md](../../database/database.md),
> sơ đồ ER ở [09](09-so-do-database.md).
>
> ⬅️ [09 — Sơ đồ Database](09-so-do-database.md) · [Về mục lục](../ARCHITECTURE.md)

> **Quy ước đọc**: mọi bảng đều có `id` (uuid) và `created_at` — bên dưới **không nhắc lại**,
> chỉ nói những cột có ý nghĩa riêng.

---

## 1. Ba tầng của hệ thống

21 bảng chia làm ba tầng theo mức độ "gia công" của dữ liệu:

```mermaid
graph TB
    L1["<b>TẦNG 1 — DANH TÍNH</b><br/>ai là ai, ai được xem gì<br/><i>users · oauth_accounts · refresh_tokens<br/>conversations · conversation_members · meeting_participants</i>"]
    L2["<b>TẦNG 2 — NỘI DUNG THÔ</b><br/>người dùng tạo ra, chưa qua AI<br/><i>messages · audio_jobs · transcript_segments<br/>meetings · meeting_notes</i>"]
    L3["<b>TẦNG 3 — HIỂU BIẾT</b><br/>AI sinh ra từ tầng 2<br/><i>summary_items · citations · facts<br/>audio_highlights · message_summaries · plans</i>"]

    L1 --> L2 --> L3
    L3 -.->|"trích dẫn ngược về nguồn"| L2
```

Mũi tên đứt là điểm đặc trưng của hệ thống này: **tầng 3 luôn chỉ ngược được về tầng 2**.
Không có mũi tên đó thì AI nói gì cũng không kiểm chứng được.

Xoá tầng 3 đi thì hệ thống vẫn chạy như một app chat/lưu trữ bình thường — chỉ mất phần AI.

---

## 2. Auth — ai là ai

### `users`
Danh tính gốc. Mọi bảng khác trỏ về đây.

| Cột | Vai trò |
|---|---|
| `email` | UNIQUE — định danh đăng nhập |
| `password_hash` | **NULL được** — user đăng nhập bằng Google thì không có mật khẩu |
| `role` | `admin` / `user`, phân quyền cấp hệ thống |
| `is_active` | Khoá tài khoản mà không xoá dữ liệu |

### `oauth_accounts`
Nối tài khoản Google với `users`. Tách riêng thay vì nhét cột `google_id` vào `users` để sau
này thêm provider khác không phải đổi schema.

| Cột | Vai trò |
|---|---|
| `provider` + `provider_account_id` | UNIQUE cặp này — 1 tài khoản Google chỉ gắn được 1 user |

### `refresh_tokens`
Refresh token nằm ở httpOnly cookie; DB chỉ giữ **hash** để đối chiếu và thu hồi.

| Cột | Vai trò |
|---|---|
| `token_hash` | SHA-256 — lộ DB cũng không dùng được token |
| `revoked_at` | NULL = còn hiệu lực. Logout/rotate thì set giờ vào đây |

> Access token là JWT stateless, **không lưu DB** — nên không thu hồi được trước hạn. Đó là
> lý do nó chỉ sống 15 phút.

---

## 3. Nhắn tin — nội dung người dùng tạo

### `conversations`
Một khung chứa tin nhắn. **Cả 3 loại hội thoại dùng chung bảng này**, phân biệt bằng `type`:

| `type` | Là gì |
|---|---|
| `direct` | Chat 1-1 giữa 2 người |
| `group` | Nhóm, có AI riêng theo ngữ cảnh nhóm |
| `assistant` | Chatbot bên phải màn hình (1 user + AI) |

| Cột | Vai trò |
|---|---|
| `name` | NULL với `direct`/`assistant` — chỉ nhóm mới cần tên |
| `deleted_at` | Soft delete — xoá nhầm còn khôi phục được |

### `conversation_members`
**Bảng nối** cho quan hệ nhiều-nhiều giữa `users` và `conversations`. PK là cặp
`(conversation_id, user_id)` → một người không thể vào nhóm hai lần.

Đây cũng là bảng quyết định **ai được xem gì** — mọi truy vấn RAG đều phải join qua đây.

### `messages`
Tin nhắn thật.

| Cột | Vai trò |
|---|---|
| `sender_id` | **NULL khi AI gửi** — AI không phải user trong DB |
| `sender_role` | Phân biệt `user` / `group_ai` / `assistant_ai` khi `sender_id` là NULL |
| `content` | Text nếu `type=text`, **transcript** nếu `type=voice` |
| `audio_object_key` | Khoá file trên R2, chỉ có khi `type=voice` |

> **Vì sao `content` dùng chung cho cả text lẫn voice**: nhờ vậy tìm kiếm và RAG xử lý hai
> loại y hệt nhau. Nếu tách hai cột thì mọi truy vấn đều phải `COALESCE` — thêm việc, thêm bug.

### `message_summaries`
Tóm tắt riêng **một** tin nhắn khi người dùng bấm yêu cầu. `message_id` UNIQUE → quan hệ 1-1.

---

## 4. Tóm tắt MP3 — trọng tâm phase này

### `audio_jobs`
Một lần upload = một job. Bảng này là **trạng thái tiến trình**, không phải nội dung.

| Cột | Vai trò |
|---|---|
| `status` | `pending` → `processing` → `done` / `error` |
| `progress_stage` | Mô tả chi tiết bước đang chạy, vd `nhận dạng giọng nói (3/8)` |
| `source_object_key` | MP3 gốc trên R2 |
| `summary_text` | **Chỉ đoạn mở đầu 3–5 câu** — từng ý nằm ở `summary_items` |
| `highlight_object_key` | File audio highlight do ffmpeg cắt-ghép |

> `status` chỉ có 4 giá trị thô nên không đủ để hiện tiến trình. `progress_stage` là cột text
> tự do bù vào chỗ đó — rẻ, mà khác biệt hẳn về cảm nhận người dùng.

### `transcript_segments`
**Bảng quan trọng nhất của phase này.** Mỗi dòng là một đoạn transcript có mốc thời gian.

| Cột | Vai trò |
|---|---|
| `start_ms` / `end_ms` | **Nền móng của toàn bộ tính năng trích dẫn.** Mất cột này là mất tất cả |
| `chunk_index` | Thứ tự để ghép lại transcript đầy đủ |
| `text_raw` | PhoWhisper trả về — **Tiến ghi** |
| `text_cleaned` | Sau khi Curator sửa chính tả/chấm câu — **Hùng ghi** |
| `speaker_label` | Tên người nói. NULL với MP3, có giá trị ở meeting |
| `speaker_user_id` | Chỉ có khi người nói là user hệ thống → nối sang cá nhân hoá |

> Cặp `text_raw` / `text_cleaned` chính là **ranh giới bàn giao** giữa hai người. Hai bên ghi
> hai cột khác nhau nên không giẫm chân nhau, và làm song song được.

### `summary_items`
Từng ý trong bản tóm tắt, tách riêng để **mỗi ý gắn được trích dẫn của riêng nó**.

| Cột | Vai trò |
|---|---|
| `order_index` | Thứ tự hiển thị |
| `topic` | Chủ đề, để nhóm các ý lại |
| `confidence` | Critic hạ xuống khi bằng chứng yếu; `< 1.0` → FE gắn nhãn *"AI suy luận"* |

> Nếu để tóm tắt là một khối text trong `audio_jobs.summary_text` thì không có chỗ nào gắn
> trích dẫn cho từng câu. Bảng này tồn tại chỉ vì lý do đó.

### `audio_highlights`
Danh sách mốc thời gian LLM chọn là "ý chính". ffmpeg đọc bảng này để cắt file gốc. Kết quả
ghép cuối cùng lưu ở `audio_jobs.highlight_object_key`.

---

## 5. Bộ nhớ AI — tầng hiểu biết

### `citations`
Nối **một câu AI nói ra** về **đúng chỗ nó lấy ra**. Bảng nhỏ nhưng là tính năng khác biệt lớn nhất.

| Cột | Vai trò |
|---|---|
| `claim_type` + `claim_id` | Thứ được trích dẫn — ý tóm tắt, fact, hay câu chatbot trả lời |
| `source_type` + `source_id` | Nguồn — đoạn transcript hay tin nhắn |
| `quote` | Nguyên văn câu gốc → hiển thị ở **trích dẫn cấp 1 (text)** |
| `start_ms` / `end_ms` | → **trích dẫn cấp 2 (nghe được)**. NULL nếu nguồn là tin nhắn text |

Hai cặp `*_type` + `*_id` là **quan hệ đa hình**: không có FK cứng vì chúng trỏ tới nhiều bảng
khác nhau. Đổi lại, thêm loại nguồn mới (slide ở Phase 2) không cần migration.

### `facts`
**Bộ nhớ dạng sự kiện** — nền của RAG. Mỗi dòng là *một ý trọn vẹn, tự đứng được* khi tách
khỏi ngữ cảnh.

| Cột | Vai trò |
|---|---|
| `type` | `decision` / `commitment` / `open_question` / `risk` / `info` |
| `content` | Nội dung ý, viết sao cho đọc riêng vẫn hiểu |
| `owner_user_id` | Ai chịu trách nhiệm → dùng cho cá nhân hoá và nhắc việc |
| `due_date` | Hạn, nếu trong cuộc họp có nhắc |
| `conversation_id` | **Phạm vi quyền xem** |
| `embedding` | Vector 1024 chiều. **NULL được** → chạy full-text trước, bật vector sau |
| `tsv` | Full-text tiếng Việt (bỏ dấu bằng `unaccent`) |

> ⚠️ `conversation_id` **phải lọc ngay trong câu SQL**, không lọc sau khi lấy kết quả. Người
> dùng không được thấy fact từ nhóm họ không tham gia — đây là lỗi bảo mật, không phải lỗi
> chất lượng.

> Vì sao embed bảng này chứ không chunk transcript rồi embed: hội thoại nhiều người mà cắt
> theo số từ thì mỗi chunk lẫn 4 người, 3 chủ đề → truy hồi rất nhiễu. Fact thì mỗi dòng một ý.

### `user_profiles`
Quan hệ **1-1** với `users` (PK chính là `user_id`). Dùng ở bước Personalizer.

| Cột | Vai trò |
|---|---|
| `role_note` | vd *"phụ trách STT"* — giúp AI biết cái gì liên quan tới người này |
| `interests` | Chủ đề quan tâm, tích luỹ dần |
| `tone` | `ngắn gọn` / `chi tiết` |

> Tách khỏi `users` vì đây là dữ liệu AI đoán/tích luỹ, còn `users` là danh tính. Trộn vào
> nhau thì mỗi lần AI cập nhật sở thích lại đụng vào bảng danh tính.

---

## 6. Lập kế hoạch

### `plans`
| Cột | Vai trò |
|---|---|
| `status` | `draft` khi AI vừa đề xuất → `approved` sau khi người duyệt |

> AI **luôn** tạo ở `draft`. Không tự động hoá hoàn toàn — người dùng phải xem và sửa trước.

### `plan_items`
Từng đầu việc. `order_index` để render đúng thứ tự, `is_done` để tick hoàn thành.

### `plan_sources`
Truy vết **AI dựa vào đâu để đề xuất kế hoạch này**. Cũng là quan hệ đa hình
(`source_type` + `source_id` → `audio_jobs` hoặc `messages`).

> Cùng ý tưởng với `citations` nhưng ở mức thô hơn: `plan_sources` chỉ ghi "dựa vào cuộc họp
> nào", `citations` ghi "dựa vào câu nào, giây thứ mấy".

---

## 7. Meeting *(schema tạm)*

### `meetings`
| Cột | Vai trò |
|---|---|
| `room_name` | UNIQUE — định danh phòng bên LiveKit |
| `status` | `scheduled` / `live` / `ended` |
| `recording_object_key` | Bản ghi trên R2 để xem lại |

### `meeting_participants`
Bảng nối nhiều-nhiều, PK là cặp `(meeting_id, user_id)`. `left_at` NULL = đang trong phòng.

### `meeting_notes`
Mảnh note AI sinh **ngay trong lúc họp**, xếp theo dòng thời gian.

---

## 8. `usage_logs` — vận hành

Đứng riêng, không thuộc module nào. Ghi log mỗi lần gọi STT/LLM để cộng dồn chi phí.

| Cột | Vai trò |
|---|---|
| `kind` | `stt` hay `llm` |
| `audio_seconds` | Dùng cho `stt` |
| `input_tokens` / `output_tokens` | Dùng cho `llm` |
| `ref_type` + `ref_id` | Đa hình — chi phí này phát sinh từ job/tin nhắn/cuộc họp nào |

> `user_id` **NULL được** — job hệ thống chạy nền không thuộc về ai.

---

## 9. Bốn kiểu quan hệ trong hệ thống

| Kiểu | Ví dụ | Nhận biết |
|---|---|---|
| **1 — nhiều** | `audio_jobs` → `transcript_segments` | Cột FK ở bảng "nhiều" |
| **Nhiều — nhiều** | `users` ↔ `conversations` | Có bảng nối, PK là cặp FK |
| **1 — 1** | `users` ↔ `user_profiles`, `messages` ↔ `message_summaries` | FK đồng thời là PK, hoặc FK có UNIQUE |
| **Đa hình** | `citations`, `facts`, `plan_sources`, `usage_logs` | Cặp `*_type` (text) + `*_id` (uuid), **không có FK** |

**Về quan hệ đa hình** — đánh đổi cần biết rõ:

| Được | Mất |
|---|---|
| Thêm loại nguồn mới không cần migration | DB không tự chặn `source_id` trỏ vào chỗ không tồn tại |
| Một bảng phục vụ nhiều nguồn | Không `JOIN` trực tiếp được, phải rẽ nhánh theo `source_type` |
| | **Phải kiểm tra ở tầng service** |

---

## 10. Đường đi của một cuộc họp qua toàn bộ hệ thống

Ví dụ cụ thể để thấy các bảng nối nhau ra sao:

```mermaid
graph TB
    A["Người dùng upload hop-sprint.mp3"] --> B["<b>audio_jobs</b><br/>status=pending<br/>source_object_key=audio/.../source.mp3"]
    B --> C["<b>transcript_segments</b> × 47 dòng<br/>start_ms=271000, text_raw='mình chốt deadline...'"]
    C --> D["Curator ghi <b>text_cleaned</b><br/>cùng 47 dòng, timestamp không đổi"]

    D --> E["<b>summary_items</b> × 8 dòng<br/>'Chốt deadline demo ngày 15/9'"]
    D --> F["<b>facts</b> × 12 dòng<br/>type=decision, due_date=2026-09-15"]
    D --> G["<b>audio_highlights</b> × 5 dòng<br/>ffmpeg cắt → highlight.mp3"]

    E --> H["<b>citations</b><br/>claim=summary_item#3<br/>source=transcript_segment#12<br/>start_ms=271000"]
    F --> H

    F --> I["<b>plans</b> + <b>plan_items</b><br/>khi user bấm 'lập kế hoạch'"]
    F --> J["Chatbot trả lời<br/>'tuần trước chốt gì?'"]

    B -.-> K["<b>usage_logs</b><br/>kind=stt, audio_seconds=3600"]
    E -.-> K2["<b>usage_logs</b><br/>kind=llm, tokens..."]
```

Đọc ngược lại từ giao diện: người dùng thấy ý *"Chốt deadline demo ngày 15/9"* → bấm vào →
hệ thống tra `citations` theo `claim_id` → ra `transcript_segment#12` và `start_ms=271000` →
hiện nguyên văn câu gốc, và (ở Bước 10) phát lại đúng 18 giây đó từ file trên R2.

**Toàn bộ chuỗi đó chỉ hoạt động được nếu `start_ms` sống sót qua mọi bước.** Đó là lý do
Bước 1 của lộ trình là sửa chỗ đang vứt timestamp đi.

---

## Đọc tiếp

- [09 — Sơ đồ Database](09-so-do-database.md) — ERD từng module
- [database.md](../../database/database.md) — định nghĩa cột đầy đủ, ràng buộc, index
- [Về mục lục](../ARCHITECTURE.md)
