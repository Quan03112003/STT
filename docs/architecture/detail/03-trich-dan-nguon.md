# 03 — Trích dẫn nguồn

> Tính năng khác biệt lớn nhất, và cũng là thứ dễ đánh mất nhất.
> Làm hai cấp: trích dẫn **text** trước, trích dẫn **nghe được** sau.
>
> ⬅️ [02 — LLM & Provider](02-llm-provider.md) · [Về mục lục](../ARCHITECTURE.md) · ➡️ [04 — Multi-Agent](04-multi-agent.md)

---

## 1. Vấn đề đang có trong code

[`transcription.py:234`](../../../src/services/transcription.py):

```python
text = " ".join(segment.text.strip() for segment in segments).strip()
```

`faster-whisper` trả về mỗi segment kèm `.start` / `.end` (giây) — dòng này **vứt hết**.

Không có timestamp thì **không có trích dẫn nào cả**: không trích dẫn text, không trích dẫn
nghe được, không chatbot có nguồn. Sửa chỗ này là
[Bước 1](07-lo-trinh-trien-khai.md) của lộ trình.

---

## 2. Ràng buộc thiết kế xuyên suốt

> **Không bao giờ đưa transcript vào LLM dưới dạng text trần.**

Luôn đánh số đoạn kèm mốc thời gian, và bắt LLM trả về mã đoạn kèm mỗi ý.

**Dạng dùng cho file MP3** (không biết ai nói — xem §5):

```
[S12 | 04:31] Mình chốt deadline demo là 15/9 nhé.
[S13 | 04:38] Ok, nhưng phần deploy chưa ai nhận.
```

**Dạng dùng cho cuộc họp của hệ thống** (biết chắc ai nói):

```
[S12 | 04:31] Nam: Mình chốt deadline demo là 15/9 nhé.
[S13 | 04:38] Lan: Ok, nhưng phần deploy chưa ai nhận.
```

LLM trả về:

```json
{"content": "Chốt deadline demo ngày 15/9", "evidence": ["S12"]}
```

Có ràng buộc này thì **cả hai cấp trích dẫn đều rơi ra tự nhiên**. Không có nó thì không cấp
nào làm được.

---

## 3. Cấp 1 — Trích dẫn text *(làm ngay)*

Mỗi ý trong bản tóm tắt hiển thị kèm nguyên văn câu gốc + mốc thời gian:

```
✓ Chốt deadline demo ngày 15/9                          [04:31]
   └ "Mình chốt deadline demo là 15/9 nhé"
```

Nếu có nhãn người nói (cuộc họp của hệ thống) thì hiện thêm tên:

```
✓ Chốt deadline demo ngày 15/9                          [04:31]
   └ "Mình chốt deadline demo là 15/9 nhé" — Nam
```

Bấm vào → cuộn tới đúng đoạn trong transcript đầy đủ, highlight vàng.

**Kỹ thuật**: chỉ là bảng `citations` nối `summary_item` ↔ `transcript_segment`. Không phụ
thuộc R2, không cần frontend phức tạp, không cần xử lý audio.

---

## 4. Cấp 2 — Trích dẫn nghe được *(sau, và dễ hơn tưởng)*

```mermaid
graph LR
    C["Người dùng bấm 🔊<br/>ở một ý tóm tắt"] --> Q["citations → start_ms=271000, end_ms=289000"]
    Q --> P["GET /api/v1/audio-jobs/{id}/play-url"]
    P --> S["Backend ký presigned URL R2<br/>(hết hạn 1 giờ)"]
    S --> A["&lt;audio src='...#t=271,289' autoplay&gt;"]
    A --> R["Phát đúng 18 giây đó rồi dừng"]
```

Toàn bộ phần "khó" nằm ở HTML5 fragment `#t=start,end` — **trình duyệt tự tua, tự dừng**.
Không cần cắt file, không cần xử lý audio phía server, không cần thư viện gì. R2 hỗ trợ HTTP
Range sẵn nên trình duyệt chỉ tải phần cần nghe.

**Vì sao vẫn xếp sau**: nó cần R2 đã dựng xong và audio gốc còn giữ. Cấp 1 không cần gì cả.

Làm cấp 1 trước để có kết quả nhìn thấy được sớm; cấp 2 thêm vào sau mà **không phải sửa lại
gì** — vì `start_ms` đã nằm sẵn trong bảng `citations` từ cấp 1.

> Đây chính là lý do phải làm §2 tử tế ngay từ đầu: cả hai cấp dùng chung một hạ tầng.

---

## 5. Nhãn người nói

Câu trả lời khác nhau hoàn toàn giữa ba tình huống — và **hai trong ba không cần ML gì cả**.

```mermaid
graph TB
    subgraph A["✅ Cuộc họp của hệ thống (5.4)"]
        A1["LiveKit — mỗi người 1 track riêng"] --> A2["STT từng track"] --> A3["speaker = 100% chắc chắn"]
    end
    subgraph B["⚙️ Import từ Zoom"]
        B1["Ghi local + 'separate audio file'"] --> B2["N file, tên có sẵn"] --> B3["→ xử lý như A"]
    end
    subgraph C["❌ File MP3 bất kỳ (5.1)"]
        C1["1 luồng trộn sẵn"] --> C2["speaker = NULL"]
    end
```

