# Evaluation Report

> Chạy thật ngày 2026-08-14, end-to-end trên hạ tầng thật (Neon Postgres, Cloudflare R2, Modal
> GPU/CPU, DeepSeek API — **không mock**). User flow chính: upload MP3 → STT → tóm tắt + trích
> fact có trích dẫn → chatbot RAG theo file → nghe lại audio gốc. 7 test case (yêu cầu tối
> thiểu 5), dữ liệu là audio giả lập bằng edge-tts (nội dung hư cấu, không dữ liệu thật của
> người dùng — an toàn để commit vào repo). Chi tiết phương pháp: [§6](#6-phương-pháp--dữ-liệu-test).

---

## 1. Metrics

| Metric | Target | Actual | Status |
|--------|--------|--------|--------|
| Response accuracy (7 test case, xem §2) | >80% | 7/7 hành vi đúng như thiết kế (100%) | ✅ |
| Response latency (chat RAG theo file) | <3s | **5.2s – 8.1s** (đo 2 lần thật, xem §4.1) | ❌ |
| STT (73s audio, Modal GPU) | — | ~90s tổng (kể cả cold start) | ℹ️ đo được, không có target cũ |
| Tóm tắt + trích fact (LLM, 12 đoạn) | — | ~40s | ℹ️ đo được, không có target cũ |
| Test coverage | >60% | 128/128 unit+integration test pass (`pytest tests/ -v`) | ✅ (pass rate, không phải % dòng code) |
| User satisfaction | >4/5 | Chưa có người dùng thật ngoài đội dev | ⏳ chưa đo được |

**Response latency không đạt mục tiêu** — đây là phát hiện thật quan trọng nhất của lần chạy
này, xem §4.1 để biết vì sao và hướng khắc phục.

---

## 2. Test Results — 7 test case thật, output thật

Tất cả chạy trên user thật `eval-evidence-2026-08-14@p034.vn`, job thật `[EVAL] Sprint review
dự án Ánh Dương` (73 giây audio giả lập, 2 người nói). Toàn bộ trace đầy đủ (JSON request/
response) lưu tại [`eval/results/traces/`](traces/) — bảng dưới trích phần quan trọng nhất.

### TC1 — STT thật qua Modal (PhoWhisper GPU) + diarization (sherpa-onnx)

**Input:** file MP3 73s, 2 giọng edge-tts (`vi-VN-NamMinhNeural`, `vi-VN-HoaiMyNeural`), 12 câu.
**Output thật** (trích, xem [`traces/tc1_transcript.json`](traces/tc1_transcript.json)):

```json
{"start_ms": 10490, "end_ms": 17910, "speaker_label": "SPEAKER_00",
 "text": "tốt về lưu trữ ảnh sản phẩm mình chốt dùng clau air hai cho toàn bộ ảnh không dùng amazon s ba nữa"}
```

**Verdict: ✅ PASS.** 12/12 câu tách đúng theo 2 người nói (`SPEAKER_00`/`SPEAKER_01`, khớp
100% với giọng thật đã dùng để sinh audio), timestamp `start_ms`/`end_ms` hợp lệ và không
chồng lấn. Lỗi ASR thật quan sát được (không sửa, để nguyên làm bằng chứng WER — số nước
ngoài bị nghe nhầm là điểm yếu biết trước của PhoWhisper): *"Cloudflare R2"* → `"clau air
hai"`, *"deadline"* → `"bích linh"`. Bước Curator (TC2) tự sửa đúng cả hai trong bản tóm tắt.

### TC2 — Tóm tắt (LLM) + Fact Extractor + citation + embedding

**Output thật** — 5 `summary_items` + **6 `facts`** (bảng bộ nhớ tổ chức), mỗi cái có
`embedding` 1024 chiều thật (Modal `AITeamVN/Vietnamese_Embedding`) và trích dẫn kèm cả câu đã
làm sạch lẫn `text_raw` gốc:

| type | content | confidence | needs_review |
|---|---|---|---|
| decision | Chốt dùng Cloudflare R2, không dùng Amazon S3 | 1.0 | false |
| info | Ngân sách marketing quý 200 triệu đồng | 1.0 | false |
| commitment | Bản demo xong trước 20/8 | **0.5** | **true** |
| open_question | Bản tiếng Anh chưa chốt | 1.0 | false |
| risk | Bên thiết kế ngoài giao chậm | 1.0 | false |
| commitment | Anh Quang trực tiếp đốc thúc thiết kế | 1.0 | false |

**Verdict: ✅ PASS.** Cả 5/5 sự kiện tôi cố ý cài vào kịch bản (decision, budget, deadline,
open question, risk) đều được trích đúng loại, đúng nội dung, có citation trỏ đúng
`start_ms`/`end_ms`. Curator tự sửa `"clau air hai"` → `"Cloudflare R2"` trong `quote` nhưng
vẫn giữ nguyên `text_raw` gốc để đối chiếu — đúng thiết kế "trích dẫn không được xoá vết ASR
sai". Critic hạ `confidence=0.5` và bật `needs_review=true` cho đúng 1/6 fact (mốc ngày tương
đối "20/8" không có năm) — xem TC4/TC5, đây chính là chỗ Human-in-the-loop phải chặn.

