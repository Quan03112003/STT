# Case — BGE-Ranker sau `Vietnamese_Embedding`

Đối chiếu: retrieve hybrid (RRF) → **xếp lại** → top 8 vào LLM.

Code: `src/services/memory_rerank.py` · móc trong `memory_chat_service.py` (không sửa `retrieval.py`).

- Model production: `BAAI/bge-reranker-v2-m3` (CrossEncoder, cùng họ BGE-M3).
- Pytest / thiếu model: điểm từ vựng (bỏ dấu). Chat không chết.
- Tắt: `MEMORY_RERANK=0`.

`analysis` có `rerank=bge` | `rerank=lexical` | `rerank=skip`.

Chạy: `pytest tests/test_memory_rerank.py -v`

| ID | Dữ liệu | Kỳ vọng |
|---|---|---|
| RR1 | 0 hoặc 1 fact | giữ nguyên, `skip` |
| RR2 | MySQL (RRF cao) rồi Postgres | query “đã chốt Postgres” → Postgres lên trước |
| RR3 | 6 fact, `top_k=2` | còn 2; fact có “deadline” đứng đầu |
| RR4 | `cham_diem_cap` | điểm “Chốt Postgres” > “cafe” |
| RR5 | chat theo file, 2 fact | `[F1]` là Postgres, không phải cafe |

## Kiểm tra API / UI

Restart backend. Lần đầu production sẽ **tải** `bge-reranker-v2-m3` (chậm 1 lần).

1. File có nhiều fact. Hỏi đúng một quyết định (vd “Postgres”).
2. `POST /api/v1/chat` + `job_id` (hoặc không, nếu nhiều họp).
3. Pass: `analysis` chứa `rerank=bge` (hoặc `lexical` nếu chưa tải model); `[F1]` đúng ý hỏi.
4. Fail: `rerank` không có trong `analysis` (backend cũ); hoặc `[F1]` vẫn là fact RRF lệch chủ đề.