### 5.1 Cuộc họp của hệ thống — miễn phí, chính xác tuyệt đối

LiveKit là SFU: mỗi người tham gia là **một audio track riêng biệt**, kèm `participant
identity`. Bạn không nhận một luồng trộn sẵn rồi phải đoán — bạn nhận N luồng tách bạch, mỗi
luồng đã biết chính xác của ai.

| Ưu điểm | Chi tiết |
|---|---|
| Chính xác 100% | Kể cả khi hai người nói chồng lên nhau — thứ mà mọi thuật toán diarization đều hỏng |
| Map thẳng sang `user_id` | `participant identity` chính là user trong DB → dùng ngay cho cá nhân hoá và gán việc |
| Nhận dạng tốt hơn | Mỗi track sạch, không lẫn tiếng người khác |
| Đánh đổi | Tốn N lần compute STT thay vì 1 |

**Module 5.4 không cần speaker diarization.** Đừng viết dòng code ML nào cho việc này.

### 5.2 Import từ Zoom

Zoom có hai cơ chế, khác nhau:

| Cách | Zoom cho gì | Điều kiện |
|---|---|---|
| Ghi local + bật **"Record a separate audio file of each participant"** | **N file audio riêng**, tên file có sẵn tên hiển thị | Phải bật **trước** khi họp, trong Settings → Recording |
| Ghi cloud + **Audio transcript** | File **VTT có nhãn người nói** | Tài khoản trả phí, phải bật tính năng transcript |
| Chỉ có 1 file MP3 trộn sẵn | Không gì cả | → như §5.3 |

Cách một là tốt nhất — nó đưa bài toán về đúng tình huống §5.1.

> **Bẫy ở cách hai**: transcript tự động của Zoom hỗ trợ tiếng Việt rất hạn chế, cần tự kiểm
> tra trên tài khoản của mình. Nếu text tệ thì **đừng bỏ file VTT đi**:
>
> Lấy **nhãn người nói + mốc thời gian** từ VTT của Zoom, lấy **nội dung text** từ PhoWhisper,
> ghép hai thứ theo timestamp. Zoom biết ai nói lúc nào; PhoWhisper nghe tiếng Việt tốt hơn.

### 5.3 File MP3 bất kỳ — Phase 1 **không làm**

Chỉ khi có đúng một file trộn sẵn thì mới cần speaker diarization thật (`pyannote`,
`WhisperX`). Ba lý do bỏ qua ở Phase 1:

1. **Đầu ra chỉ là `SPEAKER_00`, `SPEAKER_01`** — không ra tên người. Vẫn phải làm UI cho
   người dùng tự đặt tên.
2. **Render không có GPU.** Diarization nặng gần bằng STT → nhân đôi thời gian xử lý cho một
   tính năng phụ.
3. **Họp tiếng Việt hay nói chồng lên nhau**, mic laptop kém — đúng điều kiện diarization sai
   nhiều nhất. Gán nhầm lời cho người khác trong biên bản họp là kiểu sai tệ nhất có thể.

### 5.4 Schema — đã làm

Hai cột đã thêm vào `transcript_segments`
([migration `b3c7e1a94f22`](../../../alembic/versions/20260806_1200_b3c7e1a94f22_add_speaker_to_transcript_segments.py)):

```sql
speaker_label    varchar(255)   -- "Nam" | NULL
speaker_user_id  uuid           -- FK users(id) ON DELETE SET NULL, NULL nếu không phải user hệ thống
```

| Module | `speaker_label` | `speaker_user_id` |
|---|---|---|
| Tóm tắt MP3 (5.1) | `NULL` | `NULL` |
| Cuộc họp hệ thống (5.4) | tên hiển thị | user id |

Thêm cột lúc bảng còn rỗng thì gần như miễn phí; thêm sau khi đã có dữ liệu và code chạy khắp
nơi thì tốn hơn nhiều. `speaker_user_id` là thứ nối thẳng tới Personalizer về sau.

**Quy tắc hiển thị**: chỉ hiện tên khi `speaker_label IS NOT NULL`. Đừng để LLM đoán tên từ
ngữ cảnh — nó sẽ gán sai người cho một câu nói, và đó là kiểu sai tệ nhất trong biên bản họp.

---

## 6. Trích dẫn cho câu trả lời của chatbot

Chatbot trả lời từ RAG cũng trích dẫn, nhưng nguồn đa dạng hơn:

| Nguồn | Hiển thị | Bấm vào thì |
|---|---|---|
| Đoạn họp | `📼 Họp 12/8 · 04:31` | Nghe lại / mở transcript |
| Tin nhắn text | `💬 Nhóm Backend · 10/8` | Nhảy tới tin nhắn đó |
| Voice message | `🎤 Tiến · 11/8` | Phát voice message |

Bảng `citations` thiết kế đa hình (`source_type` + `source_id`) để phục vụ cả ba.
Xem [06 — Lưu trữ & Schema §5](06-luu-tru-va-schema.md).

---

## Đọc tiếp

- [04 — Multi-Agent](04-multi-agent.md) — agent nào sinh ra evidence
- [06 — Lưu trữ & Schema](06-luu-tru-va-schema.md) — bảng `citations`
- [07 — Lộ trình](07-lo-trinh-trien-khai.md) — Bước 1, 6, 10
