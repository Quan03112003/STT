# Kiến trúc hệ thống — Meeting & Messaging AI Platform

> **Trang này là bản tổng quan.** Đọc hết trong ~5 phút là nắm được toàn bộ hệ thống.
> Chi tiết từng mảng nằm ở [`docs/architecture/`](docs/architecture/) — xem mục lục cuối trang.
>
> Phạm vi sản phẩm & quyết định hạ tầng: [.claude/claude.md](../../.claude/claude.md)

---

## 1. Hệ thống làm gì

Nền tảng họp & nhắn tin có AI hỗ trợ. Người dùng đưa vào **âm thanh** (file ghi âm, tin nhắn
thoại, cuộc họp trực tuyến), hệ thống trả lại **bản tóm tắt mà mọi ý đều chỉ được ra nguồn**,
đồng thời tích luỹ dần một **bộ nhớ tổ chức** để trả lời câu hỏi và lập kế hoạch về sau.

---

## 2. Bức tranh một hình

> **As-built** — kiểm chứng lại từ code ngày 2026-08-14, không phải bản kế hoạch. Nguồn mermaid
> gốc + 4 sơ đồ chi tiết hơn (luồng ghi, luồng đọc, voiceprint matching, node graph LangGraph
> thật) nằm ở [`docs/architecture/diagrams/`](diagrams/README.md).

```mermaid
graph TB
    subgraph FE["Frontend — Next.js"]
        UI["Dashboard tiếng Việt"]
    end

    subgraph API["FastAPI — web service (/api/v1)"]
        REST["REST: auth · voice · chat · facts ·<br/>persons · meeting · dashboard · storage"]
        WS["WebSocket — chat · meeting"]
    end

    subgraph REDIS["Redis"]
        Q["RQ queue"]
        PS["pub/sub"]
    end

    subgraph WORKER["RQ Worker — CPU, local"]
        DIAR["diarization + voiceprint<br/>(sherpa-onnx)"]
        GRAPH["meeting_graph (LangGraph)<br/>Curator → Analyst ∥ FactExtractor<br/>→ Critic → Highlighter"]
    end

    subgraph MODAL["Modal — serverless"]
        STT["PhoWhisper (GPU)"]
        EMB["Vietnamese_Embedding (CPU)"]
    end

    subgraph DATA["Dữ liệu"]
        PG[("PostgreSQL Neon<br/>pgvector (facts 1024-d, persons 512-d) + tsvector")]
        R2[("Cloudflare R2<br/>audio gốc · highlight")]
    end

    DS["DeepSeek API"]

    UI -->|HTTP| REST
    UI <-->|WS| WS
    REST --> PG
    REST --> R2
    REST --> Q
    Q --> WORKER
    WORKER --> STT
    WORKER --> DIAR --> PG
    WORKER --> GRAPH --> DS
    GRAPH -->|nội dung fact| EMB --> PG
    WORKER --> R2
    WORKER --> PS --> WS
```

**Nguyên tắc chi phối**: web service **không bao giờ** nạp model. Mọi thứ nặng (STT, embedding
tiếng Việt) chạy trên **Modal** (serverless, không cần tự quản GPU); phần nhẹ hơn (diarization,
trích voiceprint 512-d bằng sherpa-onnx) chạy ngay trong RQ worker CPU. Web service chỉ đọc/ghi
DB, đẩy job vào Redis, stream kết quả về qua WebSocket.

**Đã build thật** (không còn là kế hoạch): Fact Extractor đã nối vào `meeting_graph.py` chạy
song song với Analyst; mỗi fact có `citations` (quote + `start_ms`/`end_ms`) và embedding
1024-d (Modal, fallback full-text nếu embedding lỗi); nhận diện người nói xuyên file bằng vân
giọng 512-d (`Person.embedding`, ngưỡng tự gán 0.75, luôn kèm top-5 ứng viên cho người dùng
chọn lại) — xem [04-voiceprint-matching](diagrams/04-voiceprint-matching.mmd).

---

## 3. Bốn ý tưởng nền

Toàn bộ thiết kế xoay quanh bốn quyết định này. Hiểu bốn cái này là hiểu kiến trúc.

### 3.1 Timestamp là thứ không được đánh mất

