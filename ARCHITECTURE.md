# Kiến trúc hệ thống — Meeting & Messaging AI Platform

> **Trang này là bản tổng quan.** Đọc hết trong ~5 phút là nắm được toàn bộ hệ thống.
> Chi tiết từng mảng nằm ở [`docs/architecture/`](docs/architecture/) — xem mục lục cuối trang.
>
> Phạm vi sản phẩm & quyết định hạ tầng: [.claude/claude.md](.claude/claude.md)

---

## 1. Hệ thống làm gì

Nền tảng họp & nhắn tin có AI hỗ trợ. Người dùng đưa vào **âm thanh** (file ghi âm, tin nhắn
thoại, cuộc họp trực tuyến), hệ thống trả lại **bản tóm tắt mà mọi ý đều chỉ được ra nguồn**,
đồng thời tích luỹ dần một **bộ nhớ tổ chức** để trả lời câu hỏi và lập kế hoạch về sau.

---

## 2. Bức tranh một hình

```mermaid
graph TB
    subgraph FE["Frontend — Next.js"]
        UI["Dashboard tiếng Việt"]
    end

    subgraph API["FastAPI — web service (Render, không GPU)"]
        REST["REST endpoints"]
        WS["WebSocket — chat · tiến trình · live note"]
    end

    subgraph Q["Redis"]
        QA["queue: stt"]
        QB["queue: ai"]
        PS["pub/sub"]
    end

    subgraph W1["Worker STT — Tiến"]
        PW["PhoWhisper fine-tune ViMD<br/>denoise · VAD · timestamp"]
    end

    subgraph W2["Worker AI — Hùng"]
        AG["LangGraph multi-agent"]
        EMB["Embedding tiếng Việt"]
    end

    subgraph DATA["Dữ liệu"]
        PG[("PostgreSQL Neon<br/>pgvector + tsvector")]
        R2[("Cloudflare R2<br/>audio gốc · highlight")]
    end

    DS["DeepSeek API"]

    UI -->|HTTP| REST
    UI <-->|WS| WS
    REST --> PG
    REST --> R2
    REST --> QA
    QA --> PW
    PW --> PG
    PW --> QB
    QB --> AG
    AG --> DS
    AG --> EMB
    AG --> PG
    AG --> R2
    AG --> PS
    PS --> WS
```

**Nguyên tắc chi phối**: web service trên Render **không bao giờ** nạp model. Mọi thứ nặng
(PhoWhisper, embedding) sống trong worker riêng. Web service chỉ đọc/ghi DB, đẩy job vào
Redis, stream kết quả về qua WebSocket.

---

## 3. Bốn ý tưởng nền

Toàn bộ thiết kế xoay quanh bốn quyết định này. Hiểu bốn cái này là hiểu kiến trúc.

### 3.1 Timestamp là thứ không được đánh mất

Mỗi đoạn transcript giữ `start_ms`/`end_ms` xuyên suốt mọi bước xử lý. Nhờ vậy mỗi ý trong
bản tóm tắt chỉ được về đúng đoạn gốc — trước mắt hiện nguyên văn câu nói, sau này bấm nghe
lại đúng giây đó.

Hầu hết sản phẩm cùng đề tài nối transcript thành một khối text trước khi đưa cho LLM, và
mất timestamp ngay tại đó. → [Chi tiết: 03 — Trích dẫn nguồn](docs/architecture/03-trich-dan-nguon.md)

### 3.2 Bộ nhớ là **sự kiện**, không phải đoạn văn

Thay vì cắt transcript thành chunk rồi embed, hệ thống trích ra các **sự kiện có cấu trúc** —
quyết định, cam kết, câu hỏi mở, rủi ro — rồi mới embed từng cái. Mỗi bản ghi là một ý trọn
vẹn tự đứng được, nên truy hồi chính xác hơn hẳn.

Đây là thứ biến sản phẩm từ "công cụ tóm tắt" thành **bộ nhớ tổ chức**.
→ [Chi tiết: 05 — RAG](docs/architecture/05-rag-va-truy-hoi.md)

### 3.3 Không có bằng chứng thì không được nói

Một agent **Critic** chạy sau mọi bước sinh nội dung, kiểm tra từng câu có tựa được vào đoạn
transcript nào không. Không có thì loại, hoặc hạ độ tin cậy và gắn nhãn *"AI suy luận"*.

Bịa ra việc chưa ai nói là điểm chết của mọi sản phẩm cùng đề tài.
→ [Chi tiết: 04 — Multi-Agent](docs/architecture/04-multi-agent.md)

### 3.4 Luồng GHI và luồng ĐỌC tách bạch

| | Luồng GHI | Luồng ĐỌC |
|---|---|---|
| Chạy ở | Worker AI (job nền) | Web service (trong request) |
| Ngân sách | Vài phút cũng được | **< 3 giây** |
| Được phép | Chậm, đắt, gọi LLM nhiều lần | Chỉ truy hồi + diễn đạt lại |

