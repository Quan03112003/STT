# Pipeline tóm tắt cuộc họp — tài liệu review code

> Đây là tài liệu **as-built** (đúng theo code hiện tại, không phải bản thiết kế) để review.
> Bản thiết kế/ý tưởng gốc: [`docs/architecture/04-multi-agent.md`](../../docs/architecture/detail/04-multi-agent.md).
> Lộ trình & bước tiếp theo: [`docs/architecture/07-lo-trinh-trien-khai.md`](../../docs/architecture/detail/07-lo-trinh-trien-khai.md).

---

## 0. Trả lời trước: pipeline này KHÔNG dùng "Tool"

Nhận xét đúng. Không có `@tool`, không có `bind_tools`, không có vòng lặp kiểu ReAct nào
trong 4 agent. Cần phân biệt rõ hai khái niệm hay bị lẫn:

| | Tool-calling agent (ReAct...) | Pipeline ở đây |
|---|---|---|
| LLM có tự quyết định gọi gì không | Có — model chọn tool, đọc kết quả, gọi tiếp | **Không** — mỗi node đúng 1 lần gọi LLM |
| Mục đích của "function calling" | Thực thi hành động (tra DB, gọi API, tính toán) | **Chỉ để ép schema** — DeepSeek trả JSON rời rạc nếu không ép, xem [`get_structured_llm()`](../services/llm.py) |
| Kiểm chứng đầu ra | Model tự đọc kết quả tool rồi tự đánh giá | **Python thuần**, chạy sau LLM (Critic tầng 1–2, Curator guard) |

Cụ thể, `get_structured_llm(schema)` gọi `llm.with_structured_output(schema,
method="function_calling")` — dùng cơ chế function-calling của DeepSeek như một **cách ép
định dạng đầu ra**, không phải cho model tự quyết "có nên gọi hàm này không". Không có tool
nào được đăng ký, không có kết quả tool nào được đọc lại.

**Vì sao thiết kế vậy — có chủ đích, không phải thiếu sót:**

- Bốn agent này chỉ cần đọc transcript đã có sẵn trong tay và trả lời có cấu trúc. Không có
  gì để "tra cứu" — không cần search, không cần gọi DB giữa chừng, không cần máy tính.
- Việc kiểm chứng (mã đoạn có thật không, trích dẫn có khớp không) làm bằng Python **rẻ hơn
  và tất định hơn** cho LLM tự tool-call để verify — xem [`critic.py` tầng 1–2](nodes/critic.py)
  và [`curator.py` guard](nodes/curator.py).

**Chỗ Tool thật sự sẽ xuất hiện** (chưa làm, đúng lộ trình): **Retriever** — khi chatbot/AI
nhóm cần tìm trong `facts` bằng RAG, đó là lúc cần LLM chọn có truy hồi hay không, truy hồi
gì. Xem [`docs/architecture/05-rag-va-truy-hoi.md`](../../docs/architecture/detail/05-rag-va-truy-hoi.md).

---

## 1. Sơ đồ pipeline (đúng code trong `meeting_graph.py`)

```mermaid
graph TD
    START([Transcript đầu vào]) --> CUR[curator_node]
    CUR -->|"lỗi bất ngờ"| END1([END — error])
    CUR -->|ok| ANA[analyst_node]
    ANA -->|"lỗi bất ngờ"| END2([END — error])
    ANA -->|ok| CRI[critic_node]
    CRI -->|"lỗi bất ngờ"| END3([END — error])
    CRI -->|ok| HIG[highlighter_node]
    HIG --> END4([END])
```

Router dùng chung [`_after(node_ok)`](meeting_graph.py): có `state["error"]` thì dừng
(`END`), không thì đi tiếp. Cả 4 agent đã tự chống chịu phần lớn lỗi LLM ở bên trong (xem
mục 3), nên nhánh lỗi ở graph chỉ là **lưới an toàn cuối** cho lỗi lập trình/hạ tầng thật
sự bất ngờ — không phải luồng xử lý chính.

**File liên quan:**

| File | Vai trò |
|---|---|
| [`src/agents/formatting.py`](formatting.py) | `Segment`/`Block`/`Transcript` + hàm định dạng prompt dùng chung |
| [`src/agents/meeting_state.py`](meeting_state.py) | `MeetingState` — state của graph |
| [`src/agents/meeting_graph.py`](meeting_graph.py) | Node wrapper + graph + `run_meeting_pipeline()` |
| [`src/agents/nodes/curator.py`](nodes/curator.py) | Agent 1 |
| [`src/agents/nodes/analyst.py`](nodes/analyst.py) | Agent 2 |
| [`src/agents/nodes/critic.py`](nodes/critic.py) | Agent 3 |
| [`src/agents/nodes/highlighter.py`](nodes/highlighter.py) | Agent 4 |

