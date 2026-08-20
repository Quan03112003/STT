# AGENT_FINETUNE_ARCHITECTURE_PLAN.md

> Architecture + Data + ML Strategy Review — 2026-08-19.
>
> ⚠️ **Tài liệu gốc `KẾ HOẠCH FINE-TUNE LLM CHO AGENT (LOCAL HOSTING)` KHÔNG có trong repo.**
> Tôi đã tìm toàn cây (`docs/`, mọi `*.md`) — không thấy. Phần §13 review theo **bản tóm tắt
> các đề xuất Tech Lead liệt kê trong prompt**, không phải theo văn bản gốc. Có file thật thì
> gửi đường dẫn để review lại.
>
> ⚠️ **Không có truy cập internet trong phiên này.** Mọi khuyến nghị về model nền là **theo
> hiểu biết sẵn có, chưa xác minh lại** — đánh dấu 🔶. Phải kiểm lại trước khi tiêu tiền.
>
> ✅ Mọi con số về **dữ liệu và code** đều đo trên Neon thật + đọc source ngày 2026-08-19.

---

# 0. KẾT LUẬN NGẮN — đọc trước

Phép đo dữ liệu thật lật ngược tiền đề của cả kế hoạch:

| Nguồn dữ liệu | Số lượng THẬT | Cần cho fine-tune |
|---|---|---|
| `audio_jobs` xong | **15** | hàng trăm |
| `transcript_segments` | 627 | — |
| — có `text_cleaned` (cặp Curator) | **88** | 1k–5k |
| `facts` | **106** | 2k–10k |
| `summary_items` | 149 | 1k+ |
| `filled_document_fields` người sửa tay | **24** | vài trăm |
| `template_fields` heuristic | 177 | vài trăm ✅ |

> 🔴 **Hôm nay chưa fine-tune được agent sinh văn bản nào.** Không phải vì kỹ thuật, mà vì
> **không có dữ liệu**. Việc P0 không phải training — mà là **xây đường thu thập dữ liệu**.

Và một phát hiện chặn cứng hướng HITL:

> 🔴 **DB không phân biệt được nội dung do AI sinh với nội dung người sửa.** `text_cleaned` bị
> ghi bởi **cả** Curator (`curator.py:229,327`) **lẫn** người dùng (`voice_service.py:546`),
> vào **cùng một cột**, không có cột nguồn gốc. ⇒ 88 cặp kia **không biết cái nào là nhãn
> vàng**. Chỉ `filled_document_fields.edited_by_user` có cờ nguồn gốc (24 dòng).

---

# 1. Kiến trúc AI hiện tại

## 1.1 Sơ đồ thật (đọc từ code, không từ tài liệu cũ)

```
                       ┌─── Đường AUDIO / MEETING ───┐
MP3 / n track mic
   │
   ├─ PhoWhisper-medium-ct2 (STT, faster-whisper hoặc Modal GPU)   ← KHÔNG phải LLM
   ├─ sherpa-onnx diarization (segmentation + speaker embedding)   ← KHÔNG phải LLM
   ↓
transcript_segments (text_raw, speaker_label, start_ms)
   ↓
[Curator]  lô 8 đoạn/lượt gọi ──→ text_cleaned      (+ revert_suspicious_spans, Python)
   ↓
formatting.parse_transcript → Segment[] + Block[] (cửa sổ ~7-8 phút)
   ↓
   ├─────────────→ [Analyst]  MAP theo block → REDUCE  ──→ summary_items + overview
   │                                │
   │                                ↓
   │                          [Critic]  chấm từng SummaryItem → confidence
   │                                ↓
   │                          [Highlighter] → audio_highlights (đoạn nghe lại)
   │
   └─────────────→ [FactExtractor] MAP theo block
                        ├─ [ConclusionConsolidator]  REDUCE xuyên block (1 lượt)
                        └─ [FactValidator]
                             ├─ Tier 1 QuantitativeValidator  ← PYTHON THUẦN, không LLM
                             └─ Tier 2 QualitativeCritic      ← LLM, chỉ decision/commitment
                        ↓
                     facts (+ embedding 1024 chiều) + citations

                       ┌─── Đường CHAT / RAG ───┐
câu hỏi người dùng
   ↓
[QueryRewriter] → truy vấn độc lập
   ↓
retrieval.py  (hybrid: pgvector + full-text tsv, lọc needs_review=False)
   ↓
[RAGAnswer]  → câu trả lời + citations

                       ┌─── Đường TEMPLATE / FILL ───┐
.docx tải lên
   ↓
├─ nhánh JINJA: docxtpl liệt kê biến → [TemplateParser: đặt nhãn+kiểu]   ← LLM phụ
└─ nhánh HEURISTIC: PlaceholderScanner (PYTHON THUẦN, regex+neo)
        ↓
   [TemplateParser: _suy_ten_tu_hit]  ← LLM đặt tên + vai (tập đóng)
   ↓
template_fields (field_key, label, field_type, detected_by, vai_goi_y)
   ↓
   ├─ có vai → MinutesFieldResolver  ← PYTHON THUẦN, không LLM
   └─ không vai → [FieldMapper]  ← LLM + _kiem_tra_verbatim (Python)
   ↓
filled_document_fields → template_jinja_converter → DocumentExporter (.docx)
```

