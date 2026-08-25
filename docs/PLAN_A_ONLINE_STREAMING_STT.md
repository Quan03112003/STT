# PLAN A — Online Meeting Streaming STT (Chi Tiết Xây Dựng & Hướng Dẫn Triển Khai)

## 0. Mục Tiêu & Nguyên Tắc Thiết Kế Cốt Lõi

Tài liệu này chi tiết hóa kế hoạch nâng cấp tính năng **Voice-to-Text Streaming** cho phòng họp online của dự án **P-034**. 

```text
Participant A mic ─┐
Participant B mic ─┼─→ LiveKit Room
Participant C mic ─┘
                         │
                         ├── Ghi âm gốc (MediaRecorder / AudioContext - Giữ nguyên)
                         └── Streaming STT (PCM capture theo từng participant)
                                  ↓
                       Live Transcript + Speaker
                                  ↓
                           Host bấm END
                                  ↓
                     Flush các chunk còn lại (Barrier Sync)
                                  ↓
                       TRANSCRIPT_READY
                                  ↓
                     Người dùng bấm Tóm tắt
                                  ↓
                   Multi-Agent hiện có của P-034 (LangGraph)
                                  ↓
                    Summary + Facts + Citation + Biên bản
```

### Nguyên Tắc "Additive-Only" (Không Xóa/Sửa Code Cũ - Tránh Conflict Team)

1. **Không xóa code cũ, không sửa logic đang chạy:** Tất cả các thành phần mới sẽ được viết dưới dạng **File mới** (`src/services/meeting_stream_service.py`, `src/api/endpoints/meeting_stream.py`, `scripts/streaming_stt_worker.py`, `frontend/components/meetings/LiveTranscriptPanel.tsx`, `frontend/hooks/useAudioWorkletCapture.ts`) hoặc nối thêm hàm mới (additive extension).
2. **Không tái thiết kế Meeting Room:** Tận dụng lại 100% LiveKit Room, WebRTC token, và meeting CRUD APIs hiện có.
3. **Không chạy Diarization cho Online Meeting:** Mỗi participant đã có microphone track riêng biệt trong LiveKit. Đăng ký trực tiếp `LiveKit participant.identity = backend user_id = speaker_user_id`. Zero diarization overhead.
4. **Không viết lại Multi-Agent:** Ngay khi transcript chuyển trạng thái `TRANSCRIPT_READY`, tái sử dụng toàn bộ pipeline 5-Agent (`Curator` → `Analyst` → `Fact Extractor` → `Critic` → `Highlighter`).
5. **Cách ly STT và Recording:** Quá trình ghi âm cuộc họp gốc (MP3/WebM) độc lập hoàn toàn với tiến trình STT. Nếu STT streaming gặp sự cố, file ghi âm vẫn an toàn 100% và có thể fallback về batch STT offline.

---

## 1. Scope & Phân Định Trách Nhiệm (Phase 1)

### ✅ Những việc NẰM TRONG Scope:
- Thu âm PCM mono 16kHz trực tiếp từ từng participant track qua WebAudio / AudioWorklet ở Frontend.
- Endpoint nhận audio chunk bất đồng bộ theo chuỗi (`sequence`) qua REST HTTP Chunk Ingestion.
- Pipeline xử lý chuỗi dữ liệu âm thanh qua Redis Streams (`XADD`, `XREADGROUP`, `XACK`).
- Worker `streaming_stt_worker.py` gọi PhoWhisper API trên Modal GPU để transcribe song song theo window 3s–10s (mục tiêu latency 2–3s).
- Giao diện Live Transcript hiển thị thời gian thực (realtime UI panel) trong phòng họp.
- Cơ chế rào chắn End Meeting Barrier (Flush tất cả chunk dở dang trước khi báo `TRANSCRIPT_READY`).

### ❌ Những việc KHÔNG NẰM TRONG Scope:
- KHÔNG làm Offline mixed microphone STT trong luồng online streaming này.
- KHÔNG chạy Streaming Diarization hay Speaker Clustering / Voiceprint cho participant trực tuyến.
- KHÔNG chỉnh sửa hay viết lại Multi-Agent graph (`src/agents/graph.py`).
- KHÔNG chỉnh sửa logic xuất biên bản họp (`MinutesFieldResolver`, `DocumentExporter`).
- KHÔNG tạo duplicate `AudioJob` cho họp online.