Mỗi đoạn transcript giữ `start_ms`/`end_ms` xuyên suốt mọi bước xử lý. Nhờ vậy mỗi ý trong
bản tóm tắt chỉ được về đúng đoạn gốc — trước mắt hiện nguyên văn câu nói, sau này bấm nghe
lại đúng giây đó.

Hầu hết sản phẩm cùng đề tài nối transcript thành một khối text trước khi đưa cho LLM, và
mất timestamp ngay tại đó. → [Chi tiết: 03 — Trích dẫn nguồn](detail/03-trich-dan-nguon.md)

### 3.2 Bộ nhớ là **sự kiện**, không phải đoạn văn

Thay vì cắt transcript thành chunk rồi embed, hệ thống trích ra các **sự kiện có cấu trúc** —
quyết định, cam kết, câu hỏi mở, rủi ro — rồi mới embed từng cái. Mỗi bản ghi là một ý trọn
vẹn tự đứng được, nên truy hồi chính xác hơn hẳn.

Đây là thứ biến sản phẩm từ "công cụ tóm tắt" thành **bộ nhớ tổ chức**.
→ [Chi tiết: 05 — RAG](detail/05-rag-va-truy-hoi.md)

### 3.3 Không có bằng chứng thì không được nói

Một agent **Critic** chạy sau mọi bước sinh nội dung, kiểm tra từng câu có tựa được vào đoạn
transcript nào không. Không có thì loại, hoặc hạ độ tin cậy và gắn nhãn *"AI suy luận"*.

Bịa ra việc chưa ai nói là điểm chết của mọi sản phẩm cùng đề tài.
→ [Chi tiết: 04 — Multi-Agent](detail/04-multi-agent.md)

### 3.4 Luồng GHI và luồng ĐỌC tách bạch

| | Luồng GHI | Luồng ĐỌC |
|---|---|---|
| Chạy ở | Worker AI (job nền) | Web service (trong request) |
| Ngân sách | Vài phút cũng được | **< 3 giây** |
| Được phép | Chậm, đắt, gọi LLM nhiều lần | Chỉ truy hồi + diễn đạt lại |

Mọi thứ tốn kém phải làm xong ở luồng ghi. Trộn lẫn hai luồng là cách chắc chắn nhất để có
một chatbot chậm không dùng được.
→ [Chi tiết: 01 — Tổng quan hệ thống](detail/01-tong-quan-he-thong.md)

---

## 4. Ai làm gì

| | **Tiến** — tầng tiếng nói | **Hùng** — tầng hiểu |
|---|---|---|
| Đầu vào | File audio | `transcript_segments` |
| Đầu ra | `text_raw` + **timestamp** | `summary`, `facts`, `citations`, `plans` |
| Đo bằng | WER trên ViMD | % claim có trích dẫn, recall truy hồi |
| Phụ thuộc nhau | **Không** — hai bên làm song song được |

Ranh giới là bảng `transcript_segments`: Tiến ghi `text_raw`, Hùng ghi `text_cleaned`.
→ [Chi tiết: 01 — Tổng quan hệ thống](detail/01-tong-quan-he-thong.md)

---

## 5. Trạng thái hiện tại

`docs/architecture/01-12,18` là tài liệu **lập kế hoạch trước khi build** (roadmap 10 bước) —
hữu ích để hiểu *lý do* thiết kế, nhưng đọc như "sắp làm" trong khi phần lớn **đã làm xong**.
Đối chiếu nhanh với code hiện tại:

| Mốc kế hoạch | Trạng thái thật |
|---|---|
| Bước 6 — Tóm tắt có trích dẫn hiện lên UI | ✅ Xong — `citations` + `text_raw` cho cả summary lẫn fact |
| Bước 7 — Fact Extractor + bảng `facts` | ✅ Xong — nối vào `meeting_graph.py`, chạy song song Analyst |
| Bước 8 — Chatbot trả lời từ bộ nhớ tổ chức | ✅ Xong — `/api/v1/chat`, full-text hybrid, ACL theo user/job |
| Bật embedding (RAG vector) | ✅ Xong — Modal (`AITeamVN/Vietnamese_Embedding`, 1024-d) |
| Bước 10 — Bấm 🔊 nghe lại đúng đoạn | ✅ Xong — mỗi `[F]` trong chat có nút "Nghe lại" seek đúng `start_ms`/`end_ms` |
| Nhận diện người nói xuyên file (ngoài roadmap gốc) | ✅ Xong — voiceprint 512-d, xem sơ đồ 04 |

