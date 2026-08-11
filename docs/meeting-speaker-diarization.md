# Phân tích: Phân biệt giọng nói theo thành viên phòng họp → JSON

> Mục tiêu: Sau khi cuộc họp kết thúc (có file ghi âm MP3), hệ thống **tách / gán giọng** chỉ trong phạm vi **những người đã vào phòng**, rồi trả về (và có thể lưu) một file JSON có cấu trúc `blocks → segments` kèm `speaker_user_id` / `speaker_label`.

---

## 1. Yêu cầu nghiệp vụ (đã chốt)

| # | Nội dung |
|---|----------|
| 1 | Chỉ phân biệt giọng của **người có trong phòng** (`meeting_participants`). |
| 2 | Mỗi câu nói gắn được với **user thật** (`speaker_user_id`) + nhãn hiển thị (`speaker_label`, vd. `Host - Anh Nam`). |
| 3 | Output là **JSON** (API trả về / tải file), không chỉ text thuần. |
| 4 | Có `text_raw` (STT) và `text_cleaned` (LLM làm sạch tiếng Việt). |
| 5 | Gom theo **block** (khoảng thời gian / chủ đề) để đọc dễ hơn. |

**Không làm (trong phạm vi này):** nhận diện người lạ ngoài danh sách phòng; AI take-note real-time lúc đang họp (đó là phase khác trong `database.md` / `.claude/claude.md`).

---

## 2. Nền tảng sẵn có trong P-034

### 2.1. Phòng họp + ghi âm

| Thành phần | File / vị trí | Vai trò |
|------------|---------------|---------|
| ORM meeting | `src/db/models/meeting.py` | `meetings`, `meeting_participants`, `recording_object_key` |
| Service họp | `src/services/meeting_service.py` | create / join / leave / end + lưu MP3 |
| API họp | `src/api/endpoints/meeting.py` | REST + WebSocket signaling |
| FE phòng họp | `frontend/components/meetings/MeetingWorkspace.tsx` | Host kết thúc → upload ghi âm |
| Types FE | `frontend/types/meeting.ts` | DTO meeting hiện tại |

Khi host **Kết thúc**, server có:

- Danh sách participant (user_id, full_name, is_host, joined_at, left_at…)
- File MP3 mix (local path trong `recording_object_key`)

→ Đây chính là **2 đầu vào** cho pipeline phân biệt giọng.

### 2.2. Schema tóm tắt MP3 (đã thiết kế, gần với output)

| Bảng | File | Liên quan |
|------|------|-----------|
| `audio_jobs` | `src/db/models/audio.py` | 1 job xử lý 1 file MP3 |
| `transcript_segments` | cùng file | `start_ms`, `end_ms`, `text_raw`, `text_cleaned` |
| `audio_highlights` | cùng file | mốc highlight (không bắt buộc cho JSON speakers) |

**Thiếu so với JSON mục tiêu:**

- Chưa có cột `speaker_label` / `speaker_user_id` trên segment.
- Chưa có khái niệm `blocks` trong DB (có thể lưu JSON blob hoặc bảng phụ).
- Chưa có service STT / diarization thật (PhoWhisper mới nằm ở docs / kế hoạch).

### 2.3. Hướng STT trong tài liệu dự án

- `.claude/claude.md`, `database.md`: STT = **PhoWhisper** (self-host, tiếng Việt), chia chunk ~10–15 phút, LLM hậu xử lý transcript.
- Diarization (tách speaker) **chưa** được mô tả chi tiết → cần bổ sung trong phase này.

---

## 3. Ý tưởng cốt lõi: “giọng = người trong phòng”

```text
MP3 họp
   +
Danh sách participants (chỉ user đã join)
   │
   ▼
[1] STT (PhoWhisper / tương đương)     → text + timestamp
[2] Diarization                        → cụm giọng SPEAKER_00, SPEAKER_01, …
[3] Map speaker → user_id              → chỉ map vào tập participants
[4] LLM clean + chia block             → text_cleaned + blocks[].header
   │
   ▼
JSON (meeting_id, speakers, blocks → segments)
```

### 3.1. Tập speakers hợp lệ

Lấy từ DB sau khi họp `ENDED`:

```text
speakers_allowed = participants của meeting
  (ưu tiên mọi user từng join; có thể lọc left_at nếu muốn)
```

Mỗi phần tử:

- `speaker_user_id` = `users.id`
- `speaker_label` = `"Host - {full_name}"` hoặc `"Member - {full_name}"`
- `is_host` = `host_id == user_id`

