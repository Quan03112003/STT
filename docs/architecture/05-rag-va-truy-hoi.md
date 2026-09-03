# 05 — RAG & truy hồi

> Embed cái gì, truy hồi thế nào, và bốn lớp bộ nhớ.
>
> ⬅️ [04](04-multi-agent.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [06](06-luu-tru-va-schema.md)

---

## 1. Luồng thật của một câu hỏi

```
câu hỏi
  ├─ QueryRewriter        "vậy còn cái đó?" → câu độc lập
  ├─ Context Router       phân loại episodic / semantic  (regex + từ khoá, KHÔNG dùng model)
  ├─ retrieve_facts       30 ứng viên
  │     ├─ vector    : embedding <=> qvec        (pgvector, 1024 chiều)
  │     └─ full-text : ts_rank trên tsv          (unaccent, to_tsquery)
  │          ↓ RRF   1/(60+rank_vec) + 1/(60+rank_kw)
  │          ↓ × exp(−Δngày / 30)
  │          ↓ ACL NGAY TRONG SQL + AND NOT needs_review
  ├─ rerank               bge-reranker-v2-m3, 30 → 8
  ├─ + khối episodic      tóm tắt / cửa sổ transcript của đúng job
  ├─ + khối hồ sơ         user_profiles
  └─ LLM trả lời + citations
```

⚠️ Luồng này nằm ở `memory_chat_service.handle_rag_chat_with_memory`, **thay thế**
`chat_service._handle_rag_chat` lúc chạy qua `install_memory_hooks()`. Đọc `chat_service.py`
mà không biết là lần theo nhầm nhánh: rerank và hồ sơ không xuất hiện ở đó.

## 2. Embed cái gì — điểm mấu chốt

RAG thông thường cắt transcript thành chunk 500 từ rồi embed. Với hội thoại nhiều người cách
đó rất nhiễu: mỗi chunk lẫn 4 người, 3 chủ đề, nửa câu đầu nửa câu cuối.

**Ở đây embed `facts`, không embed text thô.** Mỗi `fact` là một mệnh đề tự đứng được, đã
gắn nhãn loại. Hệ quả: **tham số "chunk size / overlap" không tồn tại** trong dự án này.

**Đánh đổi thật, phải nói ra:** fact-based mất chất liệu hội thoại. Hỏi *"hôm đó mọi người
tranh luận thế nào về việc chọn database?"* thì không fact nào trả lời được — tranh luận
không phải một quyết định. Đó chính là lý do có khối **episodic** ghép thêm (§4).

**Chưa có:** so sánh đối chứng fixed-size / semantic / hierarchical, và GraphRAG. Bộ Golden
Retrieval 61 ca đã có sẵn nên đo được, nhưng **chưa ai làm**. Đừng nói là đã so sánh.

## 3. Truy hồi — `src/services/retrieval.py`

Hằng số thật: `CANDIDATE_K=30` · `FINAL_K=8` · `RRF_K=60` · `DECAY_DAYS=30.0`

Ba điểm quan trọng:

**ACL nằm TRONG SQL**, ở CTE `allowed`, không lọc sau. Chặn ở nhánh embedding thôi thì
**full-text vẫn lọt** — đây là lỗ hổng thật đã gặp, không phải giả định.

**`needs_review=True` bị cấm tuyệt đối.** ACL, không phải ranking.

**Ba đường lùi**: Postgres hybrid → `_facts_cua_job` → `_fallback_like` (LIKE thuần, chạy
được cả trên SQLite lúc test, không cần pgvector).

**Time decay `exp(−Δngày/30)`** làm quyết định mới thắng quyết định cũ khi hai cuộc họp mâu
thuẫn — không cần luật riêng nào.

## 4. Bốn lớp bộ nhớ

| Lớp | Hiện thực | Giới hạn thật |
|---|---|---|
| **Ngắn hạn — viết lại câu hỏi** | `_lich_su_ngan` | **6** lượt text mới nhất |
| **Ngắn hạn — bằng chứng** | `_noi_dung_hoi_thoai` | **40** tin / **20 000** ký tự |
| **Dài hạn ngữ nghĩa** | `facts` + pgvector | toàn tổ chức, có decay |
| **Dài hạn episodic** | `transcript_segments` + `summary_items` + `citations` | theo từng job/meeting, nghe lại đúng giây |
| **Dài hạn cá nhân** | `user_profiles` (`role_note`, `interests`, `tone`) | ghép vào prompt |

Ngắn hạn **không dùng vector, không dùng Redis TTL** — chỉ là cửa sổ SQL trên `messages`. Ra
khỏi cửa sổ là biến mất khỏi prompt.

**Quy tắc dễ tưởng là bug:** chat cạnh một file MP3 **cố ý không nhớ** giữa các lần hỏi
(`job_id` loại trừ `conversation_id`). UX là "chỉ hỏi file này". Đừng "sửa".

## 5. Khi nào KHÔNG dùng RAG

| Tình huống | RAG? | Vì sao |
|---|---|---|
| Tóm tắt file vừa upload | **Không** | Transcript đã có trong tay |
| Chatbot hỏi "tuần trước chốt gì?" | Có | Phải tìm trong lịch sử |
| AI của nhóm | Có, lọc `conversation_id` | Ngữ cảnh giới hạn trong nhóm |

⚠️ Nhét RAG vào bước tóm tắt file vừa upload làm tóm tắt **tệ đi** vì lẫn nội dung cuộc họp khác.

## 6. Đo

Bộ Golden Retrieval 61 ca + runner: `docs/evaluation/rag-benchmark-v1.md`. Benchmark ghi rõ
*"There are no document/chunk IDs because production retrieves Facts."*
