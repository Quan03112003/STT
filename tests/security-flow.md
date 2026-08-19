# Luồng bảo mật P-034 (khớp code, không nói “triệt để”)

File này thay lời nhận xét trong `tests/security.md`. `security.md` là bài review [docs/plo6-an-toan-va-kiem-soat-ai.md](../docs/plo6-an-toan-va-kiem-soat-ai.md), không phải đặc tả.

## Đúng với code

- RAG chặn fact chưa duyệt **trong SQL**: `dieu_kien_acl()` + `AND NOT f.needs_review` (`src/services/retrieval.py`). UI vẫn hiện fact `needs_review` để host duyệt — không “triệt tiêu tầng Application”.
- Fact/job người khác: **404** (`fact_service`, `voice_service`). Họp: người ngoài phòng cũng **404** sau hook `src/security/acl_404.py` (trước đây một số API trả 403).
- Lỗi 500: `"Có lỗi xảy ra, vui lòng thử lại."` — không lộ stack (`src/core/exceptions.py`).
- Fact Extractor / Query Rewriter: Pydantic. Câu trả lời RAG vẫn là **text tự do**.
- STT mặc định **PhoWhisper local**. Nếu `stt_backend=modal` thì **audio được gửi sang Modal**. Transcript vẫn đưa LLM ngoài (DeepSeek). LiveKit Cloud thấy media lúc đang họp. Không phải “nội bộ hoàn toàn / triệt để”.

## Rủi ro đã có lớp chặn mới (file trong `src/security/`, không sửa graph)

1. **Prompt injection** — `prompt_guard.py` bọc `handle_chat`: giới hạn 2000 ký tự; chối `ignore previous`, `system prompt`, `dump all facts`, `bỏ hết hướng dẫn`. ACL SQL vẫn chỉ chặn **xuyên user**. FE render RAG bằng text node (`SafeText`), không `dangerouslySetInnerHTML`.
2. **HITL transcript họp** — bảng `meeting_transcript_reviews`. Host duyệt tại `/dashboard/meetings/{id}/review` (`POST .../transcript/review`). Chưa duyệt thì summary = `waiting_review`, không chạy pipeline. Fact sau pipeline vẫn có `needs_review`.
3. **Lưu MP3** — không ghi `{user_id}.json` cạnh file. Path phải là UUID (chống `../`). Có R2 thì upload thêm + presigned; local vẫn dùng khi chưa cấu hình R2. Retention: `scripts/purge_old_meeting_recordings.py` (mặc định 90 ngày), **giữ** tóm tắt/fact trên DB.

## Cách gắn (tránh conflict `routes.py`)

`src/api/endpoints/meeting_summary.py` gọi `install_security_hooks(router)` — file này chỉ có trên nhánh họp LiveKit, không đụng `chat_service.py` / `routes.py` / agent nodes.
