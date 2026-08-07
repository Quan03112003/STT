# 01 — Tổng quan hệ thống

> Ranh giới công việc giữa hai người, ba nguồn âm thanh, và hai luồng dữ liệu ngược chiều nhau.
> Đây là tài liệu nên đọc đầu tiên.
>
> ⬅️ [Về mục lục](../../ARCHITECTURE.md) · ➡️ [02 — LLM & Provider](02-llm-provider.md)

---

## 1. Ranh giới bàn giao Tiến ↔ Hùng

```mermaid
graph LR
    subgraph T["TIẾN — Speech Layer"]
        A1["MP3 / voice"] --> A2["Denoise"] --> A3["VAD + chunk"] --> A4["PhoWhisper<br/>fine-tune ViMD"]
    end
    subgraph C["HỢP ĐỒNG DỮ LIỆU"]
        CC["transcript_segments<br/><b>start_ms · end_ms</b> · text_raw · text_cleaned"]
    end
    subgraph H["HÙNG — Understanding Layer"]
        B1["Curator"] --> B2["Fact Extractor"] --> B3["Analyst + Critic"] --> B4["Planner · Personalizer"]
    end
    A4 --> CC --> B1
```

| | Tiến | Hùng |
|---|---|---|
| Đầu vào | file audio | `transcript_segments` |
| Đầu ra | `text_raw` + **timestamp** | `summary`, `facts`, `citations`, `plans` |
| Đo bằng | WER trên ViMD | % claim có trích dẫn, recall truy hồi |
| Phụ thuộc | không | **không** — xem dưới |

`text_raw` = Tiến ghi. `text_cleaned` = bạn ghi. **Đó là đường ranh.**

### Vì sao hai bên không phải chờ nhau

Seed 20–30 transcript thẳng vào `transcript_segments` — paste transcript họp thật, hoặc dùng
`edge-tts` (đã có trong repo) sinh audio rồi chạy PhoWhisper base chưa fine-tune. Toàn bộ
tầng hiểu làm được ngay hôm nay.

Khi Tiến bàn giao model tốt hơn, **chỉ chất lượng đầu vào tăng lên** — không phải sửa dòng
code nào ở tầng hiểu.

---

## 2. Ba nguồn, một tầng tiếng nói, một bộ nhớ

Điểm dễ bỏ sót: **tầng của Tiến phục vụ cả ba nguồn âm thanh**, không riêng module tóm tắt MP3.

```mermaid
graph TB
    S1["📁 Upload MP3<br/>(module 5.1)"] --> T
    S2["🎤 Voice message<br/>(module 5.2)"] --> T
    S3["📹 Họp realtime<br/>(module 5.4)"] --> T

    T["<b>TẦNG TIẾNG NÓI — Tiến</b><br/>denoise · VAD · PhoWhisper"]
    T --> CC["<b>transcript_segments</b><br/>start_ms · end_ms · text_raw"]

    CC --> H["<b>TẦNG HIỂU — Hùng</b>"]
```

Hai hệ quả:

1. **Tiến làm một pipeline, dùng cho ba module.** Không phải làm ba lần.
2. Mọi thứ người ta nói ra — trong file họp, trong tin nhắn thoại, trong cuộc họp trực tuyến
   — đều chảy vào **cùng một bộ nhớ tổ chức**. Đó là điều kiện để chatbot trả lời được câu
   hỏi vắt qua nhiều nguồn.

> Ba nguồn khác nhau ở chỗ **có biết ai đang nói hay không**.
> Xem [03 — Trích dẫn nguồn §5](03-trich-dan-nguon.md).

---

## 3. Luồng GHI và luồng ĐỌC

Đây là mô hình quan trọng nhất cần nắm. Phần việc của tầng hiểu có **hai chiều tách bạch**.