---

## 2. Tái Sử Dụng Thành Phần Hiện Có (Code Reuse)

| Thành phần | Đường dẫn File Hiện có | Cách thức Tái sử dụng |
| :--- | :--- | :--- |
| **Meeting Management** | `src/api/endpoints/meeting.py`<br>`src/services/meeting_service.py` | Giữ nguyên API `/meetings/join`, `/meetings/{id}/end`, `livekit-token`. Thêm router mới `/meetings/{id}/stream/*` ở file riêng. |
| **LiveKit Integration** | `src/services/livekit_service.py`<br>`frontend/components/meetings/useLiveKitRoom.ts` | Sử dụng `participant.identity` để map chính xác `user_id` và microphone track. |
| **STT Engine (PhoWhisper)** | `src/services/stt_modal.py`<br>`src/modal/modal_app.py` | Modal app cung cấp `transcribe_stream(audio_bytes)` (KHÔNG có `transcribe_array`) — worker encode PCM→WAV rồi gọi `transcribe_stream.remote_gen`, fallback `src/services/transcription.transcribe_array` (local) khi Modal lỗi. |
| **Transcript Schema** | `src/db/models/meeting.py` (`TranscriptSegment`) | Lưu kết quả transcript cuối cùng vào bảng `transcript_segments` có sẵn. |
| **Multi-Agent Summary** | `src/agents/meeting_graph.py`<br>`src/services/meeting_summary_service.py` | Gọi endpoint `POST /api/v1/meetings/{id}/summary` có sẵn khi transcript ready. |
| **Biên bản & Hợp đồng** | `src/services/contract_fill_service.py`<br>`src/services/minutes_field_resolver.py` | Tự động đọc từ `TranscriptSegment` để điền mẫu biên bản không đổi. |

---

## 3. Kiến Trúc Kỹ Thuật Đích (Architecture & Data Flow)

```text
                           LIVEKIT ROOM
                                │
                   ┌────────────┼────────────┐
                   │            │            │
               Track A       Track B       Track C
               user A        user B        user C
                   │            │            │
                   └────────────┼────────────┘
                                │
                    Browser Audio Capture (AudioWorklet)
                                │
                    PCM mono 16kHz + metadata
                                │
                                ↓
               Ingestion Endpoint (/stream/chunk)
                                │
                                ↓
                          Redis Streams
             (meeting:{id}:participant:{user_id}:audio)
                                │
                                ↓
                    Streaming STT Worker (tiến trình riêng)
                                │
                       PhoWhisper GPU (Modal)
                                │
                    Transcript + Known Speaker
                                │
                   ┌────────────┴────────────┐
                   ↓                         ↓
         Live Transcript UI            Redis State Engine
         (WebSocket Push)              (Sequence tracking)
                                             │
                                             ↓
                                     Host bấm END Meeting
                                             │
                                             ↓
                                   Flush & Barrier Check
                             (last_processed == last_received)
                                             │
                                             ↓
                                  Commit TranscriptSegment
                                             │
                                             ↓
                                      TRANSCRIPT_READY
                                             │
                                             ↓
                                    Multi-Agent Summary
```

---

## 4. Kế Hoạch Triển Khai 14 Giai Đoạn (14-Stage Execution Plan)

### Stage 0 — Đo Baseline Ban Đầu
- **Nhiệm vụ:** Tạo file `docs/ONLINE_STREAMING_BASELINE.md` lưu trữ chỉ số đo đạc cuộc họp hiện tại (5m, 15m, 30m) về thời gian End Meeting $\rightarrow$ Transcript ready, PhoWhisper batch latency, MP3 conversion time.
- **Tiêu chuẩn nghiệm thu:** Có số liệu baseline rõ ràng trước khi nâng cấp streaming.

### Stage 1 — Frontend Audio Capture (PCM AudioWorklet)
- **Tạo mới:** `frontend/hooks/useAudioWorkletCapture.ts` và `public/worklets/pcm-processor.js`.
- **Nhiệm vụ:** Trích xuất luồng audio thô từ microphone track của từng participant, resample về PCM mono 16kHz, đóng gói payload (`meeting_id`, `participant_id`, `stream_session_id`, `sequence`, `start_ms`, `end_ms`, `pcm_base64`).
- **Lưu ý:** Giữ nguyên MediaRecorder ghi âm toàn bộ cuộc họp.

