# Kế hoạch: Tự động điền Hợp đồng/Biên bản với Dual HITL

> **Trạng thái**: bản kế hoạch kỹ thuật để review — **chưa code gì**.
> Ngày viết: 2026-08-15.

## Context

Cần tính năng mới: từ 1 cuộc họp đã có transcript + facts, **tự động điền vào mẫu hợp đồng/
biên bản do người dùng upload**, với **2 điểm con người xác nhận (dual HITL)**:

1. **HITL #1 (STT)** — đoạn transcript nào PhoWhisper không chắc chắn thì dừng lại, bắt người
   dùng xác nhận/sửa TRƯỚC khi tóm tắt.
2. **HITL #2 (Hợp đồng)** — hiển thị văn bản đã điền, mỗi trường sửa tay được **hoặc** chọn từ
   **Top-5 giá trị ứng viên**, trước khi xuất `.docx`.

Tính năng này nằm ngoài phạm vi Phase 1 ([`.claude/claude.md`](../../.claude/claude.md) §1).
Kế hoạch cố tình tái dùng tối đa pattern **đã chạy thật** trong repo (Fact HITL `needs_review`,
voiceprint Top-K, `citations` đa hình, R2 storage, RQ job, `useAudioSnippet`) thay vì phát minh
lại, và cố tình **siết phạm vi** ở 3 chỗ (xem §0) để tránh lặp lại các rủi ro mà bản phản biện
[`docs/architecture/detail/18-phan-bien-luong-sinh-hop-dong.md`](../architecture/detail/18-phan-bien-luong-sinh-hop-dong.md)
đã đo được và cảnh báo.

**Ràng buộc code (OOP nghiêm ngặt)**: class + `def` tường minh, KHÔNG lambda/arrow shortcut.
Khuôn mẫu có sẵn để bám theo — **không phải style hàm rời** của `audio_pipeline_service.py`/
`retrieval.py`:

- [`src/services/voiceprint_service.py`](../../src/services/voiceprint_service.py) —
  `VoiceprintMatcher`, `PersonMergeService`, value-object `PersonCandidate`/`GanNhanKetQua`
  dùng `__slots__`, `@staticmethod def _cosine(...)`.
- [`src/services/fact_service.py`](../../src/services/fact_service.py) — `FactReviewService`:
  một instance ứng với một `Session`, `def __init__(self, db: Session) -> None`, không import
  `fastapi`, raise `AppError`.
- [`src/services/storage_service.py`](../../src/services/storage_service.py) —
  `StorageService` bọc client bên ngoài.

---

## 0. Ba quyết định phạm vi đã chốt

| Quyết định | Chọn | Lý do |
|---|---|---|
| **Cú pháp placeholder trong mẫu** | Chỉ **Jinja2 `{{ten_ben_a}}`** ở V1, thiết kế sẵn interface để cắm parser khác ở V2 | `docxtpl.get_undeclared_template_variables()` liệt kê **chính xác 100%** biến, không LLM đoán mò. Nhận diện `[TÊN]`/ô bảng trống/`……` là bài toán riêng (doc 18 §4.4) — để V2 |
| **Định dạng xuất** | Chỉ **`.docx`** ở V1 | `docxtpl` thuần Python. PDF cần LibreOffice `soffice` trong Docker image Render (+~400MB, kén font tiếng Việt) — để V2 khi đã chắc có người dùng thật |
| **Phạm vi chặn của HITL #1** | Chỉ chặn **khi dùng tính năng hợp đồng** | Luồng tóm tắt hiện tại đã chạy production, có eval evidence ([`eval/results/report.md`](../../eval/results/report.md)) — không đổi hành vi của nó |

---

## 1. Phát hiện quan trọng: STT hiện KHÔNG lưu confidence ở bất kỳ đâu

Đã kiểm tra code thật. Dữ liệu confidence **có tồn tại** trong object của `faster-whisper`
nhưng **bị vứt đi ngay tại điểm chuyển đổi** sang dataclass của dự án:

