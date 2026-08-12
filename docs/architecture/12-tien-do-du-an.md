# 12 — Tiến độ dự án (module 5.1: Tóm tắt cuộc họp từ MP3)

> Cập nhật: **2026-08-11**. Tài liệu này ghi lại **trạng thái thật của code**, không phải kế
> hoạch — đọc trước khi bắt tay vào module 5.1 để biết cái gì đã chạy được, cái gì còn thiếu,
> tránh làm lại hoặc giả định sai. Liên quan trực tiếp tới [11 — Hạn chế & hướng mở rộng](11-han-che-va-huong-mo-rong.md)
> (tài liệu đó chẩn đoán vấn đề; tài liệu này ghi lại phần đã sửa).

---

## Luồng end-to-end: **chạy được, đã kiểm chứng bằng file thật**

```
Upload MP3 → R2 → RQ queue → STT (Modal GPU hoặc local CPU) ∥ Diarization (CPU)
    → ghép người nói vào transcript → sửa tay + đặt tên người nói (tuỳ chọn)
    → 4 agent tóm tắt (Curator → Analyst → Critic → Highlighter) → lưu DB
```

Mọi mắt xích trên đã chạy thành công trên dữ liệu thật của người dùng (không phải dữ liệu giả), kể cả trường hợp lỗi thật gặp phải khi vận hành.

---

## 1. Hàng đợi nền — RQ (đã chốt, thay `BackgroundTasks`)

**Quyết định**: dùng **RQ**, không dùng Celery. Đã cập nhật vào `.claude/claude.md` §8.

- `src/queue.py` — kết nối Redis, queue `audio` dùng chung cho cả STT lẫn tóm tắt (cố ý không tách nhiều queue — máy dev nhiều lõi mà chạy 2 job PhoWhisper cùng lúc thì cả hai đều chậm hơn).
- `scripts/rq_worker.py` — worker `SimpleWorker` (không fork mỗi job) để giữ model PhoWhisper ấm giữa các lần chạy, kèm luồng nhịp tim tự viết (`WorkerCoNhipTim`) đập mỗi 30s.
- `src/services/job_status_service.py` — đối chiếu trạng thái RQ (Redis) với `audio_jobs.status` (Postgres) mỗi lần đọc job, để phát hiện job kẹt `processing` do worker chết.
- Migration `e1f4b8d37c92`: thêm `audio_jobs.rq_job_id` để nối hai nguồn sự thật trên.

