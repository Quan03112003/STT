# 19a — Bước A: router episodic (chỉ thêm, chưa móc)

> Việc **đầu tiên** sau [19 — Bộ nhớ](19-bo-nho-ngan-dai-han.md).
> Tài liệu này là **bảng bước**. Chưa viết Python. Khi code: **chỉ thêm file / hàm mới**.
> Không sửa, không xoá, không rename bất kỳ file hay hàm đang chạy.

**Quyết định:** làm **A** trước. Không làm B–E trong lượt này.

---

## 1. Vì sao A trước, không phải B–E

| Bước | Làm ngay? | Lý do |
|---|---|---|
| **A — Router + lấy episodic bổ sung** | **Có — đây** | Không cần đổi schema. Không đụng ACL. Tái dùng `summary_items` + `transcript_segments` đã có. Vá đúng chỗ RAG yếu: câu *"hôm đó tranh luận thế nào?"* |
| B — `meeting_id` trên `/chat` | Sau | Phải thêm field request + ACL. Sửa `chat.py` / `dieu_kien_acl` — lệch ràng buộc "không sửa code cũ" |
| C — Trích fact từ tin nhắn | Sau | Worker + HITL. Phụ thuộc đường ghi mới, không phải đường đọc |
| D — `user_profiles` | Sau | Personalizer. Không liên quan câu episodic |
| E — `superseded_by` | Sau | Migration `facts`. Cấm xoá fact cũ — làm cuối |

Câu *"đã chốt gì?"* **không** cần A — `retrieve_facts` đã đủ. A chỉ cho tín hiệu
episodic thuần khi đã có `job_id` hoặc (sau này) `meeting_id`.

---

## 2. Ràng buộc khi tới lúc code

- **Thêm** file mới. **Thêm** hàm mới trong file mới.
- **Không** sửa / xoá / cắt dòng trong:
  `chat_service.py`, `retrieval.py`, `chat.py`, `routes.py`, `rag_answer.py`,
  `query_rewriter.py`, `ai_memory.py`, `meeting_graph.py`, `src/agents/nodes/*`.
- **Không** embed `transcript_segments`.
- **Không** tạo bảng `episodes` / `memories`.
- **Không** móc vào `POST /api/v1/chat` ở bước A — luồng cũ giữ nguyên.
- Móc vào chat = **bước A-móc**, chỉ khi bạn cho phép thêm 1–2 dòng hook hoặc
  endpoint mới. Không làm trong A.

Luồng hiện tại (`_handle_rag_chat` → rewrite → `retrieve_facts` →
`generate_rag_answer`) **không đổi**. A chạy song song, gọi khi sẵn sàng.

---

## 3. File sẽ thêm (khi code — chưa tạo)

| File mới | Việc |
|---|---|
| `src/services/memory_router.py` | Rule phân loại + lấy episodic bổ sung |
| `tests/test_memory_router.py` | Test rule + ACL giả (không gọi LLM) |

Không thêm endpoint. Không thêm migration. Không thêm model Pydantic vào
`src/models/chat.py` (sửa file cũ).

Nếu sau này cần DTO: `src/models/memory_route.py` (file mới).

---

## 4. Hàm sẽ sinh trong `memory_router.py`

Tên cố định — implement đúng chữ ký này, đừng nhét vào `chat_service`.

### 4.1 `phan_loai_ngu_canh`

```
phan_loai_ngu_canh(
    query: str,
    *,
    job_id: UUID | None,
    conversation_id: UUID | None,
    meeting_id: UUID | None = None,  # A chưa dùng; để sẵn, luôn None
) -> MemoryKind
```

`MemoryKind` = `"semantic"` | `"episodic"` | `"hybrid"` | `"short_term_only"`.

Rule (không gọi LLM):

| Điều kiện (theo thứ tự, dừng khi khớp) | Kết quả |
|---|---|
| `job_id` và `conversation_id` cùng có → coi như chỉ `job_id` (đúng UX hiện tại) | — |
| Không `job_id` và không `meeting_id` | `"semantic"` — A **không** lấy segment toàn tổ chức |
| Câu có tín hiệu episodic **và** có `job_id` hoặc `meeting_id` | `"episodic"` |
| Câu có tín hiệu semantic (chốt / nhận việc / deadline / rủi ro) dù có job | `"semantic"` — để `retrieve_facts` làm |
| Có `job_id`/`meeting_id` nhưng không rõ | `"hybrid"` — caller vẫn gọi `retrieve_facts`; A chỉ thêm khối episodic nếu caller muốn |
| Còn lại | `"semantic"` |

Tín hiệu episodic (chữ thường, không dấu cũng tính):  
`tranh luận`, `hôm đó`, `hôm nay họp`, `mọi người nói`, `đoạn phút`,
`lúc phút`, `nghe lại`, `transcript`, `biên bản lúc`.

Tín hiệu semantic:  
`đã chốt`, `chốt gì`, `ai nhận`, `deadline`, `hạn`, `rủi ro`, `cam kết`.

Semantic thắng khi **cả hai** có mặt — tránh lấy transcript khi user hỏi quyết định.

### 4.2 `lay_tom_tat_episodic`

```
lay_tom_tat_episodic(
    db, user_id, *, job_id=None, meeting_id=None, limit=8
) -> str
```

- Đúng một nguồn: `SummaryItem.job_id` **hoặc** `SummaryItem.meeting_id`.
- ACL: job phải `AudioJob.user_id == user_id`; meeting phải user là thành viên
  (đọc `MeetingMember` / tương đương — **query mới**, không sửa service họp).