| Vị trí | Có sẵn gì | Bị vứt ở đâu |
|---|---|---|
| `faster_whisper` `Word` | `probability` (per-word) | — |
| `faster_whisper` `Segment` | `avg_logprob`, `no_speech_prob` (per-segment) | — |
| `src/services/transcription.py:345-371` `collect_timed_words()` | đọc `w.word/w.start/w.end` | **`w.probability` không bao giờ được đọc** |
| `src/services/transcription.py:438-477` `_collect_segments()` | đọc `segment.text/start/end` | **`segment.avg_logprob`, `no_speech_prob` không bao giờ được đọc** |
| `src/modal/modal_app.py:250-280, 311-359` `PhoWhisperGPU._chay_stt`/`_chay` | build dict `{"text","start","end"}` | **`w.probability` bị drop server-side**, trước khi rời container Modal |
| `src/db/models/audio.py:130-181` `TranscriptSegment` | 11 cột | **không có cột confidence nào** |

`src/services/diarize_stt.py` không chủ động vứt gì — nó chỉ **không bao giờ nhận được**
confidence vì upstream đã bỏ.

> **Hệ quả cho kế hoạch**: HITL #1 **không thể tái dùng output STT hiện tại**. Bắt buộc phải
> sửa **cả 2 pipeline** (local + Modal) + **redeploy app Modal `p034-stt-gpu`** + thêm cột DB.
> Đây là phần việc lớn nhất và rủi ro nhất của tính năng — không phải "đọc một field có sẵn".

---

## 2. Luồng UI/UX

### 2.1 Bật tính năng (tuỳ chọn)

Trang Voice Job ([`frontend/components/voice/VoiceAiPanel.tsx`](../../frontend/components/voice/VoiceAiPanel.tsx))
sau khi có transcript: thêm nút **"Tạo hợp đồng / biên bản"** → hỏi *"Bạn có cần tạo hợp đồng/
biên bản từ file này không?"*. Chọn Không → đóng, không đổi gì. Chọn Có → chọn mẫu đã có hoặc
upload mẫu `.docx` mới.

Quản lý mẫu là **trang riêng** (`frontend/app/dashboard/contracts/templates/`, theo pattern
`dashboard/organization` đã tách riêng): mẫu là tài nguyên **tái dùng nhiều lần**, không gắn
1-1 với một file audio.

### 2.2 HITL #1 — xác nhận đoạn STT không chắc chắn

Mở rộng màn Transcript Editor **đã có**:

- Đoạn `needs_review=true` → viền vàng + badge `%` độ tin cậy (tái dùng style badge
  `confidence` đã có ở màn xem fact).
- Nút **"Tóm tắt"** disable + tooltip *"Còn N đoạn cần xác nhận"* — **chỉ khi job này đã được
  đánh dấu "dùng cho hợp đồng"** (§0). Job thường: chỉ hiện badge, không chặn.
- Checkbox thoát hiểm **"Tôi đã xem, bỏ qua cảnh báo còn lại"** → set `needs_review=false` hàng
  loạt. ASR không bao giờ đạt 100% — không có lối thoát này thì nút bị khoá vĩnh viễn. Người
  dùng vẫn phải bấm rõ ràng, hành động được ghi lại.

### 2.3 Điền tự động → 2.4 HITL #2 → 2.5 Xuất file

Bấm "Điền tự động" → `POST /contracts/fill` → màn chờ (poll `status`, giống màn chờ tóm tắt).

Màn **"Xem lại hợp đồng"** (mới) — mỗi dòng một trường:

- Nhãn trường · ô nhập sửa tay trực tiếp · badge confidence
- **Dropdown Top-5 candidates** — bấm một cái → điền vào ô → `PATCH` ngay
- Nút **"Nghe lại đoạn gốc"** nếu trường có citation → **tái dùng nguyên `useAudioSnippet`**
  ([`frontend/hooks/useAudioSnippet.ts`](../../frontend/hooks/useAudioSnippet.ts)) đã xây cho
  chat citations, không viết lại
- Trường không tìm được giá trị: hiện rõ **"Chưa tìm thấy trong cuộc họp"** — không để trống
  trơn trông như lỗi. Đây là trạng thái **bình thường**, không phải ngoại lệ (doc 18 §2.4)

Nút **"Xuất .docx"** → `POST /contracts/fill/{id}/export` → presigned R2 URL (tái dùng pattern
`GET /voice/jobs/{id}/audio-url`). File xuất ra **đóng dấu "BẢN NHÁP — DRAFT"** nếu còn bất kỳ
trường nào từng `needs_review=true` lúc xuất.