## 1.2 Dữ liệu chạy trên mỗi cạnh

| Cạnh | Dữ liệu |
|---|---|
| STT → Curator | `text_raw` + `speaker_label` + timestamp, lô 8 đoạn |
| Curator → Analyst/FactExtractor | `text_cleaned`, gom thành `Block` (~7-8 phút) |
| Analyst → Critic | `SummaryItem{topic, content, evidence[]}` |
| FactExtractor → Validator | `ExtractedFact{type, topic, content, owner_name, due_date, evidence[]}` |
| Validator → DB | `+confidence, needs_review, review_fields` |
| QueryRewriter → retrieval | chuỗi truy vấn đã viết lại |
| TemplateParser → resolver | `field_key, label, field_type, vai_goi_y` |
| FieldMapper → DB | `raw_quote` (xác minh) + `normalized_value` (điền) + `plausibility` |

---

# 2. Agent Inventory

Nhà cung cấp hiện tại: **`llm_provider="openai"`, `model_name="deepseek-chat"`** (`config.py:54,60`),
gọi qua `src/services/llm.py` → `get_structured_llm(schema, method="function_calling")`.

| # | Agent | File | Schema đầu ra | Lượt gọi / job (đo thật) | Task type | VN? | Schema chặt? | Suy luận? |
|---|---|---|---|---|---|---|---|---|
| 1 | **Curator** | `nodes/curator.py:235` | `CuratedBatch` | **~2 (trung vị), tối đa ~18** — lô 8 đoạn | TEXT CORRECTION | 🔴 rất cao | trung bình | thấp |
| 2 | **Analyst** | `nodes/analyst.py:146,190` | `Summary` | 1/block + 1 reduce (~2-4) | SUMMARIZATION | cao | trung bình | 🔴 cao |
| 3 | **Critic** | `nodes/critic.py:173` | `Verdict` | 1/SummaryItem (~9) | VALIDATION/JUDGE | cao | thấp | cao |
| 4 | **Highlighter** | `nodes/highlighter.py:540` | struct | 1 | EXTRACTION (span) | trung bình | cao | trung bình |
| 5 | **FactExtractor** | `nodes/fact_extractor.py:507` | `FactBatch` | 1/block (~2-4) | STRUCTURED EXTRACTION | cao | 🔴 rất cao | trung bình |
| 6 | **ConclusionConsolidator** | `nodes/conclusion_consolidator.py:149` | `ConclusionBatch` | ≤1 | STRUCTURED EXTRACTION | cao | cao | cao |
| 7 | **QualitativeCritic** (Tier 2) | `fact_extractor.py:396` | `CommitmentAssessment` | 1/decision+commitment | VALIDATION/JUDGE | cao | thấp | cao |
| 8 | **FieldMapper** | `nodes/field_mapper.py:333` | `DanhSachTruongDaDienTho` | **1/tài liệu** | SEMANTIC MATCHING + EXTRACTION | cao | 🔴 rất cao | trung bình |
| 9 | **TemplateParser (jinja)** | `nodes/template_parser.py:181` | `DanhSachTruongDuDoan` | 1/mẫu | CLASSIFICATION (nhãn+kiểu) | trung bình | cao | thấp |
| 10 | **TemplateParser (heuristic)** | `nodes/template_parser.py:256` | `DanhSachTruongSuyDoan` | 1/mẫu | CLASSIFICATION ×3 | cao | cao | thấp |
| 11 | **QueryRewriter** | `nodes/query_rewriter.py:44` | `RewrittenQuery` | 1/câu hỏi | QUERY REWRITING | cao | thấp | thấp |
| 12 | **RAGAnswer** | `nodes/rag_answer.py:37` | text | 1/câu hỏi | GENERATION | 🔴 rất cao | không | cao |
| 13 | **Punctuation** | `services/punctuation.py:98` | text | tuỳ | TEXT CORRECTION | cao | không | thấp |
| 14 | **QA service** | `services/qa.py:23` | text | tuỳ | GENERATION | cao | không | cao |
| 15 | **voice_nodes** | `nodes/voice_nodes.py:142` | `MeetingAnalysis` | — | SUMMARIZATION | cao | cao | cao |

