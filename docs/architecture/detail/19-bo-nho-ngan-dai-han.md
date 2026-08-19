# 19 — Bộ nhớ ngắn hạn, dài hạn, episodic & semantic

> RAG trên `facts` **đã chạy**. Tài liệu này không đề xuất kho nhớ mới. Nó chỉ
> **đặt tên đúng** cho những gì code đang làm, rồi xếp bốn lớp nhớ vào đúng chỗ
> trong luồng P-034 — để lần sau đụng chat / họp / file không nhét nhầm ngữ cảnh.
>
> ⬅️ [05 — RAG & Truy hồi](05-rag-va-truy-hoi.md) · [06 — Lưu trữ](06-luu-tru-va-schema.md) · [Về mục lục](../ARCHITECTURE.md)

**Trạng thái:** thiết kế tối ưu trên kiến trúc as-built (2026-08-17). Chưa yêu cầu
đổi schema. Việc còn thiếu được ghi ở §7 — làm theo thứ tự đó, không làm song song.

---

## 1. Quy tắc một dòng

| Lớp | Câu hỏi nó trả lời | Trong P-034 **đã có** | Không được làm |
|---|---|---|---|
| **Short-term** | "Câu vừa rồi nói gì?" | Cửa sổ `messages` trong **một** hội thoại | Embed tin nhắn thô; nhớ giữa các lần chat-theo-file |
| **Long-term** | "Tổ chức này đã biết gì?" | `facts` + `user_profiles` + tóm tắt đã lưu | Một bảng `memories` mới chồng lên `facts` |
| **Episodic** | "Hôm đó, lúc phút mấy, ai nói gì?" | `transcript_segments` + `citations` + `summary_items` + `audio_jobs` / `meetings` | Embed từng câu VAD ("hãy.") |
| **Semantic** | "Dự án này đã chốt những gì?" | `facts` (`decision` / `commitment` / `open_question` / `risk` / `info`) + embedding 1024-d | Chunk transcript 500 từ rồi embed |

Cầu nối giữa episodic và semantic **đã có**: mỗi fact giữ `source_type` + `source_id`,
mỗi citation giữ `quote` + `start_ms`/`end_ms`. Semantic tự đứng được; episodic là
bằng chứng nghe lại được. Đừng gộp hai thứ vào một vector.

```mermaid
graph TB
    subgraph WRITE["Ghi — sau STT / meeting_graph"]
        TS["transcript_segments<br/>EPISODIC thô"] --> EX["Fact Extractor"]
        EX --> F["facts + embedding<br/>SEMANTIC"]
        EX --> CIT["citations<br/>cầu nối"]
        TS --> SI["summary_items<br/>EPISODIC đã nén"]
    end

    subgraph READ["Đọc — POST /api/v1/chat"]
        Q["Câu hỏi"] --> RW["_lich_su_ngan<br/>SHORT-TERM · 6 tin · rewrite"]
        RW --> RET["retrieve_facts<br/>SEMANTIC · hybrid + ACL"]
        Q --> CTX["_noi_dung_hoi_thoai<br/>SHORT-TERM · 40 tin / 20k"]
        RET --> ANS["generate_rag_answer"]
        CTX --> ANS
        CIT -.-> ANS
    end
```

---

## 2. Ánh xạ đúng code đang chạy

Không invent abstraction. Bốn lớp = bốn chỗ đọc/ghi đã có.

### 2.1 Short-term — cửa sổ hội thoại, không phải vector

Entry: `POST /api/v1/chat` → `src/api/endpoints/chat.py` →
`src/services/chat_service.py` `_handle_rag_chat`.

| Hàm | Bound | Việc | Phạm vi |
|---|---|---|---|
| `_lich_su_ngan` | 6 tin **text** mới nhất | Viết lại câu hỏi ("vậy còn cái đó?" → câu đủ nghĩa) | Một `conversation_id` |
| `_noi_dung_hoi_thoai` | 40 tin / 20 000 ký tự | Evidence cho câu trả lời (kể cả voice đã STT) | Một `conversation_id` |

Hai hàm này **là** short-term. Chúng sống trong Postgres (`messages`), biến mất
khỏi prompt khi ra ngoài cửa sổ — không cần TTL Redis, không cần LangGraph
checkpointer cho chat.

**Ngoại lệ đã chốt trong code:** `job_id` loại trừ `conversation_id`. Chat cạnh
một file MP3 **cố ý không nhớ** giữa các lần hỏi. Đừng "sửa" thành có lịch sử —
UX là "chỉ hỏi file này".