**Đã sửa dứt điểm**: lỗi job kẹt `processing` vĩnh viễn khi restart server (nguyên nhân gốc mô tả ở [11 §1a](11-han-che-va-huong-mo-rong.md#1a--job-chết-âm-thầm)) — kiểm chứng bằng cách SIGKILL worker thật, job được phát hiện chết và chuyển `error` trong ~93 giây thay vì kẹt mãi mãi.

**CÒN MỘT BUG CHƯA ROOT-CAUSE**: cơ chế nhịp tim (`_worker_con_song()` trong `job_status_service.py`) hiện **bị vô hiệu hoá tạm thời**. Quan sát được trên máy thật: worker đang chạy bình thường (CPU >0%, RSS tăng dần) nhưng key `rq:worker:<name>` trong Redis vẫn hết hạn, khiến `Worker.all()` trả về rỗng — nếu bật lại sẽ báo chết oan job đang chạy tốt. Đã chọn hướng an toàn: thà job kẹt lâu hơn (người dùng bấm lại tay) còn hơn giết nhầm việc đang chạy. Xem docstring đầy đủ tại `job_status_service.py:_worker_con_song()`.

---

## 2. STT — hai backend, chọn qua `.env`

- `stt_backend: local | modal` (`src/config.py`).
- **`local`**: PhoWhisper qua faster-whisper, chạy tại máy (`transcription.py`). Trên Mac (M1) chỉ chạy được CPU — CTranslate2 không hỗ trợ Metal/MPS.
- **`modal`**: gửi file sang GPU thuê của Modal (`modal_app.py`, deploy bằng `modal deploy modal_app.py`; client gọi ở `src/services/stt_modal.py`).

**Đã đo thật** (không phải ước lượng): PhoWhisper trên GPU T4 (Modal) ≈ **0,05× thời gian thật**, tức nhanh hơn CPU khoảng 20 lần.

---

## 3. Speaker diarization — sherpa-onnx, chạy song song với STT

- `src/services/diarization.py` — wrapper sherpa-onnx, model tải qua `scripts/download_diarization_models.sh` (bản macOS/Linux, tương đương `.ps1` gốc của Windows).
- `src/services/diarize_stt.py` — `diarize_and_transcribe()`: chạy STT và diarization **song song** bằng `ThreadPoolExecutor`, rồi ghép nhãn người nói vào từng từ theo mốc thời gian (`_assign_words_to_turns`).
- **Đã đo thật**: diarization trên CPU (6 luồng, đã tinh chỉnh từ 8) ≈ **0,69× thời gian thật** — chậm hơn STT-trên-GPU khoảng 14 lần. **Đây là nút cổ chai thật của cả pipeline hiện tại**, không phải STT nữa.

---

## 4. Tiến độ % hiển thị trên giao diện — số thật, không phải giả lập

- `progress_stt` / `progress_diarize` (migration `f2a6c9d84b31`) — hai cột riêng, KHÔNG gộp chung một %, vì hai việc nhanh chậm lệch nhau ~14 lần; gộp lại thanh sẽ vọt lên rồi đứng im rất lâu, giống bị treo.
- Nguồn số: callback thật của sherpa-onnx (`process(samples, callback)`) và mốc `segment.end` của faster-whisper khi duyệt generator — không phải ước lượng theo thời gian trôi.
- Hai thread ghi tiến độ song song, gom qua khoá (`threading.Lock`) rồi để luồng chính (rảnh vì đang chờ `future`) đẩy xuống DB — SQLAlchemy Session không thread-safe nên hai callback tuyệt đối không được tự commit.
- Giao diện (`VoiceAiPanel.tsx`, `ThanhTienDo`): nhãn "đang phân tích..." + chấm nhấp nháy khi chưa có % thật (đo được: diarize mất ~20s mới có mốc đầu, STT-Modal chỉ báo mốc đầu ở ~87%) — tránh hiện `0%` đứng yên trông như treo.

---

## 5. Sửa transcript + đặt tên người nói + nghe audio gốc — mới, đã kiểm chứng

- `PUT /voice/jobs/{id}/transcript` — sửa câu chữ (ghi `text_cleaned`, KHÔNG đụng `text_raw`) và đổi tên hàng loạt cho một nhãn `SPEAKER_0x` (áp dụng cho **mọi** đoạn cùng job mang đúng nhãn đó).
- `GET /voice/jobs/{id}/audio-url` — URL tạm ký từ R2, để nghe lại đúng đoạn audio gốc khi cần xác định `SPEAKER_0x` là ai.
- `frontend/components/voice/TranscriptEditor.tsx` — sửa **tại chỗ** trong đúng khối đang xem (không phải popup/modal riêng), có nút ▶ nghe theo từng người nói lẫn từng dòng.
- Đã kiểm chứng bằng service gọi trực tiếp trên job thật: sửa 1 dòng + đổi tên `SPEAKER_01` áp dụng đúng 43/43 dòng cùng job, rồi khôi phục lại nguyên trạng.

---

## 6. Lỗi LLM trả về `None` — đã vá xuyên suốt cả 4 agent

**Lỗi gặp thật khi tóm tắt file 136 đoạn** (nhiều người nói, câu rất ngắn — do diarization sinh ra): `Curator: 'NoneType' object has no attribute 'segments'`.

**Nguyên nhân gốc**: `with_structured_output(method="function_calling")` (DeepSeek) không phải lúc nào cũng raise khi LLM không gọi đúng function — có lúc trả `None` thẳng. Code cũ chỉ bọc `try/except` quanh `ainvoke()`, còn dòng đọc thuộc tính (`result.segments`) nằm ngoài, nên `None` lọt qua rồi vỡ thành `AttributeError` khó hiểu, sập cả pipeline.

**Đã sửa tận gốc**, không chỉ vá Curator:
- `src/services/llm.py:ainvoke_ket_qua()` — helper dùng chung, retry 1 lần cho cả hai trường hợp (raise và trả `None`), raise lỗi rõ ràng nếu vẫn hỏng.
- Áp dụng ở **Curator** (giữ `text_raw` cho đoạn hỏng — không phải lỗi retry, mà là fallback có sẵn), **Analyst** (trước đây **không có bất kỳ bảo vệ nào** — đã thêm), **Critic** (giữ nguyên `verdict="partial"` khi hỏng).
- **Highlighter đã an toàn từ trước** — không cần sửa (đọc thuộc tính nằm trong cùng khối `try`).
- Kiểm chứng lại bằng đúng file 136 đoạn từng gây lỗi: lô `S61` hỏng đúng 2 lần (bằng chứng LLM thật sự có lúc trả `None`), nhưng lần này pipeline **tự phục hồi**, không sập.

---

## 7. Auth — sửa race condition refresh token

- **Bug**: giao diện poll job mỗi 2s, backend xoay vòng refresh token (mỗi lần refresh thu hồi token cũ). Nhiều request cùng nhận `401` một lúc → nhiều lời gọi `refreshSession()` chạy song song → cái sau dùng token đã bị cái trước thu hồi → `authStore.clear()` → tự động đá về `/login` dù refresh token vẫn còn hạn.
- **Đã sửa** (`frontend/lib/api.ts`): gộp mọi lời gọi `refreshSession()` đồng thời thành một request duy nhất (single-flight), và bỏ điều kiện `authStore.getToken()` chặn retry sau khi token đã bị xoá.
- Kiểm chứng bằng đối chứng thật (không phải suy luận): code cũ 5 request đồng thời → 3/5 thất bại; sau khi vá → 1 request thật gửi lên server, 5/5 thành công.

---

## 8. Chưa làm / còn treo (đọc trước khi động vào các phần liên quan)

| Việc | Trạng thái |
|---|---|
| Cắt audio highlight thật bằng ffmpeg | Chưa — `AudioHighlight` chỉ lưu mốc thời gian, `audio_jobs.highlight_object_key` luôn NULL |
| Nhịp tim RQ phát hiện worker chết nhanh | Tạm tắt — xem mục 1, còn bug chưa root-cause |
| Diarization là nút cổ chai (0,69× vs 0,05× của STT) | Chưa tối ưu — 3 hướng đã nêu ở [11 §2](11-han-che-va-huong-mo-rong.md#2--nhận-diện-và-ghi-nhớ-giọng-nói-người-cũ): tăng thread, chia file song song, hoặc đưa lên GPU |
| Fact Extractor (tiền đề cho Personalizer, §3 tài liệu 11) | Chưa có — `src/agents/nodes/` chỉ có curator/analyst/critic/highlighter |
| 4 bảng lạ trên Neon (`meeting_rooms`, `meeting_sessions`...) | Đã phát hiện, **chưa xử lý** — nghi xung đột với nhánh LiveKit, cần bàn với người phụ trách |
| Nhận diện lại người nói cũ qua nhiều file (embedding giọng) | Chưa làm — mới có gán tên thủ công theo từng file (mục 5 ở trên) |