**KHÔNG phải LLM — đừng nhầm vào phạm vi fine-tune:**

| Thành phần | File | Loại |
|---|---|---|
| PhoWhisper-medium-ct2 | `config.py:65` | ASR (đã fine-tune sẵn cho tiếng Việt) |
| sherpa-onnx diarization | `config.py:94-98` | segmentation + speaker embedding ONNX |
| Embedding facts 1024d | `services/embedding.py` | encoder (Modal `p034-embed`) |
| `PlaceholderScanner` | `nodes/placeholder_scanner.py` | regex + neo, **Python thuần** |
| `MinutesFieldResolver` | `services/minutes_field_resolver.py` | dict tra vai, **Python thuần** |
| `QuantitativeValidator` (Tier 1) | `fact_extractor.py` | date grounding, **Python thuần** |
| `_kiem_tra_verbatim` | `field_mapper.py` | SequenceMatcher + hàng rào số |
| `ConfidenceScorer` | `services/confidence_scorer.py` | ngưỡng |
| `transcript_postprocess` | 37KB | luật chuẩn hoá tiếng Việt |

⚠️ `voice_nodes.py`, `punctuation.py`, `qa.py` có vẻ là **đường cũ/song song** — cần xác nhận
còn được gọi không trước khi đưa vào phạm vi. **Chưa xác minh.**

---

# 3. Ma trận quyết định fine-tune

Nguyên tắc áp dụng: *"Task này có THẬT SỰ cần một LLM sinh văn bản không?"*

| Agent | Cần LLM sinh? | Quyết định V1 | Lý do |
|---|---|---|---|
| **TemplateParser (heuristic)** | **KHÔNG** | 🟢 **Encoder classifier** | 3 task phân loại độc lập trên chuỗi ngắn. Xem §17 |
| **QueryRewriter** | **có thể KHÔNG** | 🟡 luật + model nhỏ | Xem §18 |
| **Curator** | CÓ (hoặc seq2seq) | 🔴 **CHƯA — thiếu dữ liệu vàng** | Xem §19 |
| **FactExtractor** | CÓ | 🟡 ứng viên distill tốt nhất, **sau khi có dữ liệu** | Xem §20 |
| **Analyst** | CÓ | 🔴 **KHÔNG fine-tune sớm** | Cần long-context + suy luận xuyên đoạn |
| **Critic / QualitativeCritic** | CÓ | 🔴 **KHÔNG fine-tune** | Nguy cơ giám sát vòng tròn — §22 |
| **ConclusionConsolidator** | CÓ | 🔴 KHÔNG | ≤1 lượt/job, lợi ích chi phí ~0 |
| **FieldMapper** | CÓ | 🔴 KHÔNG | 1 lượt/tài liệu; đang là điểm nóng đúng-sai (CODEX_PLAN_FILL_V2) |
| **Highlighter** | trung bình | 🔴 KHÔNG | 1 lượt/job |
| **RAGAnswer** | CÓ | 🔴 KHÔNG | Trực tiếp ra mặt người dùng, rủi ro cao nhất |

> 🔴 **Chỉ 1 agent xứng đáng làm ngay, và nó KHÔNG cần fine-tune LLM.**

---

# 4. Kế hoạch dữ liệu theo từng agent

## 4.1 TemplateParser — **dữ liệu ĐỦ ngay hôm nay**