### 2.2 Semantic / long-term — bảng `facts`

Đây là bộ nhớ tổ chức. Mỗi dòng một ý tự đứng được. Embed **cái này**, không
embed transcript. Truy hồi: `src/services/retrieval.py` — vector + full-text +
RRF, ACL **trong SQL**, `AND NOT needs_review`, time decay `exp(-Δngày/30)`.

| `FactType` | Vai trò semantic |
|---|---|
| `decision` | Đã chốt — thắng khi họp cũ / họp mới mâu thuẫn (nhờ decay) |
| `commitment` | Ai nhận việc + `owner_user_id` / `due_date` |
| `open_question` | Còn bỏ ngỏ |
| `risk` | Rủi ro đã nêu |
| `info` | Thông tin nền, không phải quyết định |

Nguồn (`FactSourceType`): `audio_job` · `message` · `meeting`. Fact từ file upload
thường `conversation_id = NULL` — ACL vẫn cho chủ file xem qua `job_id`.

HITL: `needs_review=True` thì **cấm** vào RAG dù nhánh nào. Đây là ACL, không
phải ranking.

### 2.3 Episodic — sự kiện có thời gian, có chỗ nghe lại

Không có bảng `episodes`. Episode = một lần xảy ra:

| Nguồn | Bảng | Mốc thời gian |
|---|---|---|
| File MP3 | `audio_jobs` + `transcript_segments` | `start_ms` / `end_ms` trong file |
| Họp live | `meetings` + segments + `summary_items` | thời điểm họp + mốc trong mix |
| Tin nhắn / voice | `messages` (+ `audio_jobs` nếu voice) | `messages.created_at` |

`citations` là chỉ mục episodic: từ một fact/summary_item nhảy về đúng câu gốc
và đúng giây. Chat đã dùng `_moc_audio_theo_fact` + `_lay_citation_theo_fact`
để nút "Nghe lại" seek đúng đoạn.

`summary_items` là episodic **đã nén** (một cuộc họp / một file), không phải
semantic xuyên nhiều cuộc họp. Hỏi *"tuần trước chốt gì?"* → `facts`. Hỏi
*"hôm đó mọi người tranh luận thế nào?"* → segments / summary của **đúng**
job hoặc meeting đó — không phải top-8 fact.

### 2.4 Long-term cá nhân — `user_profiles` (chưa dùng)

Bảng đã có: `role_note`, `interests`, `tone`. Personalizer ghi "làm sau" trong
`src/db/models/ai_memory.py`. Đây là long-term **về người**, không về sự kiện.
Không trộn vào `facts`. Không embed. Chỉ nhét vào prompt khi sinh tóm tắt /
câu trả lời đã có evidence.

---

## 3. Ba chế độ đọc — đừng gộp một prompt

`_handle_rag_chat` đã tách hai nhánh. Giữ nguyên. Thêm **một** nhánh họp cho đủ.

| Chế độ | Tham số | Short-term | Semantic | Episodic |
|---|---|---|---|---|
| Chat hội thoại | `conversation_id` | Có — rewrite + 40 tin | `retrieve_facts(..., conversation_id=)` | Chỉ qua citation của fact trúng |
| Chat theo file | `job_id` | **Không** | Chỉ fact của đúng job | Cùng file — seek `start_ms` |
| Chat theo họp | `meeting_id` *(chưa có trên `/chat`)* | Không, hoặc chỉ tin trong họp | Fact `source_type=meeting` | `summary_items` + segments của họp đó |

Quyền luôn lọc trong SQL (`dieu_kien_acl`). Không lấy 30 fact rồi lọc Python.

### Router ngữ cảnh (rẻ, không thêm model)

Trước khi gọi retrieval, phân loại **câu đã rewrite** bằng rule, không cần LLM:

| Tín hiệu trong câu | Ưu tiên lấy | Không lấy |
|---|---|---|
| "file này", "đoạn phút 3", đang ở UI file (`job_id`) | Semantic hẹp + episodic cùng job | Hội thoại khác, họp khác |
| "hôm đó", "cuộc họp hôm 15/8", "tranh luận" | Episodic: `summary_items` rồi segments cửa sổ 200–400 từ | Top-8 fact toàn tổ chức |
| "đã chốt", "ai nhận", "deadline", "rủi ro" | Semantic: `retrieve_facts` như hiện tại | Transcript thô |
| Đại từ ("cái đó", "vậy thì") | Short-term rewrite **trước**, rồi mới retrieve | Embed câu gốc |

