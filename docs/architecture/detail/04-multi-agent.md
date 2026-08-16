# 04 — Multi-Agent

> Bảy agent chia theo vai trò trong quy trình họp. Agent nào thuộc module nào, hợp đồng dữ
> liệu giữa chúng, và cách tiến hoá từ code hiện có.
>
> ⬅️ [03 — Trích dẫn nguồn](03-trich-dan-nguon.md) · [Về mục lục](../ARCHITECTURE.md) · ➡️ [05 — RAG & Truy hồi](05-rag-va-truy-hoi.md)

---

## 1. Vì sao chia agent

Không phải để nghe cho oai. Ba lý do kỹ thuật:

- Prompt mỗi agent ngắn → ép được đầu ra thành JSON → **test được từng cái một**
- Agent lỗi chỉ hỏng nhánh đó, retry riêng, không chạy lại từ đầu file 2 tiếng
- Muốn đổi model cho một khâu thì đổi một chỗ

> **"Agent" ở đây là node trong LangGraph, không phải service riêng.** Bảy agent = bảy hàm
> Python, mỗi hàm một prompt + một Pydantic schema, chạy chung một process worker. Không
> phải dựng bảy container.

---

## 2. Agent nào thuộc module nào

Cả bảy **không phải đều dùng cho việc tóm tắt**:

| Module | Agent cần | Số lượng |
|---|---|---|
| **Tóm tắt MP3 (5.1)** | Curator → (Analyst ∥ Highlighter) → Critic | **4** |
| Bộ nhớ / RAG | Fact Extractor *(luồng ghi)*, Retriever *(luồng đọc)* | 2 |
| Lập kế hoạch (5.3) | Planner | 1 |
| Cá nhân hoá | Personalizer | 1 |

Hai chỗ hay nhầm:

- **`Highlighter` dễ bị quên** vì trông không giống "tóm tắt". Nhưng `.claude/claude.md` §5.1
  chốt kết quả phải có **2 dạng** — text và audio highlight; Highlighter sinh ra dạng thứ hai.
- **`Fact Extractor` chạy chung pipeline** (tiện, vì lúc đó transcript đang trong tay) nhưng
  **đầu ra không hiện lên bản tóm tắt** — nó ghi vào `facts` để dùng về sau. Bỏ nó đi thì
  tính năng tóm tắt vẫn đủ.

> **Muốn ra demo nhanh nhất**: bỏ Highlighter ở vòng đầu, còn 3 agent
> (Curator → Analyst → Critic). Thêm Highlighter sau, nó không đụng gì tới ba cái kia.

---

## 3. Toàn cảnh

```mermaid
graph TB
    IN["transcript_segments<br/>có start_ms"] --> CUR

    CUR["🧹 <b>Curator</b><br/>sửa chính tả · chấm câu<br/>chuẩn hoá tên riêng, số, ngày<br/>→ text_cleaned"]

    CUR --> FAN{"chạy song song"}

    FAN --> FE["🔍 <b>Fact Extractor</b><br/>quyết định · cam kết<br/>câu hỏi mở · rủi ro<br/>mỗi fact kèm evidence"]
    FAN --> AN["📝 <b>Analyst</b><br/>tóm tắt theo chủ đề<br/>mỗi ý kèm evidence"]
    FAN --> HL["✂️ <b>Highlighter</b><br/>chọn mốc đắt giá nhất<br/>→ audio_highlights"]

    FE --> CRIT
    AN --> CRIT
    HL --> CRIT

    CRIT["⚖️ <b>Critic</b><br/>mỗi claim có evidence không?<br/>evidence có thật sự nói điều đó?<br/>→ pass · hạ confidence · loại"]

    CRIT --> W["Ghi DB:<br/>summary · facts · citations · highlights"]
    W --> MEM[("Bộ nhớ tổ chức")]

    MEM --> PL["📋 <b>Planner</b><br/>gom fact nhiều nguồn<br/>→ plans (status=draft)"]
    MEM --> PZ["👤 <b>Personalizer</b><br/>lọc theo owner_user_id<br/>→ bản tóm tắt riêng"]
    MEM --> RE["🔎 <b>Retriever</b><br/>phục vụ chatbot & AI nhóm"]
```