| | |
|---|---|
| Nguồn | `template_fields` (283 dòng, **177 heuristic**) + `PlaceholderHit` sinh lại được từ mẫu `.docx` |
| Input | `context_truoc`, `context_sau`, `context_dong_truoc`, `raw`, `goi_y` |
| Nhãn 1 | `is_placeholder` (nhị phân) — suy từ hit **được chấp nhận** hay không |
| Nhãn 2 | `field_type` ∈ {text, date, currency, number} — có sẵn trên cột |
| Nhãn 3 | `vai_goi_y` ∈ `VAI_HOP_LE` (9 giá trị) + none — có sẵn trên cột |
| Chất lượng | 🟡 **BẠC** — do LLM sinh, chưa người duyệt |
| Tự động? | ✅ hoàn toàn |
| Người gán? | Cần cho **tập test** (~100 dòng) — không cần cho train |
| Synthetic? | ✅ dễ: sinh `.docx` với mẫu câu biên bản VN + dấu chấm |

⚠️ **Bẫy:** nhãn hiện tại là output của chính LLM ta muốn thay ⇒ train xong chỉ **bắt chước**,
không giỏi hơn. Chấp nhận được **nếu** mục tiêu là *rẻ hơn/nhanh hơn ở chất lượng tương đương*,
KHÔNG chấp nhận nếu mục tiêu là *chính xác hơn*. Phải nói rõ mục tiêu trước khi train.

## 4.2 Curator — **dữ liệu quý nhất, nhưng đang HỎNG NGUỒN GỐC**

| | |
|---|---|
| Nguồn lý tưởng | `(text_raw, text_cleaned)` — ASR nhiễu → bản sạch đã kiểm |
| Có thật | **88 cặp** |
| 🔴 Vấn đề | `text_cleaned` bị ghi bởi **cả** Curator (LLM) **lẫn** người dùng, **cùng cột, không cột nguồn gốc** ⇒ **không tách được vàng/bạc** |
| Chất lượng | ❓ **không xác định được** |
| Split | theo `job_id` |

**Việc phải làm TRƯỚC khi nghĩ tới training:** thêm cột nguồn gốc cho `transcript_segments`
(ví dụ `cleaned_by ∈ {curator, human}` + `cleaned_at`). Đây là **P0 thật sự** của toàn kế hoạch.
Không có nó, mọi cặp thu được về sau vẫn vô giá trị cho training.

## 4.3 FactExtractor

| | |
|---|---|
| Nguồn | `facts` (**106**) + `citations` (378) + `transcript_segments` |
| Input | text của một `Block` |
| Target | `FactBatch{facts:[{type, topic, content, owner_name, due_date, evidence}]}` |
| Chất lượng | 🟡 bạc (LLM) — nhưng **có cổng kiểm**: `validate_fact_evidence` + Tier 1 Python + citation |
| Ưu điểm | Output cấu trúc chặt + **có validator tất định** ⇒ lọc mẫu bịa được tự động |
| Thiếu | 106 fact ≈ **1-2% mức cần** |
| Split | theo `source_id` (job/meeting) |

## 4.4 FieldMapper / HITL

| | |
|---|---|
| Nguồn vàng | `filled_document_fields.edited_by_user=True` → **24 dòng** |
| Giá trị | ✅ **Đây là nhãn vàng thật duy nhất trong hệ thống** (AI đoán X → người sửa thành Y) |
| 🔴 Thiếu | **không lưu giá trị AI ĐOÁN ban đầu** — chỉ lưu giá trị cuối. Nên không dựng được cặp (AI → người) |

**Việc phải làm:** lưu `value_ai_goc` khi người dùng sửa lần đầu. Rẻ, và biến mọi lần sửa
thành dữ liệu huấn luyện.

## 4.5 QueryRewriter

| | |
|---|---|
| Nguồn | 🔴 **KHÔNG có bảng lưu truy vấn** — chưa kiểm thấy `query_log` nào |
| Kết luận | **Không có dữ liệu.** Phải log `(câu hỏi gốc, câu viết lại, kết quả truy hồi, người dùng có bấm citation không)` trước |

## 4.6 Analyst / Critic / Highlighter

`summary_items` 149, `citations` 378 — quá ít, và Critic là nhãn do chính LLM chấm.

---

# 5. Kỹ thuật ML khuyến nghị theo agent

