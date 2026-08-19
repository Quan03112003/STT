# Swagger — API test RAG nhớ + BGE-Ranker

Mở `http://localhost:8000/docs`. Mọi API dưới đây (trừ register/login) cần **Authorize**.

Prefix thật: `/api/v1/...`

---

## 0. Chuẩn bị (làm một lần)

### `POST /api/v1/auth/login`  (hoặc `register`)

**Input**

```json
{
  "email": "ban@example.com",
  "password": "matkhau-cua-ban"
}
```

`register` thêm `"full_name": "Ten Ban"`.

**Output 200 / 201**

```json
{
  "access_token": "eyJ...",
  "token_type": "bearer",
  "expires_in": 900,
  "user": { "id": "...", "email": "...", "full_name": "..." }
}
```

Swagger: **Authorize** → `Bearer <access_token>` (chỉ dán token, có chỗ đã tự thêm chữ Bearer).

### `GET /api/v1/voice/jobs`

**Input:** không body. Query `limit` tùy chọn.

**Output:** mảng job. Chọn một job `status` đã xong (thường `done`), đã tóm tắt. Copy `id` → `{JOB}`.

### `GET /api/v1/chat/conversations`

**Input:** không body.

**Output:** mảng hội thoại. Copy `id` → `{CONV}`. Không có thì tạo hội thoại trên UI (Swagger tạo direct cần `participant_id` của user khác).

---

## 1. Semantic — đã chốt

### `POST /api/v1/chat`

**Input**

```json
{
  "message": "đã chốt những gì?",
  "job_id": "{JOB}"
}
```

**Output 200 — pass**

- `response`: câu trả lời, thường có `[F1]`
- `analysis` chứa `memory=semantic` và `rerank=bge` hoặc `rerank=lexical` hoặc `rerank=skip` (1 fact)
- `citations`: mảng fact, `type` = `decision` / `commitment` / …

**Fail:** `response` = *"Chưa có sự kiện nào trong file này"* → file chưa có fact đã duyệt.  
**404:** `{JOB}` của user khác.

---

## 2. Hybrid — tóm tắt file này (đã chốt hybrid)

### `POST /api/v1/chat`

**Input**

```json
{
  "message": "tóm tắt file này",
  "job_id": "{JOB}"
}
```

**Output 200 — pass**

- `analysis` chứa `memory=hybrid`
- `response` có nội dung tóm tắt (không bắt buộc có `[F1]` nếu chưa có fact)
- Có fact thì `citations` vẫn có (hybrid không bỏ retrieve)

**Fail:** `memory=semantic` (sai rule) hoặc *"Chưa có sự kiện"* dù trang file đã có tóm tắt (`summary_items` trống).

---

## 3. Episodic — hôm đó tranh luận

### `POST /api/v1/chat`

**Input**

```json
{
  "message": "hôm đó mọi người tranh luận thế nào?",
  "job_id": "{JOB}"
}
```

**Output 200 — pass**

- `analysis` chứa `memory=episodic`
- `response` nói diễn biến / đoạn họp, không dump cả transcript

**Cùng lúc “hôm đó” + “đã chốt”** → phải ra **semantic**:

```json
{
  "message": "hôm đó đã chốt database chưa?",
  "job_id": "{JOB}"
}
```

`analysis`: `memory=semantic`.

---

## 4. Short-term — hội thoại (không gửi job_id)

### `POST /api/v1/chat`  (lần 1)

```json
{
  "message": "chốt dùng Postgres chưa?",
  "conversation_id": "{CONV}"
}
```

### `POST /api/v1/chat`  (lần 2, cùng CONV)

```json
{
  "message": "vậy còn cái đó thì sao?",
  "conversation_id": "{CONV}"
}
```

**Output lần 2 — pass:** hiểu “cái đó” ≈ Postgres (hoặc chủ đề lần 1).  
`analysis`: `memory=semantic` + `conversation={CONV}`. Không có `job=`.

### Chat file không nhớ (đối chứng)

Hai lần với `job_id`, lần 2: `"message": "cái vừa rồi là gì?"`  
**Pass:** không nhớ câu 1. `analysis` không gắn lịch sử hội thoại.

---

## 5. Long-term — hồ sơ

### `GET /api/v1/chat/me/profile`

**Input:** không body.

**Output 200 (chưa sửa)**

```json
{
  "role_note": null,
  "interests": [],
  "tone": null
}
```

### `PATCH /api/v1/chat/me/profile`

**Input — pass**

```json
{
  "role_note": "phụ trách STT",
  "interests": ["họp"],
  "tone": "ngắn gọn"
}
```

**Output 200:** echo đúng 3 field.

**Input — fail (422)**

```json
{ "tone": "hài hước" }
```

### `POST /api/v1/chat` sau khi PATCH (cùng `{JOB}`)

```json
{
  "message": "tóm tắt file này",
  "job_id": "{JOB}"
}
```

**Pass:** `analysis` có `profile=1` *và* đã có tóm tắt/fact. Câu trả lời thiên ngắn.

### Profile không bịa evidence

Chỉ PATCH, rồi chat **không** `job_id` / không hội thoại có nội dung:

```json
{ "message": "tuần trước chốt gì?" }
```

**Pass:** *"Chưa có sự kiện nào trong bộ nhớ khớp câu hỏi này."* — `analysis` **không** có `profile=1`.

---

## 6. BGE-Ranker (đọc `analysis`, không có API riêng)

Dùng bất kỳ `POST /chat` nào ra **từ 2 fact trở lên**.

| `analysis` chứa | Nghĩa |
|---|---|
| `rerank=bge` | Đã chạy `bge-reranker-v2-m3` (lần đầu có thể chậm) |
| `rerank=lexical` | Chưa tải model / fallback từ vựng |
| `rerank=skip` | 0 hoặc 1 fact — không xếp lại |

**Pass:** có một trong ba (chứng tỏ hook memory chạy).  
**Fail:** `analysis` không có `rerank=` → backend cũ, chưa restart.

---

## 7. Lỗi hay gặp

| HTTP | Khi nào |
|---|---|
| 401 | Quên Authorize / token hết hạn (~15 phút) → login lại |
| 400 | Injection / câu quá dài (prompt guard) |
| 404 | `job_id` không phải của bạn |
| 422 | `tone` không phải `ngắn gọn` / `chi tiết` |
| 502 | LLM lỗi |

`job_id` + `conversation_id` cùng gửi → **chỉ tính `job_id`**.

---

## Thứ tự bấm trên Swagger

1. Login → Authorize  
2. `GET /voice/jobs` lấy `{JOB}`  
3. `GET /chat/conversations` lấy `{CONV}`  
4. Chat file: đã chốt → tóm tắt file này → hôm đó tranh luận  
5. Chat hội thoại: 2 câu “cái đó”  
6. `GET/PATCH /chat/me/profile` → hỏi lại tóm tắt file → xem `profile=1`  
7. Đọc `analysis` mỗi lần: `memory=` + `rerank=`