---

## 3. Database schema

Tái dùng bảng `citations` đa hình đã có — thêm `claim_type='template_field'` vào tập giá trị
hợp lệ hiện tại (`'fact'`/`'summary_item'`/`'chat_answer'`), `claim_id` →
`filled_document_fields.id`. **Không tạo bảng citation riêng.**

```sql
CREATE TABLE contract_templates (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title text NOT NULL,
    original_filename text NOT NULL,
    storage_object_key text NOT NULL,      -- R2: templates/{user_id}/{template_id}/source.docx
    status text NOT NULL DEFAULT 'uploaded',  -- uploaded|parsed|failed
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE template_fields (
    id uuid PRIMARY KEY,
    template_id uuid NOT NULL REFERENCES contract_templates(id) ON DELETE CASCADE,
    field_key text NOT NULL,               -- đúng tên biến Jinja2 trong docx
    label text NOT NULL,                   -- LLM gợi ý nhãn dễ đọc
    field_type text NOT NULL DEFAULT 'text',  -- text|date|currency|number
    order_index integer NOT NULL,
    UNIQUE (template_id, field_key)
);

CREATE TABLE filled_documents (
    id uuid PRIMARY KEY,
    template_id uuid NOT NULL REFERENCES contract_templates(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_type text NOT NULL,             -- 'audio_job' | 'meeting'
    source_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'processing',  -- processing|ready|exported|failed
    error_message text,
    exported_object_key text,
    exported_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE filled_document_fields (
    id uuid PRIMARY KEY,
    filled_document_id uuid NOT NULL REFERENCES filled_documents(id) ON DELETE CASCADE,
    template_field_id uuid NOT NULL REFERENCES template_fields(id) ON DELETE CASCADE,
    value text,                            -- NULL = chưa tìm được giá trị nào
    confidence real NOT NULL DEFAULT 0,
    needs_review boolean NOT NULL DEFAULT true,
    edited_by_user boolean NOT NULL DEFAULT false,
    source_fact_id uuid REFERENCES facts(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (filled_document_id, template_field_id)
);

CREATE TABLE filled_document_field_candidates (
    id uuid PRIMARY KEY,
    filled_document_field_id uuid NOT NULL REFERENCES filled_document_fields(id) ON DELETE CASCADE,
    candidate_value text NOT NULL,
    plausibility real NOT NULL,            -- KHÔNG phải cosine similarity, xem §5.3
    source_fact_id uuid REFERENCES facts(id) ON DELETE SET NULL,
    rank integer NOT NULL,                 -- 1..5
    UNIQUE (filled_document_field_id, rank)
);
```

### 3.1 Cột mới trên bảng có sẵn (HITL #1)

```sql
ALTER TABLE transcript_segments ADD COLUMN confidence   real;     -- NULL = job cũ, chưa đo
ALTER TABLE transcript_segments ADD COLUMN needs_review boolean NOT NULL DEFAULT false;
ALTER TABLE audio_jobs ADD COLUMN for_contract boolean NOT NULL DEFAULT false;  -- bật chặn HITL #1
```

`confidence` để NULL-able có chủ đích, đúng lý do `facts.embedding` NULL-able: job đã transcribe
trước khi có tính năng này vẫn đọc được, chỉ là không có badge — không cần backfill.

---

## 4. API Endpoints

| Method | Path | Việc |
|---|---|---|
| `POST` | `/api/v1/contracts/templates` | Upload `.docx` (multipart) → tạo row, enqueue `parse_template_job` |
| `GET` | `/api/v1/contracts/templates` | List mẫu của tôi |
| `GET` | `/api/v1/contracts/templates/{id}` | Chi tiết + `template_fields` |
| `DELETE` | `/api/v1/contracts/templates/{id}` | Xoá (404 not 403 nếu không phải chủ) |
| `POST` | `/api/v1/contracts/fill` | `{template_id, source_type, source_id}` → enqueue `fill_document_job`, trả 201 |
| `GET` | `/api/v1/contracts/fill/{id}` | Status + toàn bộ field (value/confidence/needs_review/candidates) — payload chính của màn HITL #2 |
| `PATCH` | `/api/v1/contracts/fill/{id}/fields/{field_id}` | `{value, needs_review:false}` — sửa tay HOẶC chọn candidate. **Mirror hệt `PATCH /facts/{id}`** |
| `POST` | `/api/v1/contracts/fill/{id}/export` | Render `.docx`, upload R2 |
| `GET` | `/api/v1/contracts/fill/{id}/download` | Presigned URL — mirror `GET /voice/jobs/{id}/audio-url` |