---

## 2. State (`MeetingState`)

```python
class MeetingState(TypedDict, total=False):
    transcript: Transcript          # mang cả segments/blocks, MUTATE TẠI CHỖ bởi Curator
    summary: Summary                # do Analyst tạo, Critic sửa confidence/lọc bớt items
    analyst_warnings: list[str]
    critiques: list[ItemCritique]
    highlights: list[Highlight]
    highlight_warnings: list[str]
    error: str | None
```

⚠️ **Điểm cần soi khi review:** `transcript` không được ghi lại vào state sau node Curator —
Curator sửa `Segment.text_cleaned` **tại chỗ** (in-place mutation) trên object Python, không
tạo bản sao. `Transcript.segments` là `@property` trả về view phẳng trỏ tới **cùng object**
nằm trong `transcript.blocks[*].segments` ([formatting.py:74-77](formatting.py)). Vì vậy các
node sau đọc `state["transcript"].segments` vẫn thấy bản đã sửa dù `curator_node` trả về
`{}` (không có key `transcript` trong dict trả về).

Đây là lựa chọn có chủ đích để tránh serialize/deserialize `Transcript` giữa các bước (rẻ),
nhưng có nghĩa là **state không thuần bất biến** — nếu sau này thêm checkpointing/thời gian
thực (LangGraph persistence) thì cách này cần xem lại, vì mutation ngầm không tương thích
tốt với replay từ checkpoint.

---

## 3. Từng agent

### 3.1 Curator — [`nodes/curator.py`](nodes/curator.py)

| | |
|---|---|
| Vào | `Segment.text_raw` |
| Ra | `Segment.text_cleaned` (ghi tại chỗ) |
| Schema LLM | `CuratedBatch { segments: [{id, text}] }` |
| Nhiệt độ | `0.0` |
| Cách chia lô | [`batched_by_block()`](formatting.py) — `BATCH_SIZE=8` đoạn/lô, **không vắt qua block** |
| Song song | `MAX_CONCURRENCY=4` |

**3 tầng sửa từ** (viết trong `CURATOR_PROMPT`, [curator.py:57](nodes/curator.py)):
1. Khớp `data/glossary.txt` (tên riêng dự án) → bắt buộc dùng đúng từ trong danh sách
2. Không khớp danh sách nhưng là thuật ngữ công nghệ phổ biến (`data/tech_terms.txt`) → LLM
   tự chuẩn hoá
3. Không chắc chắn → giữ nguyên, cấm bịa

**Guard sau LLM** (Python thuần, [`guard_invented_terms()`](nodes/curator.py)): so token
mới xuất hiện ở `text_cleaned` với `text_raw`; token nào không nằm trong glossary ∪
tech_terms thì bị nghi bịa → [`revert_suspicious_spans()`](nodes/curator.py) hoàn nguyên
**đúng cụm từ** đó bằng `SequenceMatcher`, giữ nguyên phần câu còn lại đã sửa đúng.

**Retry**: sai ánh xạ (thiếu/thừa đoạn) hoặc lỗi mạng → thử lại tối đa 1 lần
([`_retry_or_give_up()`](nodes/curator.py)); vẫn hỏng thì **giữ phần đúng đã có**, không
vứt cả lô. Đoạn không lấy được kết quả nào thì `text_cleaned = text_raw` — không bao giờ để
trống.

⚠️ **Hạn chế đã đo, ghi trong `critic.py`**: Curator có thể chọn nhầm giữa hai tên đều hợp lệ
trong từ điển (vd nghe "OpenRouter" nhưng viết ra "OpenAI" vì cả hai đều là từ thật). Guard
không bắt được ca này vì cả hai từ đều "hợp lệ". Xem mục 3.3.

### 3.2 Analyst — [`nodes/analyst.py`](nodes/analyst.py)

| | |
|---|---|
| Vào | `list[Segment]` (đọc `text_cleaned`), `list[Block]` |
| Ra | `Summary { overview, block_topics, items }` |
| Nhiệt độ | `0.2` |
| Map-reduce | Bật khi transcript > `LONG_TRANSCRIPT_CHARS=12_000` ký tự, chia `WINDOW_CHARS=9_000` |

**`evidence` là trường bắt buộc trong schema** ([`SummaryItem.evidence`](nodes/analyst.py))
— LLM không trả được một ý mà không kèm `segment_id` + `quote`. Ép ở tầng schema, không chỉ
ở prompt.