**Quy tắc:** pipeline **không** tạo speaker ngoài tập này.  
Nếu diarization ra nhiều cụm giọng hơn số người → gộp / gắn “chưa xác định” trong nội bộ, **không** invent user mới.  
Nếu ít hơn số người → một số participant có thể không có segment (im lặng cả buổi) — vẫn nằm trong mảng `speakers` ở root.

### 3.2. Bước map SPEAKER_xx → user thật (khó nhất)

Diarization thuần chỉ biết “giọng A / giọng B”, **không biết** đó là Nam hay Tiến.

Các hướng map (tăng dần độ phức tạp):

| Cách | Mô tả | Độ tin cậy | Ghi chú P-034 |
|------|--------|------------|----------------|
| A. Thủ công / UI | Sau job, user gán “SPEAKER_00 = Anh Nam” | Cao | MVP nhanh |
| B. Theo host | Giọng nói nhiều nhất / nói đầu tiên ≈ host | Trung bình | Heuristic |
| C. Enrollment | Mỗi user có mẫu giọng khi vào phòng (vài giây) | Cao | Cần thu thêm audio per-user |
| D. Tách track lúc họp | Ghi **từng peer** thay vì chỉ mix 1 MP3 | Rất cao | Đổi kiến trúc recording |

**Đề xuất phase 1:** A + B (heuristic + cho sửa tay trên FE).  
**Phase 2:** C hoặc D nếu cần độ chính xác demo/production.

> Lưu ý: recording hiện tại là **mix 1 file** (host ghi local + remote). Map giọng từ mix khó hơn ghi từng track. JSON vẫn đúng mục tiêu; độ chính xác phụ thuộc cách map.

---

## 4. Schema JSON mục tiêu

### 4.1. Ví dụ (đã thống nhất hướng)

```json
{
  "meeting_id": "f8e9a1b2-0000-4000-8000-123456789abc",
  "title": "Họp rà soát kiến trúc & tiến độ Sprint 3 (1 tiếng)",
  "total_duration_sec": 3600,
  "status": "done",
  "speakers": [
    {
      "speaker_user_id": "f8e9a1b2-1111-4000-8000-000000000001",
      "speaker_label": "Host - Anh Nam",
      "is_host": true
    },
    {
      "speaker_user_id": "f8e9a1b2-2222-4000-8000-000000000002",
      "speaker_label": "Member - Tiến",
      "is_host": false
    }
  ],
  "blocks": [
    {
      "block_id": "B1",
      "header": "[00:00 - 07:30] Báo cáo tiến độ bóc băng PhoWhisper & ViMD",
      "start_ms": 0,
      "end_ms": 450000,
      "segments": [
        {
          "id": "S1",
          "start_ms": 0,
          "end_ms": 5200,
          "text_raw": "rồi anh em vào họp thôi hôm nay mình rà lại tiến độ sprint ba",
          "text_cleaned": "Rồi anh em vào họp thôi. Hôm nay mình rà lại tiến độ sprint 3.",
          "speaker_label": "Host - Anh Nam",
          "speaker_user_id": "f8e9a1b2-1111-4000-8000-000000000001"
        }
      ]
    }
  ]
}
```

### 4.2. Giải thích field

| Field | Bắt buộc | Nguồn |
|-------|----------|--------|
| `meeting_id` | Có | `meetings.id` |
| `title` | Có | `meetings.title` |
| `total_duration_sec` | Có | `ended_at - started_at` hoặc độ dài MP3 |
| `status` | Có | `processing \| done \| error` |
| `speakers[]` | Có | Từ `meeting_participants` + `users` |
| `blocks[].header` | Nên có | LLM gom chủ đề theo thời gian |
| `segments[].text_raw` | Có | STT |
| `segments[].text_cleaned` | Nên có | LLM |
| `segments[].speaker_user_id` | Nên có | Map; `null` nếu chưa gán chắc |
| `segments[].speaker_label` | Có | Nhãn hiển thị (từ user hoặc `Speaker 1` tạm) |

---

## 5. Luồng đề xuất gắn vào kiến trúc hiện tại

Tuân thủ khuôn dự án: **DTO → service → router → FE**.