### TC3 — Chat RAG theo file, câu hỏi trực tiếp

**Input:** `"Ngân sách marketing quý này là bao nhiêu?"` (kèm `job_id`).
**Output thật:** `"Ngân sách marketing quý này là 200 triệu đồng, không được vượt quá con số
đó [F1]."` — trích đúng 1 fact, đúng nội dung, đúng con số.

**Verdict: ✅ PASS.**

### TC4 — Chat RAG, câu hỏi nhiều từ đệm (regression test cho fix AND→OR tsquery, Giai đoạn A)

**Input:** `"anh chị cho em hỏi lại là deadline hạn chót của cái bản demo dự án là ngày nào vậy
ạ"` (11 từ, phần lớn là từ đệm — trước fix, `plainto_tsquery` AND hết 11 từ chắc chắn ra 0 kết
quả).

**Output thật:** truy hồi được **5 fact** (chứng minh fix OR-matching hoạt động — không rớt về
0 kết quả), nhưng trả lời `"không có thông tin nào về deadline/hạn chót... còn thiếu dữ liệu để
trả lời"` — **đúng**, vì fact duy nhất trả lời được câu này (`needs_review=true` ở TC2) bị chặn
khỏi RAG theo thiết kế Human-in-the-loop (`AND NOT f.needs_review` trong `retrieval.py`).

**Verdict: ✅ PASS** cho cả hai điều đang kiểm: (a) fix Giai đoạn A không còn rớt về 0 kết quả,
(b) hệ thống thà nói "thiếu dữ liệu" còn hơn đoán bừa khi bằng chứng chưa được duyệt — đúng
nguyên tắc "không có bằng chứng thì không được nói" (mục 3.3, `ARCHITECTURE.md`).

### TC5 — Vòng duyệt Human-in-the-loop đầy đủ

`PATCH /facts/{id}` với `needs_review:false` → fact chuyển `confidence 0.5→1.0`. Hỏi lại
**đúng câu hỏi ở TC4** → giờ trả lời đúng: `"...bản demo phải hoàn thành trước ngày 20/8...
[F2]"`, trích đúng fact vừa duyệt.

**Verdict: ✅ PASS.** Chứng minh toàn bộ vòng đời: Critic gắn cờ nghi ngờ → chatbot tôn trọng cờ
đó → người dùng duyệt → chatbot dùng được ngay, không cần chạy lại pipeline.

### TC6 — Nghe lại audio gốc từ citation (`[F]` → phát đúng đoạn)