```mermaid
graph TB
    subgraph WRITE["⬇️ LUỒNG GHI — chạy nền, không ai đợi"]
        direction LR
        W0["transcript_segments"] --> W1["Curator"]
        W1 --> W2["Analyst + Highlighter"]
        W1 --> W3["Fact Extractor"]
        W2 --> W4["Critic"]
        W3 --> W4
        W4 --> W5["Embedding"]
    end

    W4 --> MEM
    W5 --> MEM

    MEM[("<b>BỘ NHỚ TỔ CHỨC</b><br/>facts + embedding + tsv<br/>summary_items · citations")]

    subgraph READ["⬆️ LUỒNG ĐỌC — realtime, người dùng đang chờ"]
        direction LR
        R1["Câu hỏi"] --> R2["Query Rewriter"]
        R2 --> R3["<b>Retriever</b><br/>vector ∥ full-text<br/>→ RRF → lọc quyền"]
        R3 --> R4["Rerank top 8"]
        R4 --> R5["Sinh câu trả lời<br/>kèm evidence"]
    end

    MEM --> R3
    R5 --> OUT1["💬 Chatbot bên phải"]
    R5 --> OUT2["👥 AI của nhóm"]
    R5 --> OUT3["📋 Planner"]
    R5 --> OUT4["👤 Personalizer"]
```

| | Luồng GHI | Luồng ĐỌC |
|---|---|---|
| Chạy ở đâu | Worker AI (RQ job) | Web service (trong request) |
| Ai đợi | Không ai — user xem tiến trình qua WS | Người dùng đang nhìn màn hình |
| Ngân sách thời gian | Vài phút cũng được | **< 3 giây** |
| Gọi LLM | Nhiều lần, model mạnh | 1–2 lần, phải nhanh |
| Chi phí | Tốn, nhưng mỗi file chỉ 1 lần | Rẻ, nhưng gọi rất nhiều lần |
| Hỏng thì sao | Retry job, user không thấy | User thấy ngay → phải có fallback |

> **Vì sao phải tách rõ**: hai luồng có ràng buộc ngược nhau. Luồng ghi được phép chậm và
> đắt để đổi lấy chất lượng. Luồng đọc phải nhanh. Nếu trộn lẫn — ví dụ để chatbot gọi
> Fact Extractor lúc người dùng hỏi — thì chatbot sẽ chậm không dùng được.
>
> **Quy tắc**: mọi thứ tốn kém phải làm xong ở luồng ghi. Luồng đọc chỉ được phép
> *truy hồi + diễn đạt lại*, tuyệt đối không phân tích lại từ đầu.

---

## 4. Retriever nằm ở đâu

`Retriever` không phải agent sinh nội dung — nó là **cổng vào bộ nhớ**, dùng chung cho mọi
thứ ở luồng đọc:

```mermaid
graph LR
    CB["💬 Chatbot bên phải<br/>phạm vi: mọi thứ user được xem"] --> RE
    GA["👥 AI của nhóm<br/>phạm vi: conversation_id đó thôi"] --> RE
    PL["📋 Planner<br/>phạm vi: facts type=commitment/decision"] --> RE
    PZ["👤 Personalizer<br/>phạm vi: owner_user_id = tôi"] --> RE

    RE["<b>Retriever</b><br/>một hàm duy nhất<br/>retrieve(query, scope, k)"]
    RE --> DB[("facts")]
```

Bốn nơi tiêu thụ, **một hàm duy nhất** — khác nhau chỉ ở tham số `scope`. Viết một lần, test
một lần, sửa lỗi quyền truy cập một lần.

> ⚠️ Đừng để mỗi module tự viết truy vấn riêng. Đó là cách chắc chắn nhất để rò rỉ dữ liệu
> giữa các nhóm chat.

Cách Retriever hoạt động: [05 — RAG & Truy hồi §3](05-rag-va-truy-hoi.md).

---

## Đọc tiếp

- [02 — LLM & Provider](02-llm-provider.md) — cấu hình DeepSeek
- [04 — Multi-Agent](04-multi-agent.md) — chi tiết các agent trong luồng ghi
- [05 — RAG & Truy hồi](05-rag-va-truy-hoi.md) — chi tiết luồng đọc