| Agent | Luật | ML cổ điển | Encoder | Seq2Seq | LLM nhỏ | QLoRA | **Chọn** |
|---|---|---|---|---|---|---|---|
| TemplateParser `is_placeholder` | 🟡 một phần | ✅ | ✅✅ | ❌ | 🟡 | ❌ | **Encoder nhị phân** |
| TemplateParser `field_type` | 🟡 | ✅ | ✅✅ | ❌ | 🟡 | ❌ | **Encoder 4 lớp** |
| TemplateParser `vai` | ✅ đang dùng dict | ✅ | ✅✅ | ❌ | 🟡 | ❌ | **dict + Encoder 10 lớp** |
| QueryRewriter | ✅ nhiều ca | 🟡 | 🟡 | ✅ | ✅ | 🟡 | **luật + 1-3B nếu cần** |
| Curator | 🟡 glossary | ❌ | 🟡 token-level | ✅✅ | ✅ | ✅ | **seq2seq hoặc LLM nhỏ** |
| FactExtractor | ❌ | ❌ | 🟡 | 🟡 | ✅ | ✅✅ | **QLoRA 3-7B (khi đủ data)** |
| Analyst | ❌ | ❌ | ❌ | 🟡 | 🟡 | 🟡 | **giữ API** |
| Critic | 🟡 | ✅ | ✅ | ❌ | 🟡 | ❌ | **giữ API / luật** |
| FieldMapper | 🟡 | 🟡 | ✅ | ❌ | ✅ | 🟡 | **giữ API** |
| RAGAnswer | ❌ | ❌ | ❌ | ❌ | 🟡 | 🟡 | **giữ API** |

---

# 6. Chọn model nền

🔶 **Tất cả mục này CHƯA xác minh lại — không có internet trong phiên. Phải kiểm trước khi tiêu tiền.**

## 6.1 Encoder cho TemplateParser (P0)

| Model | Kích thước | Ghi chú |
|---|---|---|
| **PhoBERT-base** 🔶 | ~135M | Chuyên tiếng Việt, train được trên Mac trong **vài phút** |
| XLM-R base 🔶 | ~270M | Đa ngữ, mạnh hơn cho chuỗi trộn Việt-Anh |
| Sentence-transformer đa ngữ 🔶 | ~120M | Chỉ cần embed + LogisticRegression phía trên |

> Với ~200 mẫu, **embedding đóng băng + LogisticRegression** thường bằng hoặc hơn fine-tune
> cả encoder, và train trong **vài giây**. Làm cái này TRƯỚC.

## 6.2 Nếu về sau cần LLM (Curator/FactExtractor)

| Ứng viên | Đánh giá cho P-034 |
|---|---|
| Qwen2.5-7B-Instruct 🔶 | Hợp lý: tiếng Việt khá trong nhóm mở, function-calling tốt, GGUF/MLX sẵn |
| Qwen2.5-3B 🔶 | **Ưu tiên hơn cho task cấu trúc hẹp** — đủ, rẻ, chạy Mac thoải mái |
| Gemma-2-9B 🔶 | ⚠️ Kiểm license kỹ; structured output yếu hơn Qwen theo kinh nghiệm |
| Llama-3.1-8B 🔶 | Tiếng Việt yếu hơn Qwen; **không khuyến nghị** cho task tiếng Việt nặng |

> **Phản đối giả định 7B-14B:** không task nào trong §2 được chứng minh cần 7B. FactExtractor
> và Curator là task hẹp, schema chặt — 3B fine-tune thường đủ. **Bắt đầu 3B, chỉ lên 7B khi
> đo được là 3B không đạt.**

---

# 7. Hạ tầng huấn luyện

| | PATH A — Mac (Apple Silicon) | PATH B — Modal GPU |
|---|---|---|
| Hợp với | Encoder ≤300M, LoRA ≤3B | QLoRA 7B+, dataset lớn |
| Công cụ | MLX-LM, `transformers`+PEFT, sentence-transformers | PEFT+TRL, Unsloth 🔶 |
| RAM/VRAM | Encoder: **<8GB**; LoRA 3B 4-bit: ~12-16GB 🔶 | A10G/A100 |
| Phục vụ | llama.cpp/GGUF, MLX | vLLM |
| Chi phí | 0 | theo giờ |

Dự án **đã có Modal** (`p034-stt-gpu`, `p034-embed`) ⇒ PATH B không phải hạ tầng mới.

**Khuyến nghị:** P0 (encoder) làm **PATH A**, mất vài phút. Chỉ dùng PATH B khi thật sự tới
bước LLM.

---

# 8. Khung đánh giá — mỗi agent một metric riêng