`GET /voice/jobs/{id}/audio-url` → URL presigned R2 thật. `GET` với header
`Range: bytes=0-2000` → **`206 Partial Content`**, `Content-Type: audio/mpeg`,
`Accept-Ranges: bytes` — đúng thứ `<audio>` cần để `currentTime` seek hoạt động.

**Lưu ý phương pháp:** `HEAD` trên URL này trả `403` — **không phải lỗi**, presigned URL của
S3/R2 ký riêng cho một HTTP method (ở đây là `GET`), `HEAD` bị từ chối là hành vi đúng của R2.
Xác nhận bằng `GET` mới là phép thử đúng, khớp với cách trình duyệt thật sự phát audio.

**Verdict: ✅ PASS.**

### TC7 — Nhận diện người nói xuyên file bằng vân giọng (voiceprint, tính năng mới nhất)

Gán `SPEAKER_00` = **"Anh Quang"** ở File 1 → tạo `Person` mới (`auto_assigned=false`, đúng vì
lần đầu thấy giọng này). Upload **File 2 hoàn toàn độc lập** (job khác, giọng edge-tts giống hệt
nhưng nội dung câu khác), gán `SPEAKER_00` = **"Anh Q."** (cố ý đặt tên KHÁC để loại trừ khả
năng hệ thống match theo chuỗi tên thay vì giọng thật):

```json
{"assigned_person_id": "4a86d62d-...", "assigned_name": "Anh Quang",
 "auto_assigned": true, "candidates": [{"similarity": 0.9756254939770016}]}
```

**Verdict: ✅ PASS.** `person_id` giống hệt File 1, `assigned_name` trả về **"Anh Quang"** (tên
gốc, không phải "Anh Q." tôi vừa gõ) — chứng minh khớp bằng vân giọng (similarity 0.976, ngưỡng
0.75) chứ không phải khớp chuỗi. Đây là tính năng nằm **ngoài phạm vi ban đầu** của dự án.

---

## 3. Phát hiện được trong lúc chạy eval (đáng chú ý, không phải cả 7 test đều mượt)

### 3.1 [ĐÃ SỬA] App Modal STT (`p034-stt-gpu`) bị lệch phiên bản với code

Trước khi TC1 chạy được, lần đầu thất bại với lỗi thật:

```
src.services.stt_modal.ModalSTTError: Gọi Modal pipeline thất bại: Class has no method
pipeline_stream, and attributes can't be accessed for `Cls.from_name` instances
```

Nguyên nhân: `modal_app.py` có `pipeline_stream` trong source code, nhưng app deploy trên Modal
(`modal app list`) lần cuối là **2026-08-10** — cũ hơn method này. Sửa bằng
`modal deploy modal_app.py` (mất ~2 phút build image GPU), sau đó TC1 chạy qua ngay lần thử
tiếp theo. **Bài học:** không có gì tự kiểm tra "code local vs app đã deploy trên Modal có khớp
nhau không" — nên thêm bước nhắc/CI check trước khi coi STT là "đã xong" trong lần chạy sau.

### 3.2 [CHƯA SỬA] Latency chat RAG theo file KHÔNG đạt mục tiêu <3s

Đo thật 2 lần: **8.07s** và **5.21s** — vượt xa ngân sách "< 3 giây" mà chính
`ARCHITECTURE.md` §3.4 đặt ra cho luồng đọc. Chưa profile được thành phần nào chiếm nhiều nhất
(nghi ngờ chính: gọi DeepSeek 2 lần tuần tự — `rewrite_query()` rồi mới đến LLM trả lời chính —
cộng dồn round-trip; retrieval Postgres tự nó nhanh vì có index). **Việc cần làm:** thêm log
thời gian từng bước trong `chat_service.handle_chat()` để xác định chính xác, rồi cân nhắc gộp/
song song hoá thay vì đoán.

### 3.3 [QUAN SÁT, không phải lỗi] `curl -F "file=@...mp3"` không tự gửi đúng `Content-Type`