Mở rộng endpoint có sẵn (không thêm mới):

- `GET /voice/jobs/{id}/transcript` — thêm `confidence`/`needs_review` mỗi segment.
- `POST /voice/jobs/{id}/summarize` — trả **409** nếu `job.for_contract=true` VÀ còn segment
  `needs_review=true`. Chặn ở backend, không chỉ disable nút ở FE.

Router mới `src/api/endpoints/contracts.py`, đăng ký 1 dòng trong
[`src/api/routes.py`](../../src/api/routes.py) (đúng quy ước 2 bước ghi trong docstring file đó).

---

## 5. AI Pipeline

### 5.1 `ConfidenceScorer` — chấm độ tin cậy STT

```python
class ConfidenceScorer:
    """Quy avg_logprob / word.probability của faster-whisper về (confidence, needs_review)."""

    def __init__(self, settings: Settings) -> None:
        self._nguong_doan = settings.stt_confidence_threshold       # vd 0.55
        self._nguong_tu = settings.stt_word_confidence_threshold    # vd 0.40

    def cham_doan(self, avg_logprob: float, no_speech_prob: float) -> tuple[float, bool]:
        """Trả (confidence 0..1, needs_review). avg_logprob là log → exp() về xác suất."""
        do_tin_cay = math.exp(avg_logprob) * (1.0 - no_speech_prob)
        return do_tin_cay, do_tin_cay < self._nguong_doan

    def co_tu_yeu(self, xac_suat_tung_tu: list[float]) -> bool:
        """True nếu có TỪ nào dưới ngưỡng — bắt được ca 'đoạn ổn nhưng 1 con số sai'."""
        for xac_suat in xac_suat_tung_tu:
            if xac_suat < self._nguong_tu:
                return True
        return False
```

Hai ngưỡng vào `config.py`, đặt cạnh `voiceprint_high_threshold`/`voiceprint_top_k`
([`src/config.py:126-127`](../../src/config.py)) với comment giải thích cùng kiểu.

Cùng triết lý Critic hạ `confidence`+bật `needs_review` cho fact — chỉ là áp ở **tầng ASR đầu
vào** thay vì tầng LLM đầu ra. `co_tu_yeu` quan trọng riêng cho hợp đồng: đúng lớp lỗi mà doc
18 §1.1 cảnh báo (con số/tên riêng nghe nhầm nhưng câu vẫn trôi chảy) — eval thật của dự án đã
gặp: *"Cloudflare R2"* → `"clau air hai"`, *"deadline"* → `"bích linh"`.

### 5.2 `TemplateFieldParser` — chỉ Jinja2 (V1)

```python
class TemplateFieldParser:
    """Liệt kê biến Jinja2 trong mẫu .docx + nhờ LLM đặt nhãn dễ đọc.

    V1 CHỈ nhận cú pháp {{ten_bien}} — docxtpl liệt kê chính xác 100%, không suy đoán.
    Placeholder tự do ([TÊN], ô bảng trống, ……) để V2: thêm class implement cùng
    interface này rồi cắm vào, không sửa FieldMapper.
    """

    def __init__(self, llm_client: LLMClient) -> None:
        self._llm = llm_client

    def phan_tich(self, docx_bytes: bytes) -> list[ParsedField]:
        bien_tho = self._lay_bien_jinja(docx_bytes)
        return self._doan_nhan_va_kieu(bien_tho)

    def _lay_bien_jinja(self, docx_bytes: bytes) -> set[str]:
        ...  # DocxTemplate(BytesIO(...)).get_undeclared_template_variables()

    def _doan_nhan_va_kieu(self, bien_tho: set[str]) -> list[ParsedField]:
        ...  # 1 lệnh LLM batch TOÀN BỘ biến, không phải 1 lệnh/biến
```

