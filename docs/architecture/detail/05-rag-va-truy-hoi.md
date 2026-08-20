# 05 — RAG & Truy hồi

> Embed cái gì (và vì sao không embed transcript), truy hồi lai vector + full-text,
> và ba tầng chunk đừng lẫn lộn.
>
> ⬅️ [04 — Multi-Agent](04-multi-agent.md) · [Về mục lục](../ARCHITECTURE.md) · ➡️ [06 — Lưu trữ & Schema](06-luu-tru-va-schema.md)

---

## 1. Khi nào dùng RAG, khi nào không

| Tình huống | RAG? | Vì sao |
|---|---|---|
| Tóm tắt file MP3 vừa upload | **Không** | Transcript đã có trong tay, đưa hết vào (map-reduce nếu dài) |
| Chatbot hỏi "tuần trước chốt gì?" | **Có** | Phải tìm trong toàn bộ lịch sử |
| AI của nhóm trả lời trong nhóm | **Có**, lọc `conversation_id` | Ngữ cảnh chỉ trong nhóm đó |
| Lập kế hoạch | **Có** | Gom bằng chứng nhiều nguồn |
| Take note realtime | **Có**, nhẹ | Nối điều đang nói với quyết định cũ |

> ⚠️ Sai lầm phổ biến: nhét RAG vào bước tóm tắt file vừa upload. Không cần, mà còn làm tóm
> tắt **tệ đi** vì lẫn nội dung cuộc họp khác.

---

## 2. Embed cái gì — điểm mấu chốt

RAG thông thường cắt transcript thành chunk 500 từ rồi embed. Với hội thoại nhiều người, cách
này rất nhiễu: mỗi chunk lẫn 4 người, 3 chủ đề, nửa câu đầu nửa câu cuối.

**Ở đây embed `facts`, không embed text thô.**

```mermaid
graph LR
    TS["transcript_segments<br/>văn bản thô, nhiễu"] --> EX["Fact Extractor"]
    EX --> F["facts<br/>mỗi bản ghi = 1 ý trọn vẹn<br/>tự đứng được"]
    F --> E["embed từng fact"]
    E --> PG[("pgvector")]
    F -.giữ segment_id + start_ms.-> CIT["→ trích dẫn"]
```

Truy hồi trên fact chính xác hơn hẳn vì mỗi bản ghi tự đứng được khi tách khỏi ngữ cảnh. Và
vì fact vẫn trỏ về `segment_id`, trích dẫn không mất.

Đây là thứ biến sản phẩm từ "công cụ tóm tắt" thành **bộ nhớ tổ chức**: hỏi *"dự án này đã
chốt những gì?"* trả lời được, dù thông tin nằm rải rác ở 8 cuộc họp và 200 tin nhắn.

### Tham số embedding

| | Chọn |
|---|---|
| Model | `AITeamVN/Vietnamese_Embedding` (nền BGE-M3) — **benchmark trên dữ liệu nhóm trước khi chốt** |
| Chiều | 1024 |
| Chạy ở đâu | Worker AI, CPU đủ (embedding nhẹ hơn STT rất nhiều) |
| Index | HNSW `vector_cosine_ops` |
| Vì sao self-host | DeepSeek không có API embedding; và dữ liệu họp nội bộ không nên rời hệ thống |

---

## 3. Truy hồi lai

Vector search một mình hay trượt đúng thứ quan trọng nhất trong họp hành: **tên người, tên dự
án, mã số, ngày tháng** ("P-034", "anh Tiến", "15/9"). Ghép full-text của Postgres vào:

```mermaid
graph TB
    Q["Câu hỏi"] --> RW["<b>Query Rewriter</b><br/>'vậy còn cái đó?'<br/>→ 'tiến độ fine-tune PhoWhisper?'"]
    RW --> SP{"2 nhánh song song"}
    SP --> V["Vector search<br/>cosine, top 30"]
    SP --> K["Full-text search<br/>tsvector + unaccent, top 30"]
    V --> RRF["<b>RRF</b><br/>score = Σ 1/(60+rank)"]
    K --> RRF
    RRF --> FIL["<b>Lọc trong SQL</b><br/>· quyền truy cập<br/>· phạm vi hội thoại<br/>· time decay exp(-Δngày/30)"]
    FIL --> RR["Rerank<br/>giữ top 8"]
    RR --> GEN["Agent sinh câu trả lời<br/>kèm evidence"]
    GEN --> CIT["Đính trích dẫn"]
```