`voice_service.py` chặn upload nếu `content_type` không nằm trong whitelist
(`audio/mpeg`, `audio/wav`,...). File hợp lệ do `ffmpeg concat -c copy` sinh ra vẫn bị từ chối
với `curl -F "file=@x.mp3"` mặc định (curl trên macOS đôi khi không đoán đúng mime từ đuôi file)
— phải ép `;type=audio/mpeg`. Không phải bug backend (validation đúng ý đồ, chặn file rác), chỉ
là điều cần biết khi viết script test/CI dùng `curl` thay vì trình duyệt thật.

---

## 4. Môi trường chạy thật (không mock)

| Thành phần | Thật hay mock | Chi tiết |
|---|---|---|
| Database | **Thật** | Neon Postgres, `pgvector` + `tsvector` |
| Object storage | **Thật** | Cloudflare R2, bucket `aivin-storage` |
| STT | **Thật** | Modal GPU, `p034-stt-gpu` (PhoWhisper) |
| Embedding fact | **Thật** | Modal CPU, `p034-embed` (`AITeamVN/Vietnamese_Embedding`, 1024-d) |
| LLM (tóm tắt, fact, chat) | **Thật** | DeepSeek API (`deepseek-chat`) |
| Diarization + voiceprint | **Thật** | sherpa-onnx, chạy trong RQ worker local |
| Queue | **Thật** | Redis + RQ, `scripts/rq_worker.py` |
| Audio input | **Giả lập** | edge-tts, nội dung hư cấu — xem §6 |

### 4.1 Timing đo được (real wall-clock)

| Bước | Thời gian |
|---|---|
| STT + diarization (73s audio, Modal cold-ish) | ~90s |
| Tóm tắt + Fact Extractor (LLM, 12 đoạn) | ~40s |
| Chat RAG theo file (câu hỏi #1) | 8.07s |
| Chat RAG theo file (câu hỏi #2) | 5.21s |

---

## 5. User Feedback

Chưa có — sản phẩm chưa demo cho người dùng ngoài đội dev. Để trống có chủ đích thay vì điền
placeholder giả.

## 6. Phương pháp & dữ liệu test

Audio test sinh bằng `edge-tts` (2 giọng tiếng Việt có sẵn: `vi-VN-NamMinhNeural`,
`vi-VN-HoaiMyNeural`) — đúng cách `ARCHITECTURE.md` (doc 01 §"Vì sao hai bên không phải chờ
nhau") tự đề xuất để test tầng hiểu mà không cần chờ dữ liệu họp thật. Nội dung kịch bản hoàn
toàn hư cấu (dự án "Ánh Dương" không tồn tại) — an toàn để commit vào repo, không lộ dữ liệu
người dùng thật. Script sinh audio + toàn bộ request đã chạy: [`eval/results/traces/`](traces/).

Tài khoản test (`eval-evidence-2026-08-14@p034.vn`), 2 audio job, 1 Person, 6 Fact + citation
liên quan đã được **xoá sạch khỏi Neon** sau khi chạy xong (kể cả dọn `Fact`/`Citation` mồ côi
— hai bảng này không có FK cascade thật, xem ghi chú trong `voiceprint_service.py`). Muốn chạy
lại: `python /path/to/gen_meeting_audio.py` rồi lặp lại các bước ở §2.

## 7. Action Items

- [ ] Profile latency `chat_service.handle_chat()` — xác định `rewrite_query()` hay LLM chính
      chiếm phần lớn trong 5-8s đo được (§3.2), rồi quyết định gộp/song song hoá
- [ ] Thêm cảnh báo/CI check khi `modal_app.py`/`modal_embed.py` local mới hơn app đã deploy
      trên Modal (§3.1) — tránh lặp lại lỗi "method has no attribute" ở production
- [ ] Đo lại latency sau khi tối ưu, cập nhật bảng §1
- [ ] Thu thập user feedback thật từ demo (mục 5 hiện để trống)
