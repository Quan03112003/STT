# 02 — LLM & Provider

> Dùng DeepSeek trực tiếp. Cấu hình, định tuyến theo tác vụ, và một cảnh báo cần biết trước.
>
> ⬅️ [01 — Tổng quan](01-tong-quan-he-thong.md) · [Về mục lục](../../ARCHITECTURE.md) · ➡️ [03 — Trích dẫn nguồn](03-trich-dan-nguon.md)

---

## 1. Cấu hình

Đã có key DeepSeek → dùng thẳng, không qua trung gian.

```bash
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-...          # key DeepSeek
OPENAI_BASE_URL=https://api.deepseek.com
MODEL_NAME=deepseek-chat
LLM_TEMPERATURE=0.2
```

DeepSeek dùng giao thức **OpenAI-compatible**, nên `ChatOpenAI` gọi thẳng được — hàm
[`get_llm()`](../../src/services/llm.py) đã sẵn sàng, không cần sửa code. Đổi sang provider
khác về sau cũng chỉ là đổi 2 biến môi trường.

---

## 2. Model nào cho tác vụ nào

| Tác vụ | Model | Vì sao |
|---|---|---|
| Curator (sửa chính tả, chấm câu) | `deepseek-chat` | Rẻ, đủ dùng |
| Fact Extractor, Analyst, Planner | `deepseek-chat` | Cần suy luận nhiều bước |
| Critic (kiểm chứng) | `deepseek-chat`, `temperature=0` | Sai ở đây hỏng cả sản phẩm |
| Embedding | **self-host** | Xem cảnh báo §3 |

---

## 3. ⚠️ DeepSeek không có API embedding

Phần RAG **phải tự lo nguồn vector**. Đây không phải trở ngại — với tiếng Việt thì self-host
là lựa chọn đúng dù sao (rẻ hơn, không rate limit, dữ liệu họp không rời hệ thống) — nhưng
phải biết trước, đừng phát hiện lúc đã code xong RAG.

Chi tiết model embedding: [05 — RAG §2](05-rag-va-truy-hoi.md).

---

## 4. Về ý tưởng tự host Qwen

`.claude/claude.md` mục 9 đề xuất tự host SLM (Qwen2.5) để thay bước tóm tắt. **Giữ ý tưởng
nhưng đổi mục tiêu.**

| | Đề xuất cũ | Đề nghị mới |
|---|---|---|
| Qwen làm gì | Thay bước tóm tắt | Làm **Curator** (sửa chính tả, chấm câu) |
| Rủi ro | Cao — tóm tắt là khâu quyết định chất lượng sản phẩm | Thấp — việc máy móc, SLM làm tốt |
| Vẫn giữ được gì | | Câu chuyện "có fine-tune SLM" khi báo cáo |

Tóm tắt là đúng chỗ nên tiêu tiền. Curator thì không.

---

## Đọc tiếp

- [03 — Trích dẫn nguồn](03-trich-dan-nguon.md)
- [08 — Chất lượng & Rủi ro](08-chat-luong-va-rui-ro.md) — theo dõi chi phí qua `usage_logs`
