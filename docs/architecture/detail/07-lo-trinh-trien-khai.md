# 07 — Lộ trình triển khai

> 10 bước, mỗi bước có **mục tiêu**, **file đụng tới**, và **xong khi nào**.
> Làm tuần tự — mỗi bước đều cho ra thứ chạy được, không bước nào phải chờ bước sau mới thấy
> kết quả.
>
> ⬅️ [06 — Lưu trữ & Schema](06-luu-tru-va-schema.md) · [Về mục lục](../ARCHITECTURE.md) · ➡️ [08 — Chất lượng & Rủi ro](08-chat-luong-va-rui-ro.md)

---

```mermaid
graph LR
    S1["1️⃣ Giữ<br/>timestamp"] --> S2["2️⃣ Đổi<br/>state"] --> S3["3️⃣ Curator<br/>theo segment"]
    S3 --> S4["4️⃣ Analyst<br/>có evidence"] --> S5["5️⃣ <b>Critic</b>"] --> S6["6️⃣ Trích dẫn<br/>text — UI"]
    S6 --> S7["7️⃣ Fact<br/>Extractor"] --> S8["8️⃣ Full-text<br/>RAG"] --> S9["9️⃣ Vector<br/>+ hybrid"]
    S9 --> S10["🔟 Trích dẫn<br/>nghe được"]

    style S5 fill:#ffe0e0,stroke:#c00
    style S6 fill:#e0ffe0,stroke:#0a0
    style S8 fill:#e0e8ff,stroke:#04c
```

| Bước | Việc | Thời gian | Ghi chú |
|---|---|---|---|
| 1 | Giữ lại timestamp | nửa ngày | Nền móng của mọi thứ |
| 2 | Đổi `AgentState` sang segment | nửa ngày | Làm sớm, nếu không phải sửa lại hết |
| 3 | Curator theo segment | 1 ngày | |
| 4 | Analyst trả về evidence | 1–2 ngày | |
| 5 | **Critic** | 1–2 ngày | 🔴 Không được bỏ |
| 6 | Trích dẫn text lên UI | 2 ngày | 🟢 **Điểm dừng an toàn đầu tiên** |
| 7 | Fact Extractor + bảng `facts` | 2 ngày | |
| 8 | RAG bằng full-text | 1–2 ngày | 🔵 Chưa cần embedding |
| 9 | Thêm vector + hybrid | 2–3 ngày | |
| 10 | Trích dẫn nghe được | 1 ngày | |

---

## Bước 1 — Giữ lại timestamp *(nửa ngày)*

**Mục tiêu**: không mất `start`/`end` từ faster-whisper.

**Sửa** [`src/services/transcription.py:234`](../../../src/services/transcription.py):

```python
@dataclass
class Segment:
    start_ms: int
    end_ms: int
    text: str

@dataclass
class TranscriptionResult:
    text: str
    segments: list[Segment]      # ← thêm
    language: str
    duration: float
    denoised: bool

# trong transcribe_audio():
seg_list = [
    Segment(int(s.start * 1000), int(s.end * 1000), s.text.strip())
    for s in segments
]
text = " ".join(s.text for s in seg_list).strip()
return TranscriptionResult(text=text, segments=seg_list, ...)
```

**Xong khi**: `python -m src.cli <file.mp3>` in ra được `[00:04:31] ...` cho từng đoạn.

> Đây là bước **rẻ nhất và quan trọng nhất**. Mọi thứ sau đều dựa vào nó.

---

## Bước 2 — Đổi `AgentState` sang dạng segment *(nửa ngày)*

**Mục tiêu**: state mang segment có mã số, không mang chuỗi text trần.

**Sửa** [`src/agents/state.py`](../../../src/agents/state.py):