Hybrid là mặc định khi tín hiệu lẫn: short-term (rewrite) → semantic (facts) →
nếu fact có citation thì episodic đi kèm (nghe lại). Đây **đã là** luồng
`_handle_rag_chat`. Đừng thêm retriever thứ hai cho mọi câu.

---

## 4. Luồng ghi — episodic trước, semantic sau

Đúng thứ tự pipeline hiện có. Đảo thứ tự là mất trích dẫn.

```mermaid
sequenceDiagram
    participant SRC as Audio / họp / voice
    participant STT as STT + VAD
    participant SEG as transcript_segments
    participant G as meeting_graph / audio pipeline
    participant F as facts
    participant HITL as needs_review / host review

    SRC->>STT: file hoặc mix
    STT->>SEG: episodic thô + start_ms/end_ms
    Note over SEG: HITL transcript (meeting_transcript_reviews)<br/>chặn tóm tắt nếu chưa duyệt
    SEG->>G: Curator → FactExtractor ∥ Analyst
    G->>F: semantic + citations
    F->>HITL: fact suy diễn due_date bị cờ
    HITL-->>F: PATCH /facts/{id} mới được vào RAG
```

1. **Episodic thô** vào `transcript_segments` — chưa embed.
2. Host / user duyệt transcript khi đây là họp (HITL). Tóm tắt không chạy khi
   `waiting_review`.
3. Fact Extractor đọc transcript **đã sạch**, ghi `facts` + `citations`.
4. Analyst ghi `summary_items` (episodic nén) — không thay `facts`.
5. Embedding 1024-d trên **nội dung fact** (Modal). Lỗi embedding → vẫn còn
   full-text. Không chặn ghi fact.
6. Fact `needs_review` nằm trong DB nhưng **không** vào `retrieve_facts`.

Chat text **chưa** đi qua Fact Extractor. `FactSourceType.MESSAGE` đã có trong
enum — đường ghi còn thiếu. Khi làm: job nền sau N tin mới, không chặn
`POST /chat`. Cùng validator + `needs_review` như audio.

---

## 5. Cách ghép vào prompt — thứ tự và ngân sách

`generate_rag_answer` nhận tối đa ba khối. Giữ bound cứng — đây là short-term
của **model**, không phải của user.

| Thứ tự nhét | Khối | Bound đề xuất | Lý do |
|---|---|---|---|
| 1 | Câu đã rewrite | 1 câu | Query rewriter đã tốn short-term |
| 2 | Short-term hội thoại | 40 tin / 20k — **đã có** | Đại từ, giọng điệu, "bạn vừa nói" |
| 3 | Semantic facts `[F1]…[F8]` | `FINAL_K = 8` — **đã có** | Bộ nhớ tổ chức |
| 4 | Episodic kèm fact | citation + `mm:ss` — **đã có** | Nghe lại, không nhét full transcript |
| 5 | Episodic bổ sung *(chỉ khi router bảo "tranh luận / hôm đó")* | 1 `summary_item` topic + tối đa ~400 từ segment | Doc 05: cửa sổ 200–400 từ, không embed "hãy." |
| 6 | `user_profiles` *(khi Personalizer bật)* | 1–3 câu | Tone / vai trò — không phải evidence |

Nếu không có fact **và** không có short-term: trả `KHONG_CO_FACT` /
`KHONG_CO_FACT_FILE` như hiện tại. Đừng bịa từ parametric memory của LLM.

Job-chat: bỏ khối 2. Meeting-chat (khi thêm): khối 5 = `summary_items` của đúng
`meeting_id`, không lấy họp khác dù cùng user.

---

## 6. Xung đột nhớ — cái nào thắng

| Xung đột | Thắng | Cơ chế đã có / cần giữ |
|---|---|---|
| Họp tháng trước chốt A, họp hôm qua chốt B | B | Time decay 30 ngày trên score hybrid |
| Fact `needs_review` vs fact đã duyệt | Đã duyệt | `AND NOT needs_review` trong SQL |
| Short-term ("mình vừa bảo huỷ") vs fact cũ | Short-term cho **lượt này**; fact cũ vẫn trong DB | Rewrite + 40 tin đứng trước facts trong prompt |
| Chat-theo-file vs fact hội thoại khác | Chỉ file | `job_id` loại trừ `conversation_id` |
| Transcript chưa host-duyệt vs tóm tắt | Không tóm tắt | `waiting_review` trên meeting summary |
| Hai fact cùng ý, hai cuộc họp | Cả hai vào top-8 nếu score đủ; LLM ghi "có hai lần chốt" | Không gộp tự động — mất citation |

