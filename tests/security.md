# Security.md — đối chiếu code P-034 (cập nhật sau khi làm 3 phase)

Đây là bài nhận xét [docs/plo6-an-toan-va-kiem-soat-ai.md](../docs/plo6-an-toan-va-kiem-soat-ai.md), không phải đặc tả. Dưới đây là **đúng / thiếu / thừa** so với repo.

## 1. Điểm hợp lý — đã có sẵn, không phải do phase security tạo mới

- **ACL + HITL trong SQL:** `dieu_kien_acl()` và CTE `allowed` có `AND NOT f.needs_review` (`src/services/retrieval.py`). Fact `needs_review=True` không vào RAG. UI vẫn hiện fact chờ duyệt — không “triệt tiêu tầng Application”.
- **STT:** mặc định PhoWhisper **local**. `stt_backend=modal` thì **gửi audio sang Modal**. Transcript vẫn đưa LLM ngoài. LiveKit Cloud thấy media lúc họp. Không “nội bộ hoàn toàn / triệt để”.
- **500:** `"Có lỗi xảy ra, vui lòng thử lại."` — không lộ stack (`src/core/exceptions.py`).
- **404 che ID:** fact/job sẵn có. Họp: hook `src/security/acl_404.py` đổi 403 “không có quyền cuộc họp” → 404. Sai mật khẩu / không phải host vẫn 403.
- **Pydantic:** Fact Extractor / Query Rewriter. RAG answer vẫn text tự do — đã **sanitize XSS + cắt độ dài** ở `sanitize_llm_output`.

## 2. Rủi ro trong bài nhận xét — đã bổ sung (file mới `src/security/`)

| Rủi ro trong security.md | Đã làm | Chưa làm (cố ý) |
|---|---|---|
| Jailbreak / nối `{query}` | Chặn mẫu + max 2000 ký tự trước `handle_chat` | Không sửa `rag_answer.py` (agent node) |
| XSS / phishing từ LLM | Chặn `<script>`, `javascript:`, `onerror` ở input; gỡ khỏi output RAG | Không phải WAF/classifier |
| JSON rác / DoS | Cắt câu trả lời > 8000 ký tự | Không rate-limit HTTP |
| MP3 + JSON trên disk | Không ghi `{user_id}.json`; path phải UUID; R2 nếu có; retention 90 ngày | Không mã hóa disk (at-rest) |
| HITL chỉ ở fact, bỏ transcript | Host duyệt + sửa `text_raw` (vd 500 triệu → 50 triệu) trước tóm tắt | Không duyệt từng câu; không HITL upload MP3 (đã có fact review) |

Gắn hook: 2 dòng cuối `src/api/endpoints/meeting_summary.py` — không sửa `routes.py` / `chat_service.py` / agent graph.

UI soát: `/dashboard/meetings/{id}/review`.

## 3. Ảnh hưởng code khác

- **Bọc** `handle_chat`, `generate_rag_answer`, `get/start/summarize` meeting summary, `_require_member`, `get_meeting`, `_write_meta`, lưu/tải MP3.
- Test cũ truyền `db=None` vẫn chạy (coi như đã duyệt).
- Câu chat thường không đổi. Injection → 400.
- Người ngoài phòng: 404 thay 403 (chỉ câu “không có quyền cuộc họp”).

## 4. Test dữ liệu

`tests/test_security_cases.py` + các file `test_prompt_guard`, `test_transcript_review`, `test_meeting_recording_security`, `test_retrieval`, `test_facts`.