### Truy vấn hybrid (rút gọn)

```sql
WITH vec AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> :qvec) AS rank
  FROM facts
  WHERE conversation_id = ANY(:allowed_conv_ids)     -- lọc quyền NGAY TRONG SQL
  ORDER BY embedding <=> :qvec LIMIT 30
),
kw AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank(tsv, query) DESC) AS rank
  FROM facts, plainto_tsquery('simple', unaccent(:q)) query
  WHERE tsv @@ query AND conversation_id = ANY(:allowed_conv_ids)
  LIMIT 30
)
SELECT f.*,
       COALESCE(1.0/(60+vec.rank), 0) + COALESCE(1.0/(60+kw.rank), 0)
       * exp(-EXTRACT(days FROM now()-f.created_at)/30.0) AS score
FROM facts f
LEFT JOIN vec ON vec.id = f.id
LEFT JOIN kw  ON kw.id  = f.id
WHERE vec.id IS NOT NULL OR kw.id IS NOT NULL
ORDER BY score DESC LIMIT 8;
```

### Ba chi tiết quyết định chất lượng, thường bị bỏ qua

1. **Query Rewriter là bắt buộc.** Trong chat, câu hỏi thật gần như luôn là *"vậy còn cái đó
   thì sao?"*. Không viết lại thì retrieval vô dụng — đây là nguyên nhân số 1 khiến RAG
   "chạy được mà trả lời ngu".
2. **Lọc quyền nằm trong SQL**, không lọc sau khi lấy kết quả. Người dùng không được thấy fact
   từ nhóm họ không tham gia. Đây là **lỗi bảo mật**, không phải lỗi chất lượng.
3. **Time decay.** Họp tháng trước và họp hôm qua nói ngược nhau thì cái mới thắng.

---

## 4. Ba tầng chunk — đừng lẫn lộn

Câu hỏi "chunk bao nhiêu là vừa cho RAG" hay bị hỏi sai chỗ. Có **ba tầng chunk khác nhau**,
phục vụ ba việc khác nhau:

| Tầng | Kích thước | Để làm gì | Ai làm |
|---|---|---|---|
| **1. Chunk cho STT** | 6–8 phút, cắt tại khoảng lặng | Giảm RAM, chạy song song | Tiến |
| **2. Segment theo VAD** | 5–25 giây | **Đơn vị trích dẫn** — `start_ms`/`end_ms` | Tiến |
| **3. Đơn vị cho RAG** | — | Truy hồi | **Không phải hai cái trên** |

Tầng 1 và 2 là **kỹ thuật xử lý âm thanh**, không liên quan gì tới RAG.

**Với thiết kế fact-based, câu hỏi "chunk bao nhiêu" không tồn tại**: LLM đọc toàn bộ
transcript rồi tự quyết định đâu là một ý — chia theo *ngữ nghĩa*, không theo số từ hay
khoảng lặng.

### Trường hợp duy nhất phải chunk lại

Fact-only có một điểm yếu thật: **mất chất liệu hội thoại**. Hỏi *"hôm đó mọi người tranh
luận thế nào về việc chọn database?"* thì không fact nào trả lời được — tranh luận không phải
một quyết định.

Nếu sau này thêm lớp truy hồi phụ trên text thô, **lúc đó mới gom** — và VAD segment quá nhỏ
để embed:

```json
{ "text": "hãy.", "start": 30.94, "duration": 10.02 }
```

Embed một vector 1024 chiều cho từ **"hãy."** thì vector đó vô nghĩa và sẽ nhiễu vào mọi truy
vấn. Cách làm khi tới lúc đó: gom các segment liền kề thành cửa sổ **~200–400 từ**, giữ
`start_ms` của segment đầu và `end_ms` của segment cuối — trích dẫn vẫn nguyên vẹn.

> Nhưng để **sau Bước 9**. Đừng làm bây giờ.

---

## Đọc tiếp

- [06 — Lưu trữ & Schema](06-luu-tru-va-schema.md) — bảng `facts`
- [07 — Lộ trình](07-lo-trinh-trien-khai.md) — Bước 8 (full-text) và Bước 9 (vector)
- [19 — Bộ nhớ ngắn / dài hạn](19-bo-nho-ngan-dai-han.md) — short-term · episodic · semantic trên đúng luồng chat/họp/file