```python
class SegmentDict(TypedDict):
    id: str          # "S12" — mã ngắn cho LLM tham chiếu
    start_ms: int
    end_ms: int
    text_raw: str
    text_cleaned: str
    speaker_label: str | None    # NULL với file MP3, có giá trị với họp hệ thống

class AgentState(TypedDict, total=False):
    segments: list[SegmentDict]      # ← thay cho transcript: str
    ...
```

**Tạo** hàm dựng prompt dùng chung — định dạng **duy nhất** được đưa vào LLM:

```python
# src/agents/formatting.py
def as_numbered_transcript(segments) -> str:
    """[S12 | 04:31] nội dung   — thêm "Tên:" chỉ khi biết ai nói."""
    lines = []
    for s in segments:
        head = f"[{s['id']} | {ms_to_mmss(s['start_ms'])}]"
        who = f" {s['speaker_label']}:" if s.get("speaker_label") else ""
        lines.append(f"{head}{who} {s['text_cleaned'] or s['text_raw']}")
    return "\n".join(lines)
```

**Xong khi**: pipeline cũ vẫn chạy, nhưng nội bộ đã dùng segment.

> ⚠️ Làm bước này **trước** các bước sau. Đổi state muộn thì phải sửa lại toàn bộ node đã viết.

---

## Bước 3 — Curator chạy theo segment *(1 ngày)*

**Mục tiêu**: `correct_transcript_node` hiện đang cắt theo ký tự (`split_transcript`) — đổi
sang chạy theo segment để `text_cleaned` map 1-1 với `text_raw`.

**Sửa** [`voice_nodes.py`](../../../src/agents/nodes/voice_nodes.py): gom 5–10 segment mỗi lần
gọi (giữ ngữ cảnh), yêu cầu LLM trả về đúng số dòng, ghi vào `text_cleaned`.

**Xong khi**: `len(cleaned) == len(raw)` và timestamp không xê dịch.

---

## Bước 4 — Analyst trả về evidence *(1–2 ngày)*

**Mục tiêu**: mỗi ý tóm tắt biết mình đến từ đoạn nào.

**Sửa** `MeetingAnalysis` → thêm `evidence: list[Evidence]` cho mỗi item
([hợp đồng dữ liệu](04-multi-agent.md)). Prompt nhận `as_numbered_transcript()`, yêu cầu trả
`segment_id` + `quote` nguyên văn.

**Xong khi**: chạy trên 1 transcript thật, mọi item đều có ≥ 1 evidence.

---

## Bước 5 — Critic *(1–2 ngày)* 🔴 **không được bỏ**

**Mục tiêu**: chặn bịa đặt.

**Tạo** `src/agents/nodes/critic_node.py` với 3 tầng
([chi tiết](04-multi-agent.md)). **Hai tầng đầu viết bằng Python thuần** — kiểm tra
`segment_id` tồn tại, `quote` có nằm trong `text_raw` không. Miễn phí, tuyệt đối chính xác,
bắt được phần lớn lỗi. Chỉ tầng 3 gọi LLM.

**Xong khi**: cố tình sửa prompt cho LLM bịa một ý → Critic bắt được.

> **Làm Critic sớm, ngay sau Analyst.** Làm muộn thì mọi prompt phía trước đã tinh chỉnh
> quanh output không kiểm chứng, sửa lại rất tốn.

---

## Bước 6 — Trích dẫn text lên UI *(2 ngày)* 🟢 **mốc nhìn thấy được**

**Mục tiêu**: người dùng thấy được nguồn.

- Migration bảng `summary_items` + `citations` ([schema](06-luu-tru-va-schema.md))
- Analyst ghi từng ý → `summary_items`, evidence → `citations`
- API trả `summary_items` kèm `citations`
- Next.js: mỗi ý có `[04:31]`, bấm → cuộn tới transcript, highlight vàng

**Xong khi**: demo được cho người ngoài xem và họ hiểu ngay giá trị.

> Đây là **điểm dừng an toàn đầu tiên**. Kể cả dừng ở đây, sản phẩm đã hơn phần lớn dự án
> cùng đề tài.