- Sắp `order_index`. Ghép `topic` + `content`. Cắt ~4 000 ký tự.
- Rỗng nếu không có item hoặc không có quyền → `""`, không raise.

### 4.3 `lay_cua_so_segment`

```
lay_cua_so_segment(
    db, user_id, *, job_id=None, meeting_id=None,
    query: str, max_chars=1600
) -> str
```

- Chỉ khi đã qua ACL giống 4.2.
- Lấy `text_cleaned` (fallback `text_raw`), `start_ms`, `speaker_label`.
- **Không embed.** Chọn cửa sổ: segment nào chứa nhiều từ query nhất (đếm token
  đơn giản), rồi mở rộng sang segment liền kề tới ~200–400 từ / `max_chars`.
- Format: `[mm:ss] speaker: text`.
- Không khớp từ nào → trả **không** lấy hết file. Trả `""` hoặc 1 đoạn
  `summary_items` đã có ở 4.2 là đủ. Cấm dump full transcript.

### 4.4 `ghep_khoi_episodic`

```
ghep_khoi_episodic(tom_tat: str, cua_so: str) -> str
```

Ghép 2 khối có nhãn `TOM TAT CUOC HOP/FILE` và `DOAN GAN CAU HOI`.  
Rỗng cả hai → `""`.

### 4.5 `can_lay_episodic`

```
can_lay_episodic(kind: MemoryKind) -> bool
```

`True` khi `kind in {"episodic", "hybrid"}`.  
`hybrid` vẫn **không** thay `retrieve_facts` — chỉ báo "được phép thêm khối 5".

---

## 5. Các bước nhỏ (làm lần lượt khi bạn bảo code)

| # | Việc | Xong khi |
|---|---|---|
| **A0** | (đây) Chốt bước, file, chữ ký hàm | File 19a này được duyệt |
| **A1** | Tạo `src/services/memory_router.py` — enum/literal + `phan_loai_ngu_canh` | Unit test: 8–10 câu mẫu (xem §6) |
| **A2** | Thêm `lay_tom_tat_episodic` + ACL job/meeting | Test: user khác → `""`; đúng chủ → có text |
| **A3** | Thêm `lay_cua_so_segment` (không embed, có trần ký tự) | Test: không dump cả file; không lấy job người khác |
| **A4** | Thêm `ghep_khoi_episodic` + `can_lay_episodic` | Test thuần string |
| **A5** | `tests/test_memory_router.py` chạy độc lập | `pytest tests/test_memory_router.py` xanh |
| **A-móc** | *Sau, khi bạn cho phép* — file mới `memory_chat_service.py` gọi: rewrite / `retrieve_facts` / `generate_rag_answer` **đã có** + khối A. Endpoint mới hoặc 2 dòng hook. | Chat cũ vẫn y nguyên nếu không gọi hook |

A0 → A5 **không** đụng request `/chat`. FE không đổi.

---

## 6. Câu mẫu để test rule (A1)

| Câu | Có `job_id`? | Kỳ vọng |
|---|---|---|
| "dự án này đã chốt những gì?" | không | `semantic` |
| "đã chốt những gì?" | có | `semantic` (semantic thắng) |
| "hôm đó mọi người tranh luận thế nào về database?" | có | `episodic` |
| "nghe lại đoạn phút 3" | có | `episodic` |
| "hôm đó tranh luận thế nào?" | không | `semantic` — không mở segment toàn user |
| "vậy còn cái đó thì sao?" | hội thoại | `semantic` — short-term vẫn do `_lich_su_ngan` cũ |
| "tóm tắt file này" | có | **`hybrid` (đã chốt)** — vẫn `retrieve_facts`, **và** được lấy `summary_items` của đúng file; không dump transcript; không xếp `semantic` thuần |
| "ai nhận việc deadline tuần sau?" | có | `semantic` |

---

## 7. Việc cấm trong A

- Sửa `_handle_rag_chat` / `retrieve_facts` / `generate_rag_answer`.
- Gọi `embed_texts` trên segment.
- `SELECT` segment rồi lọc user ở Python sau khi đã lấy hết — ACL phải nằm trong
  query của hàm mới (cùng tinh thần `dieu_kien_acl`, **copy điều kiện**, không
  sửa hàm cũ).
- Lấy episodic khi chỉ có `conversation_id`.
- Cho fact `needs_review` vào khối A (A không đọc `facts`).
- Commit `.env` / in API key.

---

## 8. Xong bước A nghĩa là gì

- Có module mới, test xanh, **chat production không đổi hành vi**.
- Khi bạn bảo "móc", mới sang A-móc: caller tự quyết định nhét
  `ghep_khoi_episodic(...)` vào chỗ nào (khối 5 trong doc 19 §5) mà không
  xoá `[F1]…[F8]`.

---

## Đọc tiếp

- [19 — Bộ nhớ ngắn / dài hạn](19-bo-nho-ngan-dai-han.md) — bản đồ bốn lớp
- [05 — RAG](05-rag-va-truy-hoi.md) — cửa sổ 200–400 từ, cấm embed "hãy."
- Code sẽ gọi sau (chỉ đọc, không sửa): `chat_service._handle_rag_chat`,
  `retrieval.retrieve_facts`, `retrieval.dieu_kien_acl`,
  `SummaryItem`, `TranscriptSegment`