**Không** consolidation (gộp 8 fact thành 1 "sự thật"). Gộp là mất
`source_id` / `start_ms`. Nếu sau này cần "sự thật hiện hành", thêm cột
`superseded_by` trên `facts` — không xoá dòng cũ.

---

## 7. Việc còn thiếu — thứ tự làm

Làm lần lượt. Mỗi bước một PR. Không đụng `src/agents/nodes/*` /
`meeting_graph.py` trừ khi đổi phạm vi.

| # | Việc | Đụng file | Không làm kèm |
|---|---|---|---|
| **A** | Router rule trong `_handle_rag_chat`: nếu câu có tín hiệu episodic thuần ("tranh luận hôm đó") và đang có `job_id`/`meeting_id` thì lấy `summary_items` + cửa sổ segment, **không** thay `retrieve_facts` cho câu semantic | File **mới** cạnh `chat_service` (tránh conflict `main`) hoặc hàm mới trong `retrieval.py` | Embed segment; bảng `episodes` |
| **B** | Chat theo họp: `meeting_id` trên `/chat`, ACL fact `source_type=meeting` | endpoint chat + `dieu_kien_acl` | Trộn meeting vào `conversation_id` |
| **C** | Ghi semantic từ chat text: worker sau N tin, `source_type=message`, cùng HITL | pipeline mới, tái dùng FactValidator | Gọi extractor sync trong request chat |
| **D** | Personalizer đọc `user_profiles` khi sinh tóm tắt / câu trả lời đã có evidence | chỗ generate summary / rag_answer | Đưa profile vào retrieval score |
| **E** | `superseded_by` khi user xác nhận "cái này thay cái kia" | migration `facts` | Xoá fact cũ; gộp embedding |

Bước A chỉ cần khi UX thật sự hỏi kiểu "hôm đó tranh luận thế nào". Câu
"đã chốt gì?" **đã đủ** với `retrieve_facts`. Đừng làm A "cho có kiến trúc".

---

## 8. Việc cấm — lệch luồng dự án

- Embed `transcript_segments` từng câu VAD. Vector 1024-d cho "hãy." nhiễu mọi query.
- Bảng `short_term_memory` / Redis session chồng `messages`. Short-term đã là SQL bounded.
- Memory graph LangGraph cho chatbot. Graph chỉ cho pipeline họp (Curator → Extractor → Critic).
- Nhét full transcript vào `generate_rag_answer` "cho chắc". Map-reduce transcript chỉ khi
  **tóm tắt file vừa upload** — doc 05 cấm RAG ở bước đó.
- Lọc ACL sau `SELECT *`. Lỗ hổng bảo mật, không phải việc ranking.
- Cho fact `needs_review` vào chat vì "user hỏi đúng file đó". HITL thắng retrieval.
- Copy pattern `docs/guide/patterns/rag-pattern.md` (chunk generic + OpenAI embeddings).
  Pattern đó **không** phải P-034.

---

## 9. Kiểm tra nhanh khi implement

1. Chat hội thoại: câu "vậy còn cái đó?" phải qua `_lich_su_ngan` trước khi embed query.
2. Chat file: hai câu liên tiếp **không** thấy câu trước trong prompt.
3. User A không bao giờ nhận fact cuộc họp / file của user B — kiểm trong SQL, không trong test mock Python-only.
4. Fact `needs_review=True` không xuất hiện trong `[F1]…[F8]`.
5. Mỗi `[F]` có citation thì FE seek đúng `start_ms` — episodic không đứt khỏi semantic.
6. Tóm tắt họp không chạy khi transcript còn `waiting_review`.
7. Không file `.env`, không in API key, không commit secret.

---

## Đọc tiếp

- [05 — RAG & Truy hồi](05-rag-va-truy-hoi.md) — vì sao embed fact, hybrid, ba tầng chunk
- [06 — Lưu trữ & Schema](06-luu-tru-va-schema.md) — `facts` / `citations` / `summary_items`
- [03 — Trích dẫn nguồn](03-trich-dan-nguon.md) — episodic nghe lại được
- [04 — Multi-Agent](04-multi-agent.md) — Fact Extractor ghi semantic
- Code: `src/services/chat_service.py` · `src/services/retrieval.py` · `src/db/models/ai_memory.py`