```text
Host kết thúc họp
  → đã có MP3 + participants
  → (tuỳ chọn) tự tạo job phân tích
        hoặc
  → User bấm "Phân biệt giọng / Xem transcript" trên lịch sử ghi âm

POST /api/v1/meetings/{id}/transcript/jobs
  → meeting_service / transcript_service tạo job (status=processing)

Worker (background):
  1. Đọc MP3 từ recording_object_key
  2. STT + diarize
  3. Load participants → map speakers
  4. LLM: text_cleaned + chia blocks
  5. Lưu JSON (DB hoặc file) → status=done

GET /api/v1/meetings/{id}/transcript
  → trả JSON đúng schema trên

GET /api/v1/meetings/{id}/transcript/download
  → Content-Disposition: transcript.json
```

### 5.1. File / layer gợi ý (khi implement)

| Layer | Gợi ý path |
|-------|------------|
| DTO | `src/models/meeting_transcript.py` (hoặc mở rộng `src/models/meeting.py`) |
| Service | `src/services/meeting_transcript_service.py` |
| STT/diarize adapter | `src/services/stt/` (PhoWhisper + diarization provider) |
| Router | endpoint mới trong `src/api/endpoints/meeting.py` hoặc `meeting_transcript.py` |
| FE | nút trên lịch sử ghi âm trong `MeetingWorkspace` / trang summarize |
| Lưu trữ | cột `transcript_json` trên `meetings` **hoặc** liên kết `audio_jobs` + mở rộng `transcript_segments` |

### 5.2. Quan hệ với module “Tóm tắt MP3”

Hai hướng (chọn 1 khi code):

1. **Meeting-centric:** transcript JSON gắn trực tiếp `meeting_id` (đơn giản cho Zoom flow).  
2. **Audio-job-centric:** tạo `audio_jobs` từ recording họp, tái sử dụng bảng `transcript_segments` (đúng `database.md` hơn; cần migration thêm speaker).

Khuyến nghị dài hạn: **(2)** để một pipeline dùng chung cho upload MP3 lẫn ghi âm họp.  
MVP ngắn: **(1)** trả JSON nhanh, sau đó migrate sang (2).

---

## 6. Rủi ro & giới hạn

| Rủi ro | Ảnh hưởng | Cách giảm |
|--------|-----------|-----------|
| Mix MP3 mất tách track | Map speaker kém | Enrollment / ghi per-peer sau này |
| Số cụm giọng ≠ số người | Sai nhãn | UI xác nhận map; không invent user |
| PhoWhisper self-host nặng | Chậm / cần GPU | Chạy worker; chunk file; status polling |
| LLM bịa header/block | Header sai chủ đề | Prompt chặt; cho sửa tay |
| Họp không có ghi âm | Không có input | Chỉ hiện nút khi `recording_url` tồn tại (đúng lịch sử hiện tại) |

---

## 7. Các phase triển khai gợi ý

### Phase A — Hợp đồng dữ liệu (nhanh, chưa cần STT thật)

- Định nghĩa DTO Pydantic đúng JSON trên.
- API `GET` trả **mock / fixture** theo `meeting_id` + speakers lấy từ participants thật.
- FE: xem / tải `.json`.

→ Dùng để chốt UI + review schema với team.

### Phase B — Pipeline thật (STT + diarize + map)

- Job async sau khi có MP3.
- Map heuristic + UI gán lại speaker.
- Lưu JSON + `status`.

### Phase C — Chất lượng

- Enrollment giọng khi prejoin / vào phòng.
- Hoặc recording per-user track.
- Đưa `text_cleaned` + blocks vào module tóm tắt / highlight hiện có.

---

## 8. Tiêu chí “xong” (acceptance)

- [ ] JSON có đủ `meeting_id`, `speakers`, `blocks[].segments`.
- [ ] Mọi `speaker_user_id` **không null** đều thuộc `meeting_participants` của phòng đó.
- [ ] Không xuất hiện user ngoài phòng trong `speakers` / segments.
- [ ] Có thể tải file `.json` từ lịch sử cuộc họp **có ghi âm**.
- [ ] Job thất bại → `status=error` + message, không treo UI.

---

## 9. Kết luận

- Ý tưởng **phân biệt giọng theo đúng người trong phòng → JSON** là đúng product và **làm được** trên codebase hiện tại.
- Đầu vào đã có: **MP3 họp + bảng participants**.
- Việc còn lại: pipeline STT/diarize, bước **map → user_id**, DTO/API/FE theo khuôn dự án.
- Điểm then chốt không phải “có JSON đẹp”, mà là **không gán giọng cho người không vào phòng**, và chấp nhận phase map (heuristic → xác nhận tay → enrollment).

---

*Tài liệu phân tích — chưa phải đặc tả implement chi tiết. Khi implement, ưu tiên Phase A (DTO + API + mock) trước khi gắn PhoWhisper.*