Mọi thứ tốn kém phải làm xong ở luồng ghi. Trộn lẫn hai luồng là cách chắc chắn nhất để có
một chatbot chậm không dùng được.
→ [Chi tiết: 01 — Tổng quan hệ thống](docs/architecture/01-tong-quan-he-thong.md)

---

## 4. Ai làm gì

| | **Tiến** — tầng tiếng nói | **Hùng** — tầng hiểu |
|---|---|---|
| Đầu vào | File audio | `transcript_segments` |
| Đầu ra | `text_raw` + **timestamp** | `summary`, `facts`, `citations`, `plans` |
| Đo bằng | WER trên ViMD | % claim có trích dẫn, recall truy hồi |
| Phụ thuộc nhau | **Không** — hai bên làm song song được |

Ranh giới là bảng `transcript_segments`: Tiến ghi `text_raw`, Hùng ghi `text_cleaned`.
→ [Chi tiết: 01 — Tổng quan hệ thống](docs/architecture/01-tong-quan-he-thong.md)

---

## 5. Bắt đầu từ đâu

Việc đầu tiên: sửa dòng 234 của [`transcription.py`](src/services/transcription.py) để không
vứt timestamp. Nửa ngày, và mọi thứ sau đều dựa vào nó.

Sau đó theo [lộ trình 10 bước](docs/architecture/07-lo-trinh-trien-khai.md). Ba mốc đáng nhớ:

| Mốc | Đạt được gì |
|---|---|
| **Bước 6** | Tóm tắt có trích dẫn hiện lên UI — điểm dừng an toàn đầu tiên, demo được |
| **Bước 8** | Chatbot trả lời từ bộ nhớ tổ chức, chưa cần embedding |
| **Bước 10** | Bấm 🔊 nghe lại đúng đoạn người ta nói câu đó |

---

## 6. Mục lục tài liệu

Sắp theo thứ tự nên đọc — tổng quan trước, chi tiết sau.

| # | Tài liệu | Nội dung | Đọc khi nào |
|---|---|---|---|
| **01** | [Tổng quan hệ thống](docs/architecture/01-tong-quan-he-thong.md) | Ranh giới Tiến↔Hùng · ba nguồn âm thanh · luồng ghi/đọc · vị trí của Retriever | Đọc đầu tiên |
| **02** | [LLM & Provider](docs/architecture/02-llm-provider.md) | DeepSeek · cấu hình · định tuyến theo tác vụ | Trước khi gọi LLM lần đầu |
| **03** | [Trích dẫn nguồn](docs/architecture/03-trich-dan-nguon.md) | Trích dẫn text → trích dẫn nghe được · nhãn người nói | Trước Bước 1 |
| **04** | [Multi-Agent](docs/architecture/04-multi-agent.md) | 7 agent · hợp đồng dữ liệu · Critic · ánh xạ vào code hiện có | Trước Bước 3 |
| **05** | [RAG & Truy hồi](docs/architecture/05-rag-va-truy-hoi.md) | Embed cái gì · truy hồi lai · SQL · ba tầng chunk | Trước Bước 7 |
| **06** | [Lưu trữ & Schema](docs/architecture/06-luu-tru-va-schema.md) | Postgres vs R2 · dữ liệu nằm đâu · vòng đời · schema bổ sung | Khi cần biết lưu ở đâu |
| **07** | [Lộ trình triển khai](docs/architecture/07-lo-trinh-trien-khai.md) | 10 bước, mỗi bước có "xong khi nào" | **Đọc kỹ nhất** |
| **08** | [Chất lượng & Rủi ro](docs/architecture/08-chat-luong-va-rui-ro.md) | Bộ đánh giá cố định · bảng rủi ro | Song song Bước 4–5 |
| **09** | [Sơ đồ Database](docs/architecture/09-so-do-database.md) | ERD 21 bảng theo từng module · bảng nào có sẵn, bảng nào cần tạo | Khi động vào DB |
| **10** | [Phân tích Database](docs/architecture/10-phan-tich-database.md) | Mỗi bảng để làm gì · cột nào đáng chú ý · 4 kiểu quan hệ | Khi cần *hiểu* DB chứ không chỉ tra |

**Tài liệu liên quan trong repo:**

| Tài liệu | Nội dung |
|---|---|
| [.claude/claude.md](.claude/claude.md) | Phạm vi Phase 1, quyết định hạ tầng đã chốt |
| [database.md](database.md) | Định nghĩa cột đầy đủ của cả 21 bảng |
| [README.md](README.md) | Cài đặt, chạy dự án |

---

## 7. Tóm lại trong một đoạn

Audio qua **tầng tiếng nói của Tiến** → transcript **có timestamp**. Transcript qua **tầng
hiểu của Hùng** — Curator → (Fact Extractor ∥ Analyst ∥ Highlighter) → **Critic** — thành
tóm tắt **mọi ý đều chỉ được ra nguồn**, cộng một **bộ nhớ tổ chức** dạng sự kiện. RAG lai
truy hồi trên bộ nhớ đó để phục vụ chatbot, lập kế hoạch, tóm tắt cá nhân hoá.

Khác biệt không nằm ở dùng model nào, mà ở chỗ **mọi câu AI nói ra đều chỉ được nguồn**.