---

## 4. Đặc tả từng agent

| Agent | Đầu vào | Đầu ra (Pydantic) | Chạy khi nào |
|---|---|---|---|
| **Curator** | 1 segment `text_raw` | `str` | Mỗi segment, song song |
| **Fact Extractor** | N segment đã đánh số | `list[Fact]` | Sau Curator |
| **Analyst** | N segment đã đánh số | `Summary` | Song song với Extractor |
| **Highlighter** | facts + segments | `list[Highlight]` | Song song |
| **Critic** | output + segment gốc | `CritiqueResult` | Sau cả ba |
| **Planner** | facts truy hồi được | `Plan` | Người dùng bấm "lập kế hoạch" |
| **Personalizer** | facts + `user_profiles` | `str` | Người dùng mở tóm tắt |
| **Retriever** | câu hỏi | `list[RetrievedFact]` | Mỗi lượt chat |

### Chi phí thực tế không phải 7×

Curator chạy trên từng đoạn ngắn (rẻ). Critic có 3 tầng, hai tầng đầu là kiểm tra chuỗi bằng
Python thuần (miễn phí). Chỉ **Analyst** và **Highlighter** mới thật sự tốn token vì phải đọc
toàn bộ transcript.

> **Mẹo tiết kiệm**: gộp Analyst + Highlighter thành một lần gọi — cả hai đọc cùng một
> transcript đầy đủ, mà input token mới là phần đắt. Schema thành
> `{overview, items[], highlights[]}`, cắt gần một nửa chi phí của khâu đắt nhất.
> Đánh đổi: một trường lỗi thì phải chạy lại cả hai.
>
> Họp 1–2 tiếng → nên gộp. Trên 3 tiếng → tách để retry đỡ tốn.

---

## 5. Hợp đồng dữ liệu

Mọi agent trả Pydantic, **không trả văn bản tự do**:

```python
# src/agents/schemas.py
class Evidence(BaseModel):
    segment_id: str            # "S12"
    quote: str                 # nguyên văn câu gốc, để hiển thị ở trích dẫn cấp 1

class Fact(BaseModel):
    type: Literal["decision", "commitment", "open_question", "risk", "info"]
    content: str               # 1 ý trọn vẹn, tự đứng được khi tách khỏi ngữ cảnh
    owner_name: str = ""       # tên người trong transcript, chưa map sang user_id
    due_date: str = ""         # ISO hoặc rỗng
    evidence: list[Evidence]   # BẮT BUỘC ≥ 1

class SummaryItem(BaseModel):
    topic: str
    content: str
    evidence: list[Evidence]   # BẮT BUỘC ≥ 1

class Summary(BaseModel):
    overview: str              # 3-5 câu
    items: list[SummaryItem]

class CritiqueResult(BaseModel):
    verdict: Literal["pass", "revise", "drop"]
    reason: str = ""
    confidence: float          # 0.0 - 1.0
```

`evidence` là trường **bắt buộc** — LLM không thể trả về một ý mà không chỉ ra nó đến từ đâu.
Ép ở tầng schema mạnh hơn ép ở tầng prompt rất nhiều.

---

## 6. Critic làm gì cụ thể

Agent quan trọng nhất, và cũng dễ làm hời hợt nhất.

```mermaid
graph LR
    IN["1 claim + evidence"] --> C1{"segment_id<br/>có tồn tại?"}
    C1 -->|không| D1["❌ drop — LLM bịa mã đoạn"]
    C1 -->|có| C2{"quote có khớp<br/>text gốc?"}
    C2 -->|không| D2["❌ drop — bịa lời"]
    C2 -->|có| C3{"đoạn đó có thật sự<br/>nói điều này?"}
    C3 -->|không| D3["⚠️ confidence 0.3<br/>gắn nhãn 'AI suy luận'"]
    C3 -->|có| OK["✅ pass"]
```

**Hai tầng đầu không cần LLM** — chỉ là kiểm tra chuỗi, chạy trong Python: miễn phí, tuyệt
đối chính xác, bắt được phần lớn lỗi. Chỉ tầng 3 mới gọi LLM. Đây là lý do Critic rẻ hơn
nhiều so với tưởng tượng.