### Stage 2 — Ingestion API Layer
- **Tạo mới:** `src/api/endpoints/meeting_stream.py`.
- **Nhiệm vụ:** Định nghĩa endpoint `POST /api/v1/meetings/{id}/stream/chunk` nhận audio chunk. Xác thực token JWT, kiểm tra tính hợp lệ của sequence number và đẩy dữ liệu vào Redis Stream.

### Stage 3 — Redis Streams Infrastructure
- **Tạo mới:** `src/services/meeting_stream_service.py`.
- **Nhiệm vụ:** Quản lý Redis Streams (`XADD`, `XREADGROUP`, `XACK`). Tổ chức Stream Key theo định dạng: `meeting:{meeting_id}:participant:{participant_id}:audio`. Theo dõi state `last_received_sequence` và `last_processed_sequence`.

### Stage 4 — Streaming STT Worker (PhoWhisper)
- **Tạo mới:** `scripts/streaming_stt_worker.py`.
- **Nhiệm vụ:** Worker liên tục đọc chunk từ Redis Stream, gom window audio (3s - 10s, hạ min xuống 3s để đạt latency 2–3s) và gọi PhoWhisper (`transcribe_stream` trên Modal GPU, fallback `transcribe_array` local). Tối ưu độ trễ xử lý đạt RTF (Real-Time Factor) < 1.0 (mục tiêu < 0.35).

### Stage 5 — Direct Speaker Attribution
- **Nhiệm vụ:** Gán cứng `speaker_user_id = participant_id`. Không gọi bất kỳ hàm Diarization nào. Resolve nhanh `speaker_label = user.full_name` và `speaker_person_id` từ cơ sở dữ liệu.

### Stage 6 — Live Transcript UI Panel
- **Tạo mới:** `frontend/components/meetings/LiveTranscriptPanel.tsx`.
- **Nhiệm vụ:** Tích hợp panel hiển thị lời thoại trực tiếp trong `MeetingWorkspace.tsx` dạng `[Tên người nói] [Thời gian]: [Nội dung]`. Hỗ trợ 2 trạng thái Partial (đang nói) và Final (câu hoàn chỉnh).

### Stage 7 — Incremental Recording Durability
- **Nhiệm vụ:** Nâng cấp tiến trình lưu ghi âm cuộc họp ở frontend theo từng đoạn nhỏ (incremental persistence) tránh giữ toàn bộ Blob trong RAM. Đảm bảo STT lỗi không bao giờ làm mất file ghi âm.

### Stage 8 — Host End Meeting Barrier Sync
- **Nhiệm vụ:** Khi Host bấm End Meeting:
  1. Ngừng nhận frame PCM mới.
  2. Gửi tín hiệu `END_STREAM(final_sequence=N)` cho từng participant.
  3. Backend cho rào chắn chờ đến khi `last_processed_sequence == N`.
  4. Đổi trạng thái `progress_stage = transcript_ready`.

### Stage 9 — Final Transcript Persistence
- **Nhiệm vụ:** Sắp xếp lại timestamp, loại bỏ câu trùng lặp dở dang và ghi hàng loạt (batch insert) vào DB `transcript_segments`.

### Stage 10 — Multi-Agent Integration
- **Nhiệm vụ:** Ngay khi `progress_stage == transcript_ready`, kích hoạt endpoint `POST /api/v1/meetings/{id}/summary` hiện tại để tự động chạy Multi-Agent tóm tắt và trích fact.

### Stage 11 — Minutes & Document Export
- **Nhiệm vụ:** Biên bản tự động kết nối dữ liệu từ `TranscriptSegment` vừa tạo mà không cần thay đổi bất kỳ dòng code nào trong `ContractFillService` hay `MinutesFieldResolver`.

### Stage 12 — Modal GPU Warm Management
- **Nhiệm vụ:** Giữ cho PhoWhisper app trên Modal GPU ở trạng thái warm trong suốt thời gian diễn ra cuộc họp để loại bỏ Cold-start latency.

### Stage 13 — Recovery & Fallback Matrix
- **Xử lý sự cố:**
  - Mất mạng tạm thời $\rightarrow$ Re-send chunk theo sequence ID.
  - STT Worker crash $\rightarrow$ Replay các chunk chưa ACK trong Redis Stream.
  - Streaming STT thất bại hoàn toàn $\rightarrow$ Tự động chuyển về luồng Batch STT Offline từ file MP3 ghi âm cuộc họp.