**`block_topics`**: mỗi block ghi lại các chủ đề được bàn (không ép về 1 nhãn) — dùng làm
ngữ cảnh cho Critic tầng 3, không phải để hiển thị UI.

**Kiểm tra sau LLM** ([`_validate_evidence()`](nodes/analyst.py)): bỏ `evidence` trỏ tới
`segment_id` không tồn tại; bỏ luôn `item` nào mất sạch evidence. Đây **chỉ là kiểm tra cấu
trúc** — mã đoạn có thật hay không. Không kiểm `quote` có đúng nội dung hay không (việc đó
để Critic).

⚠️ **Không có retry ở tầng gọi LLM** (khác Curator) — lỗi `llm.ainvoke()` ném thẳng lên, được
`analyst_node` trong `meeting_graph.py` bắt và dừng pipeline. Điểm này nên bàn khi review: có
cần thêm 1 lần retry giống Curator không, hay chấp nhận Analyst là bước "đắt" nên fail nhanh
báo lỗi thay vì âm thầm thử lại.

### 3.3 Critic — [`nodes/critic.py`](nodes/critic.py)

3 tầng, 2 tầng đầu **không gọi LLM**:

| Tầng | Kiểm gì | Chạy bằng | Chi phí |
|---|---|---|---|
| 1 | `segment_id` có tồn tại | Python ([`_tang_1_2`](nodes/critic.py)) | 0 |
| 2 | `quote` có nằm trong `text_cleaned` | Python (cùng hàm) | 0 |
| 3 | Đoạn gốc có thật sự nói điều ý khẳng định | LLM ([`_tang_3`](nodes/critic.py)) | 1 lần gọi/ý, song song `MAX_CONCURRENCY=4` |

Tầng 3 đưa cho LLM **cả `text_cleaned` lẫn `text_raw`** + [cửa sổ lân cận
±2 đoạn](formatting.py) (không vượt ranh giới block) + `block_topics` của Analyst.

**Phán quyết → điểm tin cậy** (`DIEM` dict, [critic.py:60](nodes/critic.py)):
`supported=1.0`, `partial=0.5`, `unsupported=0.2`. Item nào mất sạch evidence ở tầng 1/2 thì
`verdict="drop"`, `confidence=0.0`, và **bị loại khỏi `summary.items`**
([critic.py:241-242](nodes/critic.py)). Item `unsupported`/`partial` **KHÔNG bị xoá** —
chỉ hạ confidence, để UI gắn nhãn "AI suy luận" (chủ đích: xoá quá tay thì tóm tắt cụt lủn).

⚠️ **Cờ `curator_nghi_ngo` KHÔNG đáng tin** với ca "chọn nhầm giữa hai tên đều có thật" (vd
OpenAI/OpenRouter) — đã thử 3 cách, tài liệu đo lại đầy đủ ở đầu file
[critic.py:17-35](nodes/critic.py). Đây là hạn chế đã biết, không phải bug — cách xử lý
thật là **phòng** (giữ glossary đầy đủ) chứ không phải **bắt**.

**Lỗi LLM tầng 3**: bắt bằng `try/except` ngay trong `_tang_3`, trả về
`Verdict(verdict="partial", reason="Chưa kiểm chứng được (lỗi kỹ thuật)")` — lỗi kỹ thuật
không bao giờ biến thành phán quyết xấu.

### 3.4 Highlighter — [`nodes/highlighter.py`](nodes/highlighter.py)

| | |
|---|---|
| Vào | `Summary` (đã qua Critic), `list[Segment]`, `list[Block]` |
| Ra | `list[Highlight] { start_ms, end_ms, label, importance, segment_ids }` |
| Nhiệt độ | `0.2` |

**Map theo block, reduce bằng Python** ([`_chon_trong_block`](nodes/highlighter.py) +
[`pick_highlights`](nodes/highlighter.py)): mỗi block gọi LLM riêng, chạy song song
(`MAX_CONCURRENCY=4`). Lý do — đo được cuộc họp 60 phút (~600 đoạn) nếu nhét hết vào 1 prompt
ra ~18.6k token, nằm trong context DeepSeek nhưng dính hiệu ứng *Lost in the Middle* (model
bỏ sót phần giữa). Chia theo block giảm prompt lớn nhất từ 18.6k xuống ~2.8k token, đổi lại
tổng token gửi tăng ~21%.

**LLM chọn khoảng, không chọn đoạn lẻ**: schema `HighlightPick { from_segment_id,
to_segment_id, label, importance }` — một câu trả lời tách khỏi câu hỏi thì nghe không hiểu.