> Đừng xoá thẳng claim không đạt tầng 3 — hạ `confidence` và gắn nhãn *"AI suy luận, chưa có
> trong bản ghi"*. Xoá quá tay thì tóm tắt cụt lủn, người dùng kêu thiếu ý.

---

## 7. Luồng chạy một file MP3

```mermaid
sequenceDiagram
    participant U as Người dùng
    participant API as FastAPI
    participant R as Redis
    participant WS as Worker STT
    participant WA as Worker AI
    participant DS as DeepSeek
    participant DB as Postgres

    U->>API: POST /audio-jobs (mp3)
    API->>DB: audio_jobs status=pending
    API->>R: enqueue stt
    API-->>U: job_id (202)

    R->>WS: nhận job
    WS->>DB: segments (start_ms, end_ms, text_raw)
    Note over WS,DB: ⚠️ phải giữ timestamp
    WS->>API: WS progress "nhận dạng 5/8"
    WS->>R: enqueue ai

    R->>WA: nhận job
    WA->>DS: Curator × N (song song)
    WA->>DB: text_cleaned

    par Ba nhánh song song
        WA->>DS: Fact Extractor
    and
        WA->>DS: Analyst
    and
        WA->>DS: Highlighter
    end

    WA->>WA: Critic — check chuỗi (miễn phí)
    WA->>DS: Critic — check ngữ nghĩa
    alt có claim bị drop
        WA->>DS: retry tối đa 2 lần
    end

    WA->>DB: summary + facts + citations + highlights
    WA->>WA: embedding facts
    WA->>API: WS status=done
    API-->>U: hiện tóm tắt + trích dẫn
```

---

## 8. Ánh xạ vào code hiện có

Repo **đã có** [`voice_graph.py`](../../../src/agents/voice_graph.py) chạy
`transcribe → correct → analyze`. Đó là bộ khung đúng, chỉ cần tiến hoá:

| Hiện tại | Thành | Bước |
|---|---|---|
| `transcribe_node` | giữ, thêm timestamp | 1 |
| `AgentState.transcript: str` | `segments: list[Segment]` | 2 — **đổi state trước**, nếu không phải sửa lại hết |
| `correct_transcript_node` | → **Curator**, chạy theo segment | 3 |
| `analyze_transcript_node` | tách thành **Analyst** + **Fact Extractor** | 4, 7 |
| *(chưa có)* | thêm **Critic** | 5 |

`MeetingAnalysis` trong [`voice_nodes.py`](../../../src/agents/nodes/voice_nodes.py) đã dùng
structured output đúng hướng — **chỉ thiếu trường `evidence`**. Thêm vào là xong nửa chặng
đường của Bước 4.

---

## 9. Take note realtime khi họp *(module cuối)*

Cùng bộ agent, chỉ khác chỗ **cửa sổ trượt** thay vì toàn file:

```mermaid
graph LR
    LK["LiveKit audio track"] --> BUF["Buffer 20–30 giây<br/>cắt tại khoảng lặng"]
    BUF --> STT["PhoWhisper streaming"]
    STT --> WS1["WS: phụ đề chạy ngay"]
    STT --> ACC["Gom 3–5 phút"]
    ACC --> FE["Fact Extractor<br/>chỉ chạy trên cửa sổ mới"]
    FE --> WS2["WS: 'vừa chốt: ...'"]
    FE --> MEM[("facts — ghi dần")]
    MEM --> END["Kết thúc họp:<br/>Analyst + Critic chạy 1 lần trên toàn bộ"]
```

Điểm quan trọng: **không** gọi LLM mỗi 20 giây (đắt và nhiễu). Phụ đề cập nhật liên tục,
nhưng agent chỉ chạy mỗi 3–5 phút trên phần mới.

---

## Đọc tiếp

- [05 — RAG & Truy hồi](05-rag-va-truy-hoi.md) — Retriever hoạt động thế nào
- [07 — Lộ trình](07-lo-trinh-trien-khai.md) — thứ tự làm các agent
- [08 — Chất lượng & Rủi ro](08-chat-luong-va-rui-ro.md) — ép cấu trúc đầu ra