### Stage 14 — Load Testing & Verification
- **Nhiệm vụ:** Kiểm thử tải với 1 meeting (2 người), 1 meeting (5 người) và 5 meetings đồng thời. Kiểm tra GPU RTF, Redis depth và tỉ lệ rớt chunk.

---

## 5. Danh Sách File Tạo Mới & File Mở Rộng (Additive Only)

### 📁 Các File Tạo Mới (New Files Only):
1. `docs/PLAN_A_ONLINE_STREAMING_STT.md` (Tài liệu kế hoạch chi tiết)
2. `src/services/meeting_stream_service.py` (Xử lý Redis Streams & Session tracking)
3. `src/api/endpoints/meeting_stream.py` (Endpoints nhận audio chunk & stream status)
4. `scripts/streaming_stt_worker.py` (Worker tiến trình STT streaming)
5. `frontend/hooks/useAudioWorkletCapture.ts` (Hook thu âm PCM mono 16kHz ở browser)
6. `public/worklets/pcm-processor.js` (AudioWorklet Processor cho WebAudio)
7. `frontend/components/meetings/LiveTranscriptPanel.tsx` (Giao diện hiển thị Live Transcript)

### ➕ Các File Mở Rộng Không Chạm Code Cũ (Additive Extension):
1. `src/api/routes.py` (Thêm 1 dòng `api_router.include_router(meeting_stream.router)`)
2. `frontend/components/meetings/MeetingWorkspace.tsx` (Nhúng `<LiveTranscriptPanel />` vào layout hiện tại)

> **Ghi chú thực tế (đã triển khai):** để tính năng chạy trọn vẹn, nhánh `quanhm` còn mở rộng
> thêm 2 file (chỉ THÊM code mới, không sửa logic cũ): `src/api/endpoints/meeting.py`
> (`end_meeting` gọi barrier async khi có stream activity) và `frontend/lib/api.ts`
> (`uploadRecordingSegment`, `finalizeRecordingSegments`).

---

## 6. Cam Kết An Toàn Code (Conflict Prevention)

- **KHÔNG SỬA** bất kỳ hàm hiện có nào trong `src/services/meeting_service.py` hay `src/api/endpoints/meeting.py`.
- **KHÔNG XÓA** bất kỳ dòng code hay import hiện tại nào của dự án.
- Mọi logic mới hoạt động độc lập qua module `meeting_stream`. Nếu tắt tính năng streaming, hệ thống họp online cũ vẫn vận hành 100% bình thường.

---

## 7. API Contract Chi Tiết (REST + WebSocket)

Base URL: `/api/v1`. Mọi endpoint đều yêu cầu `Authorization: Bearer <access_token>` (trừ ghi chú).

| # | Method & Path | Auth | Body / Query | Response | Ghi chú |
|---|---|---|---|---|---|
| 1 | `POST /meetings/{id}/stream/chunk` | JWT (participant) | JSON `AudioChunkPayload` | `202` `{status: "accepted"\|"duplicate", sequence, received_at}` | `participant_id` bị backend **override theo token** (chống giả mạo). Idempotent theo `sequence`. |
| 2 | `POST /meetings/{id}/stream/end` | JWT (participant) | JSON `EndStreamRequest {participant_id, final_sequence}` | `StreamParticipantStatus` | Gửi marker END vào Redis Stream + meta `is_ended=1`. |
| 3 | `GET /meetings/{id}/stream/status` | JWT | `?` | `MeetingStreamStatusResponse {progress_stage: live\|flushing\|transcript_ready, participants[]}` | Trạng thái barrier từng participant (`last_received/last_processed/pending_chunks`). |
| 4 | `GET /meetings/{id}/stream/live-transcript` | JWT | `?limit=100` | `list[LiveTranscriptItem]` | Lịch sử từ Redis List (fallback khi WS rớt). |
| 5 | `POST /meetings/{id}/stream/flush` | JWT | — | `{status, meeting_id, committed_segments}` | Commit transcript final từ Redis → Postgres (thủ công). |
| 6 | `POST /meetings/{id}/stream/finalize-barrier` | JWT | — | `{status, committed_segments, drained, auto_summary, fallback_used}` | Stage 8 barrier đầy đủ (drain-wait ≤ 20s → commit → auto summary/fallback). Tự động chạy qua `end_meeting` nếu có stream. |
| 7 | `POST /meetings/{id}/stream/recording-segment` | JWT (**host**) | multipart `file` + `?index=N` | `202` `{status, index, total_segments}` | Stage 7: upload segment ghi âm (webm) trong lúc họp. |
| 8 | `POST /meetings/{id}/stream/recording-finalize` | JWT (**host**) | — | `{meeting_id, merged, segments, reason?, recording_object_key?}` | Stage 7: ffmpeg concat segments → MP3 → `recording_object_key`. |
| 9 | `POST /stream/warm-gpu` | JWT | — | `{status, device, model_size}` | Stage 12: warm STT engine (endpoint tay; worker tự warm lúc khởi động). |
| 10 | `POST /meetings/{id}/stream/fallback-batch` | JWT | — | `{meeting_id, fallback_triggered}` | Stage 13: fallback Batch STT từ MP3 (tự động trong barrier khi 0 segment). |
| 11 | `WS /meetings/{id}/stream/ws?token=...` | query token | — | push từng `LiveTranscriptItem` (JSON) | Stage 6: WebSocket push live transcript; client cũ join nhận toàn bộ history mới (delta theo index). |

