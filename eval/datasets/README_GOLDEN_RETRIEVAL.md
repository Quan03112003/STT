# Golden Retrieval Dataset — hướng dẫn gán nhãn

Trả lời đúng một câu hỏi: **QueryRewriter có giúp Retrieval tìm đúng fact hơn không?**

- Template: [`golden_retrieval.example.json`](golden_retrieval.example.json) (synthetic, runner **từ chối** chạy)
- Dataset thật: `data/evaluation/golden_retrieval.json` — **nằm ngoài git** (`.gitignore:33`), vì chứa
  UUID và nội dung nội bộ. Chỉ schema + ví dụ tổng hợp được commit.

## ID phải dùng: `facts.id` (UUID)

`retrieve_facts()` trả `RetrievedFact.id`, chính là `facts.id`.

**Không dùng `[F1]`, `[F2]`.** Đó là số thứ tự hiển thị, gán lại theo từng request ở
`chat_service.py:157` — đổi mỗi lần chạy, không phải ID.

Lấy ID bằng SQL, không đoán, không nhờ LLM sinh:

```sql
SELECT f.id, f.type, f.content
FROM facts f
WHERE f.conversation_id = '<conversation_id>'   -- hoặc: f.source_id = '<job_id>'
  AND NOT f.needs_review                        -- fact chờ duyệt không vào RAG
ORDER BY f.created_at DESC;
```

## Cột cần chuẩn bị

| Trường | Bắt buộc | Kiểu | Ý nghĩa |
|---|---|---|---|
| `case_id` | ✅ | string | Định danh case, duy nhất |
| `original_query` | ✅ | string | Câu người dùng gõ, **giữ nguyên** kể cả mơ hồ |
| `gold_relevant_ids` | ✅ | list[uuid] | `facts.id` thực sự trả lời được câu hỏi. Rỗng ⇒ case bị loại (`INVALID`), không tính vào trung bình |
| `scope.user_id` | ✅ | uuid | Bắt buộc — ACL nằm trong SQL, thiếu thì không truy hồi được |
| `scope.conversation_id` | ⬜ | uuid | Chat trong hội thoại |
| `scope.job_id` | ⬜ | uuid | Chat theo file. **Loại trừ** `conversation_id` (production bỏ qua `conversation_id` khi có `job_id`) |
| `conversation_history` | ⬜ | list[{role, content}] | `role` ∈ `user` \| `assistant`. Cũ trước, mới sau. Rỗng ⇒ câu đã độc lập |
| `note` | ⬜ | string | Vì sao case này khó — dùng khi phân tích lỗi |

`defaults` ở cấp file được trộn vào `scope` của từng case (đa số case chung một `user_id`).

`evidence_tier` phải là `"human_gold"`. Giá trị khác ⇒ runner trả `BLOCKED / NO_GOLD_DATASET`.

## Chọn case thế nào

Bộ dữ liệu chỉ hữu ích nếu nó **phân biệt được** hai nhánh. Cần cả hai loại:

1. **Câu follow-up mơ hồ** — `"thế chi phí của nó thì sao?"`. Đây là loại QueryRewriter sinh ra để xử lý.
2. **Câu đã độc lập** — `"ngân sách marketing quý này là bao nhiêu"`. Case đối chứng: QueryRewriter
   **không được làm tệ đi**. Nếu nó viết lại thành câu lệch nghĩa, Recall sẽ tụt và phải thấy được.

## Cảnh báo về `job_id`

Case dùng `job_id` đi vào `retrieval._facts_cua_job`: hàm này trả **toàn bộ** fact của file, xếp theo
`created_at` giảm dần, chỉ cộng điểm khi **nguyên câu hỏi** là substring của fact — câu hỏi tự nhiên
gần như không bao giờ thoả.

⇒ Thứ hạng **không phụ thuộc câu truy vấn**. Đã kiểm chứng: hai nhánh trả về đúng cùng một danh sách,
cùng thứ tự. Trong chế độ này QueryRewriter **về mặt cấu trúc** không thể tác động tới Retrieval, nên
delta luôn bằng 0 — và đó **không** phải bằng chứng QueryRewriter vô dụng.

Runner đếm riêng số case theo `scope_mode` và in cảnh báo. Muốn đo tác dụng thật của QueryRewriter thì
dùng case `conversation_id`.

## Chạy

```bash
python -m scripts.run_retrieval_eval --gold data/evaluation/golden_retrieval.json --output eval/results/retrieval_eval
```

Cần `DATABASE_URL` trỏ tới DB có dữ liệu thật. Runner chỉ `SELECT`, không ghi gì vào DB.

Kết quả: `metrics.json` (tổng hợp + delta), `cases.json` (từng case, để phân tích lỗi),
`BANG_RETRIEVAL.md` (bảng).