| Agent | Metric bắt buộc |
|---|---|
| TemplateParser | `is_placeholder` P/R/F1; `field_type` accuracy; `vai` accuracy; **tỉ lệ JSON hợp lệ**; 🔴 **tỉ lệ bịa (đang 0% — không được xấu đi)** |
| Curator | WER/CER trước-sau; 🔴 **tỉ lệ hỏng SỐ**; tỉ lệ giữ nguyên danh từ riêng; tỉ lệ "sửa thành sai" |
| FactExtractor | P/R/F1 theo `type`; tỉ lệ bịa (evidence không khớp); accuracy `due_date`/`owner` |
| Analyst | coverage; faithfulness; người chấm |
| Critic | false-accept rate / false-reject rate |
| QueryRewriter | 🔴 **Recall@K và MRR SAU truy hồi** — không chấm câu viết lại bằng mắt |
| FieldMapper | field precision/recall; 🔴 **wrong auto-fill rate** (xem CODEX_PLAN_FILL_V2 §B0) |
| Highlighter | span IoU với đoạn người chọn |
| RAGAnswer | tỉ lệ câu có citation đúng; người chấm |

---

# 9. Lộ trình ưu tiên

| # | Việc | Loại | Vì sao thứ tự này |
|---|---|---|---|
| **P0** | **Thêm cột nguồn gốc dữ liệu** (`transcript_segments.cleaned_by`, `filled_document_fields.value_ai_goc`, log QueryRewriter) | Kỹ thuật dữ liệu | 🔴 **Không có nó thì mọi dữ liệu thu về sau đều vô giá trị.** Rẻ. Mỗi ngày trễ là mất dữ liệu vĩnh viễn |
| **P0** | **TemplateParser → encoder classifier** | ML | Dữ liệu đủ NGAY (177 dòng), train vài phút trên Mac, đánh giá tất định, rủi ro thấp nhất |
| **P1** | Thu thập dữ liệu Curator có nguồn gốc rõ | Dữ liệu | Cặp ASR→sạch là tài sản giá trị nhất; phụ thuộc P0 |
| **P1** | QueryRewriter: log + đo Recall@K của prompt hiện tại | Đo đạc | Chưa biết có vấn đề gì để giải quyết |
| **P2** | FactExtractor distill (khi ≥2k fact) | ML | Ứng viên distill tốt nhất, nhưng cần dữ liệu gấp 20 lần hiện có |
| **P2** | Curator seq2seq/LLM nhỏ (khi ≥1k cặp vàng) | ML | — |
| **P3** | Analyst / Critic / FieldMapper / RAGAnswer | — | **Không fine-tune.** Giữ API |

---

# 10. Thí nghiệm đầu tiên (chỉ P0)

**TemplateParser classifier — làm được trong một buổi:**

- Stage 0: đo baseline — chạy prompt hiện tại trên 177 dòng, ghi accuracy 3 nhãn + chi phí + độ trễ.
- Stage 1: trích `(context_truoc, raw, context_sau, context_dong_truoc)` → embedding đóng băng
  → LogisticRegression 3 đầu ra. Split **theo `template_id`**, không theo dòng.
- Stage 2: so 3 chiều — API hiện tại / encoder+LR / (nếu cần) encoder fine-tune.
- Cổng: chỉ thay thế khi **accuracy ≥ API** và **tỉ lệ bịa không tăng**.

---

# 11. Triển khai & fallback

Kiến trúc hiện tại đã sẵn cho việc này: **mọi agent gọi qua `src/services/llm.py`**
(`get_structured_llm` / `ainvoke_ket_qua`) ⇒ chỉ cần thêm router ở **một chỗ**, không sửa agent.

```
Agent → llm.py (Model Router)
          ├── model local  → validator (schema + luật) ─┬─ PASS → dùng
          │                                             └─ FAIL → ↓
          └── API DeepSeek (fallback)
```

**Điều kiện fallback bắt buộc:** JSON/schema sai · validator tất định fail · context vượt hạn ·
confidence dưới ngưỡng · ngoài phân bố. 🔴 **Không gỡ API trước khi shadow chạy đủ lâu.**

---

# 12. Rủi ro

1. 🔴 **Giám sát vòng tròn** — train trên output của chính model đang thay ⇒ trần chất lượng
   = teacher, và **kế thừa nguyên si lỗi hệ thống** của teacher.
2. 🔴 **Rò rỉ dữ liệu** — segment/fact cùng một cuộc họp rơi vào cả train lẫn test ⇒ điểm ảo.
   **Bắt buộc split theo `job_id`/`meeting_id`/`template_id`.**