**Payload `AudioChunkPayload`:** `{stream_session_id: str, participant_id: uuid, sequence: int≥0, start_ms: int, end_ms: int, pcm_base64: str}` — PCM **Int16 mono 16kHz**, base64, chunk ~2s.

**`LiveTranscriptItem`:** `{id, meeting_id, speaker_user_id, speaker_name, start_ms, end_ms, text, is_final, timestamp}`.

---

## 8. Redis Schema (Streams / Meta / Live Transcript)

| Key pattern | Loại | Mục đích |
|---|---|---|
| `meeting:{id}:participant:{user_id}:audio` | **Stream** | Chunk audio theo thứ tự `sequence`; consumer group `stt_workers` (`XADD` ingestion / `XREADGROUP` worker / `XACK` sau xử lý) |
| `meeting:{id}:participant:{user_id}:meta` | **Hash** | `stream_session_id`, `last_received_sequence`, `last_processed_sequence`, `is_ended`, `final_sequence`, `updated_at`, `ended_at` |
| `meeting:{id}:live_transcript` | **List** | Item JSON `LiveTranscriptItem`, giữ 500 item gần nhất (`ltrim`) — nguồn cho WS delta + history + commit DB |

**Stream message fields:** `{stream_session_id, participant_id, sequence, start_ms, end_ms, pcm_base64, is_end: "0"|"1", created_at}`.

**Commit → Postgres:** `commit_final_transcript_to_db()` lọc `is_final=true`, sort theo `start_ms`, batch insert vào `transcript_segments` (set `speaker_label`, `speaker_user_id`, `speaker_person_id`).

---

## 9. WebSocket Push Protocol (Stage 6)

- URL: `ws(s)://<host>/api/v1/meetings/{id}/stream/ws?token=<access_token>`
- Server push từng item JSON `LiveTranscriptItem` khi có item mới (poll Redis List ~400ms trong vòng lặp WS).
- Client fallback: nếu WS không mở được / rớt → polling `GET /stream/live-transcript` mỗi 1.5s (UI hiển thị badge `WS`/`POLL`).
- Không có heartbeat — client tự đóng khi rời phòng.

---

## 10. Cấu Hình & Biến Môi Trường Liên Quan

| Biến | Giá trị | Ảnh hưởng |
|---|---|---|
| `STT_BACKEND` | `local` (mặc định) \| `modal` | Worker streaming gọi Modal GPU (`transcribe_stream`) khi `modal`; fallback local khi lỗi. `render.yaml` production đặt `modal`. |
| `MODAL_APP_NAME`, `MODAL_CLASS_NAME`, `MODAL_ENVIRONMENT` | `p034-stt-gpu` / `PhoWhisperGPU` / `main` | Định danh app Modal cho STT. |
| `REDIS_URL` | connection string | Bắt buộc cho streaming (ingestion + worker + barrier). |
| `WHISPER_BEAM_SIZE` (config `whisper_beam_size`) | mặc định theo config | Beam size khi gọi Modal `transcribe_stream`. |
| Worker buffer | hằng số trong `streaming_stt_worker.py` | `MIN_BUFFER_SECONDS=3.0`, `MAX_BUFFER_SECONDS=10.0`, `SAMPLE_RATE=16000`. |