Sai sót ở `_doan_nhan_va_kieu` chỉ làm **nhãn hiển thị xấu**, không làm sai cấu trúc dữ liệu —
đây là lý do tách 2 method thay vì để LLM làm cả hai.

### 5.3 `FieldMapper` — điền giá trị + Top-5 (KHÔNG chạy trong LangGraph)

**Quyết định kiến trúc**: `FieldMapper` là một lệnh gọi LLM **tuyến tính, không rẽ nhánh**,
khác hẳn `meeting_graph.py` (thật sự cần chạy song song Curator→Analyst∥FactExtractor→Critic).
Gọi thẳng từ RQ job, không ép vào LangGraph chỉ để "cho giống".

```python
class FieldMapper:
    def __init__(self, llm_client: LLMClient) -> None:
        self._llm = llm_client

    def dien_cac_truong(
        self,
        fields: list[TemplateField],
        facts: list[Fact],
        segments: list[TranscriptSegment],
    ) -> list[FilledFieldResult]:
        ...  # 1 lệnh LLM structured-output cho CẢ mẫu

    def _kiem_tra_verbatim(self, gia_tri: str, segments: list[TranscriptSegment]) -> bool:
        """Python thuần, KHÔNG hỏi LLM: giá trị có thật sự xuất hiện trong transcript không."""
```

**Top-5 ở đây KHÁC BẢN CHẤT với voiceprint Top-K — phải nói rõ trong UI và code comment:**

| | Voiceprint Top-K | Contract field Top-5 |
|---|---|---|
| Xếp hạng bằng | **cosine similarity** trên vector 512-d thật | **`plausibility`** do LLM tự chấm khi trích |
| Bản chất | phép đo hình học, có ý nghĩa toán học | ước lượng chủ quan của LLM |
| Tên field | `similarity` | **`plausibility`** (cố ý đặt tên khác để không ai nhầm) |

Ràng buộc bắt buộc (từ doc 18 §5.2): **trường nào không có trích dẫn nguyên văn trong evidence
thì để trống, KHÔNG suy diễn** — kể cả khi làm candidates rỗng. `_kiem_tra_verbatim()` là
Python tất định, chạy **sau** LLM, đúng triết lý [`src/agents/PIPELINE.md`](../../src/agents/PIPELINE.md)
§0 (*"verification là Python thuần, chạy sau LLM"*) và cách Highlighter reduce 100% Python.

`FilledFieldResult` là value-object `__slots__`, mirror `GanNhanKetQua`:

```python
class FilledFieldResult:
    __slots__ = ("field_key", "value", "confidence", "needs_review", "source_fact_id", "candidates")

    def __init__(self, *, field_key, value, confidence, needs_review, source_fact_id, candidates) -> None:
        ...
```

### 5.4 `DocumentExporter`

```python
class DocumentExporter:
    def __init__(self, storage: StorageService) -> None:
        self._storage = storage

    def xuat_docx(self, template_bytes: bytes, gia_tri: dict[str, str], la_ban_nhap: bool) -> bytes:
        ...  # docxtpl render; la_ban_nhap=True thì chèn watermark/header "BẢN NHÁP — DRAFT"
```

---

## 6. Các file sẽ tạo/sửa

**Tạo mới (backend)**

- `src/db/models/contract.py` — 5 model ORM (§3)
- `alembic/versions/<rev>_contract_autofill.py` — 5 bảng + 3 cột (§3.1)
- `src/models/contract.py` — Pydantic schema
- `src/services/contract_template_service.py` — `ContractTemplateService` (upload/list/xoá, ACL
  404-not-403 theo `FactReviewService.lay_fact_cua_toi`)
- `src/services/contract_fill_service.py` — `ContractFillService` (tạo fill, PATCH field, export)
- `src/services/confidence_scorer.py` — `ConfidenceScorer` (§5.1)
- `src/agents/nodes/template_parser.py` — `TemplateFieldParser` (§5.2)
- `src/agents/nodes/field_mapper.py` — `FieldMapper` (§5.3)
- `src/services/document_exporter.py` — `DocumentExporter` (§5.4)
- `src/api/endpoints/contracts.py` — router (§4)