3. 🔴 **Overfit trên 15 job** — 15 cuộc họp không đại diện cho phân bố thật.
4. 🔴 **PII** — transcript chứa tên thật, số điện thoại, nội dung nội bộ. Cần chính sách trước
   khi đưa ra dịch vụ ngoài hoặc lưu dataset.
5. 🔴 **Điều khoản nhà cung cấp** — dùng output DeepSeek/Gemini để train model cạnh tranh
   **có thể vi phạm ToS**. ⚠️ **PHẢI kiểm pháp lý trước khi distill.** Chưa kiểm.
6. 🟡 **License model nền** — Gemma/Llama có ràng buộc riêng, phải đọc trước khi dùng thương mại.
7. 🟡 **Hỏng schema** — DeepSeek đã cần `method="function_calling"`; model local có thể yếu hơn.

---

# 13. Review kế hoạch gốc

> Theo **bản tóm tắt trong prompt**, không phải văn bản gốc (không tìm thấy trong repo).

| Đề xuất | Phán quyết | Lý do |
|---|---|---|
| Thay API bằng SLM local | 🟡 **MODIFY** | Đúng hướng dài hạn, nhưng **chưa đo chi phí thật**. Curator trung vị chỉ ~2 lượt/job — tiết kiệm có thể không đáng công |
| Model **7B-14B** | 🔴 **MODIFY** | Không task nào chứng minh cần 7B. Bắt đầu **encoder 135M** và **LLM 3B** |
| **QLoRA** | 🟡 **MODIFY** | Đúng kỹ thuật, **sai thứ tự**. Task P0 không cần LLM |
| **MLX trên Apple Silicon** | ✅ **KEEP** | Hợp với encoder nhỏ và LoRA ≤3B |
| Modal GPU | ✅ **KEEP** | Đã có sẵn hạ tầng |
| **TemplateFieldParser làm đầu tiên** | ✅ **KEEP — nhưng đổi phương pháp** | Thứ tự đúng (dữ liệu đủ, đánh giá tất định) nhưng **KHÔNG dùng LLM 7B** — dùng classifier. Xem §17 |
| **QueryRewriter thứ hai** | 🔴 **NEEDS MEASUREMENT** | **Không có dữ liệu truy vấn nào được lưu.** Chưa biết prompt hiện tại có vấn đề gì |
| **Curator thứ ba** | 🔴 **MODIFY** | Giá trị cao nhất nhưng **chặn bởi nguồn gốc dữ liệu** — 88 cặp không tách được vàng/bạc |
| Qwen2.5 | 🟡 **KEEP có điều kiện** 🔶 | Lựa chọn hợp lý nhất trong ba, nhưng chưa xác minh lại |
| Gemma-2-9B | 🟡 **NEEDS MEASUREMENT** 🔶 | Kiểm license + structured output |
| Llama-3.1-8B | 🔴 **REMOVE** 🔶 | Tiếng Việt yếu hơn Qwen cùng cỡ |
| **500 file audio** | 🔴 **NEEDS MEASUREMENT** | **Đang có 15.** Chênh 33 lần. Kế hoạch phải nói rõ lấy 485 file kia từ đâu |
| **1.000-2.000 cặp synthetic** | 🟡 **MODIFY** | Với TemplateParser thì hợp lý và làm được. Với Curator thì synthetic **không thay được** nhiễu ASR thật |
| Teacher distillation | 🟡 **MODIFY** | Cơ chế đúng, nhưng **thiếu cổng chất lượng** và **chưa kiểm pháp lý** (§12.5) |

---

# 14. Khuyến nghị cuối

**Fine-tune đầu tiên: KHÔNG fine-tune LLM nào cả.**

1. **P0-a — Kỹ thuật dữ liệu, không phải ML.** Thêm cột nguồn gốc (`cleaned_by`,
   `value_ai_goc`, log truy vấn). Đây là việc **cấp bách nhất**: mỗi ngày chạy production mà
   thiếu nó là mất vĩnh viễn dữ liệu huấn luyện đang được sinh ra.

2. **P0-b — TemplateParser → encoder classifier (KHÔNG phải LLM 7B).** Dữ liệu đủ ngay,
   train vài phút trên Mac, đánh giá tất định, rủi ro thấp nhất. Xem §17.

**Thứ hai:** Curator — nhưng chỉ **thu thập dữ liệu**, chưa train, tới khi có ≥1k cặp có nguồn
gốc rõ.