---

## Bước 7 — Fact Extractor + bảng `facts` *(2 ngày)*

**Mục tiêu**: bắt đầu tích luỹ bộ nhớ tổ chức.

- Migration `facts` (embedding để NULL)
- `src/agents/nodes/fact_node.py` trả `list[Fact]`
- Chạy qua Critic như Analyst
- Khử trùng lặp: bỏ fact có `content` gần trùng fact đã có

**Xong khi**: chạy 5 transcript → `facts` có dữ liệu,
`SELECT * FROM facts WHERE type='decision'` ra kết quả đúng.

---

## Bước 8 — RAG bằng full-text trước *(1–2 ngày)* 🔵

**Mục tiêu**: có RAG chạy được mà **chưa cần embedding**.

- Cập nhật `tsv` bằng trigger: `to_tsvector('simple', unaccent(content))`
- `src/services/retrieval.py`: chỉ nhánh `kw` của [SQL hybrid](05-rag-va-truy-hoi.md)
- Nối vào chatbot bên phải, trả lời kèm trích dẫn

**Xong khi**: hỏi *"đã chốt deadline chưa?"* → trả lời đúng kèm nguồn.

> Tách bước 8 và 9 để có RAG dùng được sớm. Full-text tiếng Việt với `unaccent` đã bắt tốt
> tên người, tên dự án, ngày tháng — đúng thứ hay bị hỏi nhất.

---

## Bước 9 — Thêm vector + hybrid *(2–3 ngày)*

**Mục tiêu**: bắt được câu hỏi diễn đạt khác từ ngữ.

- `src/services/embedding.py` — self-host BGE-M3, chạy trên worker AI
- Backfill embedding cho `facts` đã có
- **Query Rewriter** — đừng bỏ qua ([vì sao](05-rag-va-truy-hoi.md))
- Ghép RRF, bật đủ SQL hybrid

**Xong khi**: hỏi *"ai lo phần triển khai?"* tìm ra được fact ghi *"chưa ai nhận việc deploy"*.

---

## Bước 10 — Trích dẫn nghe được *(1 ngày)*

**Mục tiêu**: bấm 🔊 nghe lại đúng đoạn.

- Endpoint ký presigned URL R2
- Frontend: `<audio src={url + '#t=' + start + ',' + end} autoPlay />`

**Xong khi**: bấm vào một ý tóm tắt → nghe đúng 15 giây người ta nói câu đó.

> Chỉ 1 ngày vì `start_ms` đã nằm sẵn trong `citations` từ Bước 6.

---

## Sau đó

| | Việc | Ghi chú |
|---|---|---|
| 11 | Planner + UI duyệt kế hoạch | `status=draft`, người duyệt mới thành `approved` |
| 12 | Personalizer | Lọc `facts.owner_user_id` — hạ tầng đã có |
| 13 | Meeting realtime + nhãn người nói | LiveKit per-track ([chi tiết](03-trich-dan-nguon.md)) |

> **Trước khi làm bước 11-13, đọc [11 — Hạn chế & hướng mở rộng](11-han-che-va-huong-mo-rong.md).**
> Tài liệu đó truy nguyên nhân gốc của các hạn chế đang gặp (STT chậm, job chết âm thầm) và
> chỉ ra rằng **thứ tự trên cần đảo lại**: Personalizer (bước 12) rẻ hơn nhiều so với vẻ ngoài
> vì `user_profiles`/`facts` đã có sẵn — thiếu đúng một node Fact Extractor; còn nhãn người nói
> cho file MP3 (mở rộng của bước 13) thì đắt và bị tốc độ STT chặn.

---

## Làm song song

**Bộ đánh giá cố định** dựng song song với Bước 4–5, đừng để cuối —
xem [08 — Chất lượng & Rủi ro](08-chat-luong-va-rui-ro.md).