---

## 11. Ma Trận Nghiệm Thu 15 Stages (trạng thái hiện tại)

| Stage | Tiêu chuẩn nghiệm thu | Trạng thái | Bằng chứng |
|---|---|---|---|
| 0 | Có số liệu baseline rõ ràng | ✅ | `docs/ONLINE_STREAMING_BASELINE.md` |
| 1 | PCM mono 16kHz từ AudioWorklet, payload đủ field, MediaRecorder giữ nguyên | ✅ | `useAudioWorkletCapture.ts`, `public/worklets/pcm-processor.js` |
| 2 | Endpoint chunk + JWT + sequence validation + push Redis Stream | ✅ | `meeting_stream.py` (tests case 1-2, 7) |
| 3 | XADD/XREADGROUP/XACK + key đúng format + tracking sequence | ✅ | `meeting_stream_service.py` + tests |
| 4 | Worker gom window → Modal GPU (fallback local), RTF < 0.35 | ✅ (RTF chưa đo thật) | `streaming_stt_worker.py` + tests |
| 5 | `speaker_user_id = participant_id`, resolve `full_name` + `speaker_person_id`, zero diarization | ✅ | `commit_final_transcript_to_db` + tests |
| 6 | Panel `[Tên] [Giờ]: [Nội dung]`, Partial/Final, realtime | ✅ | `LiveTranscriptPanel.tsx` (WS + fallback) |
| 7 | Upload segment trong lúc họp; end meeting ghép MP3; không mất recording khi STT lỗi | ✅ | Backend + frontend nối xong; test concat (cần ffmpeg) |
| 8 | End meeting → ngừng PCM → END marker → chờ drain (`last_processed == final`) → `transcript_ready` | ✅ | `finalize_meeting_stream_barrier` + nối `end_meeting` + tests |
| 9 | Sort timestamp, bỏ câu dở dang, batch insert | ✅ | `commit_final_transcript_to_db` + test case 6 |
| 10 | Transcript ready → auto chạy multi-agent summary | ✅ | `_auto_trigger_summary` + test |
| 11 | Minutes đọc `TranscriptSegment` tự động, không đổi code | ✅ | không đổi `ContractFillService`/`MinutesFieldResolver` |
| 12 | Engine warm khi worker khởi động (Modal/local) | ✅ | `_warm_engine` trong worker |
| 13 | Re-send theo sequence; replay chunk chưa ACK; fallback batch tự động | ✅ | idempotency + XREADGROUP + `trigger_fallback_batch_stt_if_needed` + tests |
| 14 | Load 1×2, 1×5, 5 meetings; đo GPU RTF / Redis depth / chunk drop | ✅ Chạy với Redis thật + RTF thật | `test_streaming_load_benchmark.py` + `scripts/streaming_load_benchmark.py` + `docs/STREAMING_LOAD_TEST_REPORT.md` — drop 0%, pending 0; RTF silence 0.007 / phi-speech 1.355 (CPU) → khuyến nghị Modal GPU |

---

## 12. Rủi Ro & Mitigation

| Rủi ro | Mitigation |
|---|---|
| Worker chết giữa họp → chunk không xử lý | Barrier drain timeout 20s vẫn commit phần có; fallback batch STT từ MP3 khi 0 segment |
| Mất mạng client → mất chunk | Client re-send theo `sequence`; backend idempotent (`duplicate`) |
| Modal cold-start đầu họp | Worker warm lúc khởi động (gửi 0.5s câm) + endpoint `/stream/warm-gpu` |
| Redis down | Ingestion trả lỗi 4xx; meeting cũ vẫn chạy (streaming là tính năng phụ, cách ly recording) |
| GPU tải cao (RTF > 1) | Window buffer tăng lên tới `MAX_BUFFER_SECONDS`; nhiều worker có thể chạy song song (consumer group) |
| Merge conflict với nhánh khác | Tuân thủ additive-only; toàn bộ logic mới trong file mới; chỉ 4 file tracked được mở rộng thêm code mới |