**Chưa fine-tune:** FactExtractor (thiếu 20 lần dữ liệu), Analyst, ConclusionConsolidator,
Highlighter, FieldMapper.

**Không bao giờ dùng LLM:** `PlaceholderScanner`, `MinutesFieldResolver`, Tier-1
`QuantitativeValidator`, `_kiem_tra_verbatim` — đang là Python thuần và **đó là lý do chúng
không thể bịa**. Đưa LLM vào là phá đúng tính chất bảo vệ hệ thống.

**Không fine-tune sớm:** Critic / QualitativeCritic — train judge bằng nhãn do chính nó sinh
là giám sát vòng tròn (§22).

---

## §17 — TemplateParser (review riêng)

`_suy_ten_tu_hit` thực chất là **ba task phân loại độc lập** trên chuỗi ngắn:

| Task | Loại | Có cần LLM? |
|---|---|---|
| `is_placeholder` | nhị phân | ❌ encoder đủ |
| `field_key` + `label` | sinh chuỗi ngắn | 🟡 phần lớn suy được từ `context_truoc` bằng luật |
| `field_type` | 4 lớp | ❌ |
| `vai_goi_y` | 10 lớp (tập đóng) | ❌ |

⇒ **Đang dùng LLM sinh cho việc mà classifier làm được.** Chỉ `field_key`/`label` là sinh
thật, và ngay cả nó cũng phần lớn là chuẩn hoá `context_truoc` (`"Tên công ty:"` →
`ten_cong_ty`) — đã có `chuan_hoa_field_key` làm được.

## §18 — QueryRewriter (review riêng)

Không có `query_log` ⇒ **không đo được**. Trước khi bàn model: log
`(câu gốc, câu viết lại, Recall@K, người dùng có bấm citation)`. Rất có thể phần lớn truy vấn
**không cần viết lại** (không có đại từ tham chiếu) — một luật phát hiện "câu có tự đứng được
không" sẽ cắt phần lớn lượt gọi mà không cần model nào.

## §19 — Curator (review riêng)

Giá trị cao nhất, **chặn bởi dữ liệu**. Ràng buộc cứng: **không được sửa hỏng số, tên riêng,
ngày, tiền**. Hệ thống đã có `revert_suspicious_spans` làm hàng rào Python — giữ nguyên bất kể
model nào phía trong. Metric bắt buộc: **tỉ lệ hỏng số** (không phải WER trung bình — WER tốt
lên mà hỏng một chữ số trong hợp đồng là thất bại).

## §20 — FactExtractor (review riêng)

**Ứng viên distill tốt nhất về mặt kỹ thuật**: schema chặt, taxonomy 5 lớp hẹp, **có validator
tất định** để lọc mẫu bịa tự động. Chỉ thiếu đúng một thứ: **dữ liệu** (106/~2000).

## §21 — Analyst

Cần long-context + tổng hợp xuyên block. Model 3B fine-tune gần như chắc chắn kém hơn API
hiện tại. **Không làm.**

## §22 — Critic

🔴 Train judge bằng nhãn do chính judge sinh = **giám sát vòng tròn**, khuếch đại thiên lệch
sẵn có mà không hề lộ ra trong metric. Giữ API hoặc chuyển sang validator luật.

## §23 — Chia sẻ model đa agent

Khi tới bước LLM: **một base + nhiều LoRA adapter**.

| | Ưu | Nhược |
|---|---|---|
| 1 adapter/agent | Cô lập, dễ rollback từng cái | Nhiều artifact, phải quản version |
| 1 adapter đa task | Ít artifact, có thể học chuyển giao | Sửa 1 agent phải train lại tất cả; hồi quy lan chéo |

**Khuyến nghị: adapter riêng cho từng agent.** Ở quy mô này, khả năng rollback độc lập đáng
giá hơn việc tiết kiệm dung lượng.

## §24 — Tham số huấn luyện

🔶 **Chỉ là KHOẢNG KHỞI ĐẦU, chưa đo.** Không được coi là giá trị đã biết.

- Encoder classifier: LR 2e-5…5e-5, 3-5 epoch, batch 16-32, early stopping theo macro-F1 val.
- LoRA 3B: rank 8-32, alpha 2×rank, target `q/k/v/o_proj` (+ MLP nếu chưa đủ), LR 1e-4…2e-4,
  1-3 epoch, ctx 2-4k.

Điều chỉnh theo **đường val**, không theo train loss.
