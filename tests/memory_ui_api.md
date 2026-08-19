# Case kiểm tra UI / API — bốn lớp nhớ

Backend phải **restart** sau khi kéo code mới. Swagger: `http://localhost:8000/docs`.

Đăng nhập, lấy `Authorization: Bearer <access_token>`.

`analysis` nằm trong JSON `POST /api/v1/chat` (mạng / Swagger). FE chat có thể không hiện ô này.

---

## Chuẩn bị dữ liệu (một lần)

1. Upload 1 file MP3 → chạy STT + tóm tắt đến khi có `summary_items` (và ideally vài `facts` đã duyệt).
2. Ghi `job_id` (trang tóm tắt file / `GET /api/v1/voice/jobs`).
3. Mở 1 hội thoại chat (`conversation_id`) — không gửi `job_id`.

---

## Short-term — cửa sổ hội thoại

| ID | Cách làm | Pass | Fail |
|---|---|---|---|
| UI-ST1 | Trong **một** hội thoại: hỏi “chốt dùng Postgres chưa?” rồi “**vậy còn cái đó thì sao?**” | Câu 2 hiểu “cái đó” = Postgres (rewrite + 6 tin) | Trả “cái đó là gì?” / lạc đề |
| UI-ST2 | Chat **theo file** (`job_id`): hỏi 2 câu liên tiếp, câu 2 nhắc “cái vừa rồi” | Mỗi lần độc lập, **không** nhớ câu 1 | Câu 2 nhắc được nội dung câu 1 như hội thoại |

API:

```http
POST /api/v1/chat
{ "message": "vậy còn cái đó thì sao?", "conversation_id": "<id>" }
```

`analysis` có `memory=semantic` (không có job) và `conversation=<id>`.

---

## Semantic — `facts` / đã chốt

Cần file đã extract fact `needs_review=false`.

| ID | Cách làm | Pass | Fail |
|---|---|---|---|
| UI-SE1 | Chat file: **“đã chốt những gì?”** | Trả từ fact, có `[F1]` / citation nghe lại | Bịa; hoặc nhét cả transcript |
| UI-SE2 | Cùng file: **“hôm đó đã chốt database chưa?”** | `analysis` chứa `memory=semantic` (semantic thắng) | `memory=episodic` |

```http
POST /api/v1/chat
{ "message": "đã chốt những gì?", "job_id": "<job>" }
```

---

## Episodic — nhật ký file

Cần `summary_items` trên đúng `job_id`.

| ID | Cách làm | Pass | Fail |
|---|---|---|---|
| UI-EP1 | **“tóm tắt file này”** | Có nội dung tóm tắt file; `memory=hybrid` | `Chưa có sự kiện nào trong file này` dù đã tóm tắt |
| UI-EP2 | **“hôm đó tranh luận thế nào?”** (nếu transcript có đoạn tranh luận) | `memory=episodic`; nói được diễn biến, có thể có mốc phút | Chỉ liệt kê fact; hoặc dump cả file |
| UI-EP3 | User khác (token khác) + cùng `job_id` | 404 | Đọc được tóm tắt người khác |

```http
POST /api/v1/chat
{ "message": "tóm tắt file này", "job_id": "<job>" }
```

---

## Long-term cá nhân — `user_profiles`

Chưa có form FE. Dùng Swagger.

| ID | Cách làm | Pass | Fail |
|---|---|---|---|
| UI-LT1 | `GET /api/v1/chat/me/profile` lúc chưa sửa | `tone: null`, `interests: []` | 404 / 500 |
| UI-LT2 | `PATCH` `{"role_note":"phụ trách STT","tone":"ngắn gọn","interests":["họp"]}` | 200, đọc lại khớp | 500 |
| UI-LT3 | `PATCH` `{"tone":"hài hước"}` | 422 | Nhận tone lạ |
| UI-LT4 | Sau UI-LT2, chat file **“tóm tắt file này”** | Câu trả lời **ngắn**; `analysis` có `profile=1` | `profile=1` nhưng văn dài như không có hồ sơ (LLM có thể lệch — xem analysis trước) |
| UI-LT5 | Chỉ PATCH profile, **không** có fact / tóm tắt / hội thoại, hỏi “tuần trước chốt gì?” | Vẫn “Chưa có sự kiện…” — hồ sơ **không** bịa evidence | Trả lời từ profile như là sự kiện họp |

```http
PATCH /api/v1/chat/me/profile
{ "role_note": "phụ trách STT", "tone": "ngắn gọn", "interests": ["họp"] }
```

---

## Thứ tự nên bấm trên UI

1. UI-ST1 (hội thoại) → 2. UI-SE1 (file, đã chốt) → 3. UI-EP1 (tóm tắt file này) → 4. Swagger UI-LT2 → 5. UI-LT4 (tóm tắt lại, xem `profile=1`).

Pytest (không thay UI): `pytest tests/test_memory_router.py tests/test_memory_chat.py tests/test_memory_profile.py -v`