**Sửa (backend) — phần rủi ro cao nhất, xem §1**

- `src/services/transcription.py:345-371, 438-477` — đọc thêm `w.probability`,
  `segment.avg_logprob`, `segment.no_speech_prob`; thêm field vào
  `TimedWord`/`TranscriptSegment`/`TranscriptionSegment`
- `src/modal/modal_app.py:250-280, 311-359` — thêm `probability`/`avg_logprob`/`no_speech_prob`
  vào dict trả về → **BẮT BUỘC `modal deploy src/modal/modal_app.py`** (bài học từ eval:
  app deploy cũ hơn code gây `Class has no method ...`)
- `src/services/stt_modal.py:70-73` — đọc field mới
- `src/services/diarize_stt.py:181-234` — truyền confidence qua `SpeakerTurn`
- `src/services/audio_pipeline_service.py` `_ghi_transcript()` — ghi `confidence`/`needs_review`
- `src/api/endpoints/voice.py` — chặn 409 ở summarize
- `src/db/models/audio.py` — 2 cột `TranscriptSegment`, 1 cột `AudioJob`
- `src/api/routes.py` — 2 dòng đăng ký router
- `src/config.py` — 2 ngưỡng mới cạnh dòng 126-127
- `src/queue.py`/worker — 2 RQ job mới
- `requirements.txt` — `docxtpl`

**Frontend**

- `frontend/types/contract.ts`, `frontend/lib/api.ts` (thêm hàm),
  `frontend/app/dashboard/contracts/templates/page.tsx`,
  `frontend/components/contracts/FilledDocumentReview.tsx` (màn HITL #2),
  sửa Transcript Editor (badge + chặn), `VoiceAiPanel.tsx` (nút mới)

---

## 7. Thứ tự triển khai đề xuất

Chia 3 PR độc lập, mỗi PR tự chạy được và test được riêng:

1. **PR1 — STT confidence + HITL #1**: instrument 2 pipeline STT, redeploy Modal, cột DB,
   badge + chặn 409. *Không phụ thuộc gì vào phần hợp đồng, giá trị tự thân.*
2. **PR2 — Template + Parser**: upload mẫu, `TemplateFieldParser`, CRUD endpoint, trang quản lý mẫu.
3. **PR3 — Fill + HITL #2 + Export**: `FieldMapper`, màn xem lại + Top-5, xuất `.docx`.

---

## 8. Kiểm chứng (khi code xong)

**Unit test** (theo style [`tests/test_services/test_retrieval.py`](../../tests/test_services/test_retrieval.py)):
`ConfidenceScorer` với logprob biên (đoạn tốt/xấu/có từ yếu); `TemplateFieldParser` với file
`.docx` fixture nhỏ; `FieldMapper._kiem_tra_verbatim` với giá trị có/không có trong transcript.

**Test thật end-to-end**, tái dùng hạ tầng eval đã có:

1. Sinh audio test bằng [`eval/results/traces/gen_meeting_audio.py`](../../eval/results/traces/gen_meeting_audio.py)
   (đã có sẵn, nội dung hư cấu có ground truth: R2/200 triệu/20-8) — kịch bản này **cố ý chứa
   lỗi ASR đã biết** (`"clau air hai"`, `"bích linh"`), rất hợp để kiểm HITL #1 có bắt được không.
2. Upload → transcribe → **xác nhận đoạn confidence thấp đúng là 2 chỗ ASR sai thật**.
3. Upload mẫu `.docx` Jinja2 có `{{ben_a}}`, `{{ngan_sach}}`, `{{han_ban_giao}}`, `{{ma_so_thue}}`.
4. `/contracts/fill` → xác nhận: 3 trường đầu điền đúng, `{{ma_so_thue}}` **để trống** (cuộc
   họp không hề nói) — đây là **kết quả ĐÚNG**, không phải lỗi.
5. Sửa 1 trường tay + chọn 1 candidate → export `.docx` → **mở file thật kiểm tra nội dung**.
6. Dọn sạch dữ liệu test khỏi Neon + R2 (lưu ý: `facts`/`citations` **không có FK cascade**,
   phải xoá tay — đã gặp 2 lần trong phiên eval).