**Reduce hoàn toàn bằng Python, không gọi LLM thêm** ([`_to_highlights()`](nodes/highlighter.py)):
1. Loại pick có mã đoạn không tồn tại, hoặc vắt qua 2 block
2. Tự sửa nếu `from`/`to` bị đảo thứ tự
3. Gộp các khoảng chồng lấn/liền kề
4. Cắt theo ngân sách thời lượng (`MAX_TY_LE=0.12` tổng file, trần `MIN_TONG_MS=30s` /
   `MAX_TONG_MS=8min`), giữ khoảng `importance` cao trước
5. Sắp lại theo dòng thời gian để phát (không theo độ quan trọng)

Kèm [`ffmpeg_command()`](nodes/highlighter.py) sinh lệnh cắt-ghép bằng `filter_complex`
(một lần đọc file gốc, không cắt-rồi-concat nhiều lần).

---

## 4. `run_meeting_pipeline()` — cách nối 4 agent

[`meeting_graph.py:138`](meeting_graph.py):

```python
async def run_meeting_pipeline(
    source: str | Transcript,
    trace_dir: str | Path | None = None,
    on_step: Callable[[str, dict], None] | None = None,
) -> dict
```

- `trace_dir`: ghi ảnh chụp state **sau mỗi agent** ra `01_curator.json`, `02_analyst.json`,
  `03_critic.json`, `04_highlighter.json` — dùng `astream(stream_mode="updates")` để bắt sự
  kiện "node vừa xong". **Ghi file nằm ở đây, không nằm trong node** — node giữ thuần logic
  để production (RQ worker ghi thẳng DB) tái sử dụng được, không sinh file rác.
- `on_step`: callback để CLI in tiến độ (và sau này đẩy WebSocket cập nhật
  `audio_jobs.progress_stage`).
- Không truyền `trace_dir`/`on_step` → chạy như một hàm thuần, không đụng đĩa.

⚠️ **Vì sao node gọi hàm async gốc (`curate_segments`, `analyze`, `critique`,
`pick_highlights`), không gọi bản `_sync`**: các hàm `*_sync()` là `asyncio.run(...)`. Graph
chạy qua `.ainvoke()`/`.astream()` đã có sẵn event loop — gọi `asyncio.run()` lồng bên trong
sẽ ném `RuntimeError: asyncio.run() cannot be called from a running event loop`.

---

## 5. Cách chạy để review

```bash
# Từng agent riêng — debug/so sánh output 1 bước
python scripts/run_curator.py     data/mock/test.json --json out_curator.json
python scripts/run_analyst.py     out_curator.json     --json out_analyst.json
python scripts/run_critic.py      out_analyst.json     --json out_critic.json
python scripts/run_highlighter.py out_critic.json      --json out_highlight.json

# Toàn bộ pipeline qua LangGraph — cách production dùng
python scripts/run_pipeline.py data/mock/test.json \
  --json data/mock/output_pipeline.json \
  --trace-dir data/mock/trace     # mặc định đã bật, ghi 01_.. 02_.. 03_.. 04_..json
```

Mỗi file trace/output giữ **nguyên hình dạng đầu vào** (`meeting_id`/`job_id`, `blocks`,
`speaker_label`, `speaker_user_id`) và chỉ **thêm** khối của bước tương ứng — xem
[`dump_transcript()`](formatting.py) và [`snapshot()`](meeting_graph.py). Nhờ vậy mở bất
kỳ file trace nào cũng đọc được đầy đủ ngữ cảnh, không phải ghép nhiều file.

---

## 6. Checklist khi review

- [ ] `MeetingState["transcript"]` mutation tại chỗ (mục 2) — có chấp nhận được không, hay
      cần đổi sang trả state tường minh trước khi thêm checkpointing?
- [ ] Analyst không có retry ở tầng LLM (mục 3.2) — có cần thêm không?
- [ ] `curator_nghi_ngo` là tín hiệu tham khảo, KHÔNG phải hàng rào (mục 3.3) — UI có đang
      hiểu đúng ý nghĩa của cờ này không khi hiển thị?
- [ ] Ngân sách Highlighter (`MAX_TY_LE=0.12`, `MIN/MAX_TONG_MS`) — có phù hợp use case thật
      chưa, hay cần tham số hoá theo cấu hình?
- [ ] DeepSeek không tất định dù `temperature=0` (đã đo ở Curator, xem lịch sử review trước)
      — pipeline hiện chưa có bộ đánh giá cố định chạy nhiều transcript để đo tỉ lệ; xem
      [`docs/architecture/08-chat-luong-va-rui-ro.md`](../../docs/architecture/detail/08-chat-luong-va-rui-ro.md).
- [ ] Không có Tool nào trong 4 agent (mục 0) — đúng ý đồ thiết kế, không phải thiếu sót.