Việc còn mở — xem [11 — Hạn chế & hướng mở rộng](detail/11-han-che-va-huong-mo-rong.md)
và [12 — Tiến độ dự án](detail/12-tien-do-du-an.md) (cập nhật thường xuyên hơn).

---

## 6. Mục lục tài liệu

> Các tài liệu 01–12, 18 dưới đây là **roadmap viết trước khi build** (giữ lại vì giải thích
> *lý do* thiết kế, xem mục 5 để biết mốc nào đã xong thật). Muốn xem kiến trúc **đang chạy**,
> đọc mục 2 ở trên hoặc [`docs/architecture/diagrams/`](diagrams/README.md).

Sắp theo thứ tự nên đọc — tổng quan trước, chi tiết sau.

| # | Tài liệu | Nội dung | Đọc khi nào |
|---|---|---|---|
| **01** | [Tổng quan hệ thống](detail/01-tong-quan-he-thong.md) | Ranh giới Tiến↔Hùng · ba nguồn âm thanh · luồng ghi/đọc · vị trí của Retriever | Đọc đầu tiên |
| **02** | [LLM & Provider](detail/02-llm-provider.md) | DeepSeek · cấu hình · định tuyến theo tác vụ | Trước khi gọi LLM lần đầu |
| **03** | [Trích dẫn nguồn](detail/03-trich-dan-nguon.md) | Trích dẫn text → trích dẫn nghe được · nhãn người nói | Trước Bước 1 |
| **04** | [Multi-Agent](detail/04-multi-agent.md) | 7 agent · hợp đồng dữ liệu · Critic · ánh xạ vào code hiện có | Trước Bước 3 |
| **05** | [RAG & Truy hồi](detail/05-rag-va-truy-hoi.md) | Embed cái gì · truy hồi lai · SQL · ba tầng chunk | Trước Bước 7 |
| **06** | [Lưu trữ & Schema](detail/06-luu-tru-va-schema.md) | Postgres vs R2 · dữ liệu nằm đâu · vòng đời · schema bổ sung | Khi cần biết lưu ở đâu |
| **07** | [Lộ trình triển khai](detail/07-lo-trinh-trien-khai.md) | 10 bước, mỗi bước có "xong khi nào" | **Đọc kỹ nhất** |
| **08** | [Chất lượng & Rủi ro](detail/08-chat-luong-va-rui-ro.md) | Bộ đánh giá cố định · bảng rủi ro | Song song Bước 4–5 |
| **09** | [Sơ đồ Database](detail/09-so-do-database.md) | ERD 21 bảng theo từng module · bảng nào có sẵn, bảng nào cần tạo | Khi động vào DB |
| **10** | [Phân tích Database](detail/10-phan-tich-database.md) | Mỗi bảng để làm gì · cột nào đáng chú ý · 4 kiểu quan hệ | Khi cần *hiểu* DB chứ không chỉ tra |
| **19** | [Bộ nhớ ngắn / dài hạn](detail/19-bo-nho-ngan-dai-han.md) | Short-term · long-term · episodic · semantic trên luồng RAG hiện có | Khi đụng chat / họp / file và sợ nhét nhầm ngữ cảnh |

**Tài liệu liên quan trong repo:**

| Tài liệu | Nội dung |
|---|---|
| [.claude/claude.md](../../.claude/claude.md) | Phạm vi Phase 1, quyết định hạ tầng đã chốt |
| [database.md](../database/database.md) | Định nghĩa cột đầy đủ của cả 21 bảng |
| [README.md](../../README.md) | Cài đặt, chạy dự án |

---

## 7. Tóm lại trong một đoạn

Audio qua **tầng tiếng nói của Tiến** → transcript **có timestamp**. Transcript qua **tầng
hiểu của Hùng** — Curator → (Fact Extractor ∥ Analyst ∥ Highlighter) → **Critic** — thành
tóm tắt **mọi ý đều chỉ được ra nguồn**, cộng một **bộ nhớ tổ chức** dạng sự kiện. RAG lai
truy hồi trên bộ nhớ đó để phục vụ chatbot, lập kế hoạch, tóm tắt cá nhân hoá.

Khác biệt không nằm ở dùng model nào, mà ở chỗ **mọi câu AI nói ra đều chỉ được nguồn**.
