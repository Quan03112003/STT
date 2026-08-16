# 📊 KẾ HOẠCH TRIỂN KHAI ACCURACY, METRICS, LOGGING & TRACING

Tài liệu này phân tích **code hiện tại của dự án** và xác định cách
triển khai nhiệm vụ **Accuracy, Metrics, Logging và Tracing** theo đúng
pipeline đang tồn tại.

> **Phạm vi:** tài liệu này chưa thay đổi business logic. Mục tiêu trước
> mắt là xác định **đo cái gì, đo ở đâu, file nào cần thêm, file nào cần
> instrument và evidence cuối cùng cần thu được** trước khi bắt đầu từng
> checkpoint.

------------------------------------------------------------------------

## 🎯 1. Mục tiêu nhiệm vụ

Phần triển khai cần trả lời được 4 nhóm câu hỏi:

### **1.1. Accuracy / AI Evaluation**

-   **STT thô chính xác đến đâu?**
-   **Curator có thực sự cải thiện transcript hay làm xấu đi?**
-   **Curator có phá cấu trúc segment hoặc bịa thuật ngữ không?**
-   **Fact Extractor có trích đúng fact từ transcript không?**
-   **Analyst tạo summary có evidence đúng không?**
-   **Critic có phát hiện đúng các claim không được hỗ trợ không?**
-   **Highlighter có chọn đoạn độc lập và nằm trong budget không?**
-   **Query Rewriter có biến follow-up thành query độc lập không?**
-   **RAG retrieval có tìm đúng facts không?**
-   **ChatRAG có trả lời đúng facts và không hallucinate không?**

### **1.2. Metrics**

-   API mất bao lâu?
-   Audio pipeline mất bao lâu?
-   STT mất bao lâu?
-   Diarization mất bao lâu?
-   Curator / Analyst / Critic / Fact Extractor / Highlighter mất bao
    lâu?
-   Retrieval mất bao lâu?
-   Generation mất bao lâu?
-   Tỷ lệ lỗi của từng bước là bao nhiêu?
-   Bao nhiêu fact được retrieval?
-   LLM dùng bao nhiêu token nếu provider trả usage?

### **1.3. Logging**

-   Job nào đang chạy?
-   Job lỗi ở bước nào?
-   Agent nào lỗi?
-   Query nào retrieval không ra fact?
-   Evaluation case nào fail?
-   Có thể nối log của API, RQ worker và AI pipeline với nhau hay không?

### **1.4. Tracing**

Một request/job phải có thể nhìn thành waterfall:

``` text
API
 ↓
RQ
 ↓
STT + Diarization
 ↓
Curator
 ├── Analyst → Critic → Highlighter
 └── Fact Extractor
 ↓
Database
 ↓
RAG
 ↓
Query Rewriter
 ↓
Retrieval
 ↓
ChatRAG
```

------------------------------------------------------------------------

## 🏗 2. Kiến trúc hiện tại đọc từ source code

Source hiện tại đã có hai pipeline AI chính.

### **2.1. Pipeline xử lý audio / transcript**

Code hiện tại có:

``` text
Audio file
    ↓
STT
    +
Diarization
    ↓
TranscriptSegment
    │
    ├── text_raw
    └── text_cleaned
    ↓
Curator
    │
    ├───────────────┐
    ▼               ▼
 Analyst       Fact Extractor
    ↓
 Critic
    ↓
Highlighter
```

Các file quan trọng:

  ------------------------------------------------------------------------------
  **File hiện tại**                          **Vai trò**
  ------------------------------------------ -----------------------------------
  `src/services/audio_pipeline_service.py`   Điều phối xử lý audio job và ghi
                                             kết quả DB

  `src/services/transcription.py`            STT

  `src/services/diarize_stt.py`              Chạy STT + diarization và align
                                             speaker

  `src/agents/meeting_graph.py`              Graph Curator →
                                             Analyst/Critic/Highlighter và Fact
                                             Extractor

  `src/agents/nodes/curator.py`              Làm sạch `text_raw` thành
                                             `text_cleaned`

  `src/agents/nodes/analyst.py`              Sinh summary + evidence

  `src/agents/nodes/critic.py`               Kiểm chứng evidence/claim

  `src/agents/nodes/highlighter.py`          Chọn highlight

  `src/agents/nodes/fact_extractor.py`       Trích facts từ transcript

  `src/db/models/audio.py`                   `AudioJob`, `TranscriptSegment`,
                                             `AudioHighlight`
  ------------------------------------------------------------------------------

------------------------------------------------------------------------

### **2.2. Dữ liệu STT đã phù hợp để evaluation**

Model hiện tại có:

``` python
text_raw
text_cleaned
```

Trong `TranscriptSegment`:

``` text
text_raw
    = output PhoWhisper / STT

text_cleaned
    = output sau bước Curator
```

Điều này rất phù hợp với yêu cầu đánh giá:

``` text
Ground Truth
    │
    ├──── text_raw ───────→ WER_RAW / CER_RAW
    │
    └──── text_cleaned ───→ WER_CLEANED / CER_CLEANED
```

Từ đó đo được:

``` text
Curator Improvement
=
WER_RAW - WER_CLEANED
```

------------------------------------------------------------------------

### **2.3. Curator hiện tại đã có guard chống hallucination**

`src/agents/nodes/curator.py` hiện đã có các ràng buộc:

-   Số segment đầu ra phải bằng đầu vào
-   Giữ nguyên segment ID
-   Không thay đổi timestamp
-   Không gộp segment
-   Không tách segment
-   Không thêm/bớt nội dung
-   Có glossary
-   Có danh sách tech terms
-   Có `guard_invented_terms()`
-   Có `revert_suspicious_spans()`
-   Có fallback về `text_raw`

Vì vậy Curator không chỉ cần đo WER.

Các metric nên có:

``` text
WER Raw
WER Cleaned
CER Raw
CER Cleaned

Segment Count Integrity
Segment ID Integrity
Timestamp Integrity

Invented Term Rate
Glossary Correction Accuracy
WER Improvement
```

------------------------------------------------------------------------

## 🧠 3. Pipeline Agent hiện tại

`src/agents/meeting_graph.py` hiện chạy:

``` text
                Curator
                   │
          ┌────────┴────────┐
          ▼                 ▼
       Analyst        Fact Extractor
          │
          ▼
        Critic
          │
          ▼
      Highlighter
```

Đây là điểm quan trọng khi thiết kế trace.

Không nên trace sai thành:

``` text
Curator
 ↓
Analyst
 ↓
Critic
 ↓
Highlighter
 ↓
Fact Extractor
```

vì source hiện tại cho thấy **Fact Extractor tách nhánh sau Curator**.

------------------------------------------------------------------------

## 🧹 4. Đánh giá Curator

### **4.1. Input / Output**

``` text
Input:
Segment.text_raw

Output:
Segment.text_cleaned
```

### **4.2. Accuracy Metrics**

#### **WER**

``` text
WER_RAW
=
WER(Ground Truth, text_raw)
```

``` text
WER_CLEANED
=
WER(Ground Truth, text_cleaned)
```

#### **CER**

``` text
CER_RAW
=
CER(Ground Truth, text_raw)
```

``` text
CER_CLEANED
=
CER(Ground Truth, text_cleaned)
```

#### **Improvement**

``` text
WER Improvement
=
WER_RAW - WER_CLEANED
```

Ví dụ:

``` text
WER Raw       = 14.2%
WER Cleaned   = 8.7%

Improvement   = 5.5 percentage points
```

------------------------------------------------------------------------

### **4.3. Structural Integrity**

Do Curator có ràng buộc 1-1 segment, cần đo tự động:

``` text
Input Segment Count
Output Segment Count

ID Changed Count
Timestamp Changed Count
Missing Segment Count
Added Segment Count
```

Mục tiêu:

``` text
Segment Count Integrity = 100%
Segment ID Integrity    = 100%
Timestamp Integrity     = 100%
```

------------------------------------------------------------------------

### **4.4. Anti-Hallucination**

Source hiện tại có:

``` python
guard_invented_terms()
```

và:

``` python
revert_suspicious_spans()
```

Do đó cần log/evaluate:

``` text
Invented Terms Detected
Invented Terms Reverted
Invented Term Rate
```

Có thể bổ sung dataset chứa:

-   Tên công nghệ đúng trong glossary
-   Thuật ngữ phổ biến
-   Tên riêng lạ không có glossary

để kiểm tra 3 tầng Curator.

------------------------------------------------------------------------

## 🎙 5. Đánh giá STT

### **5.1. Ground Truth**

Cần chuẩn bị audio thật và transcript gõ tay.

Cấu trúc đề xuất:

``` text
data/
└── evaluation/
    └── stt/
        ├── audio/
        │   ├── stt_001.mp3
        │   └── stt_002.mp3
        │
        └── ground_truth/
            ├── stt_001.txt
            └── stt_002.txt
```

> **Ground Truth phải do người nghe và kiểm tra. Không lấy output của
> model khác làm ground truth chính thức.**

------------------------------------------------------------------------

### **5.2. Metric**

Các metric bắt buộc:

-   **WER**
-   **CER**

Output mong muốn:

``` json
{
  "case_id": "stt_001",
  "wer_raw": 0.142,
  "cer_raw": 0.061,
  "wer_cleaned": 0.087,
  "cer_cleaned": 0.039,
  "wer_improvement": 0.055
}
```

------------------------------------------------------------------------

## 🗣 6. Đánh giá Diarization

Source hiện tại có `src/services/diarize_stt.py` và kết quả chứa:

``` text
speaker
text
start
duration
```

Đồng thời `DiarizeSTTResult` đã lưu:

``` text
audio_duration_s
diarize_s
stt_s
wall_s
mode
parallel
```

### **6.1. Quality Metric**

Nếu có speaker ground truth:

-   **DER --- Diarization Error Rate**

Dataset cần có:

``` text
audio
+
speaker timeline ground truth
```

Ví dụ:

``` text
00:00 - 00:07 SPEAKER_01
00:07 - 00:14 SPEAKER_02
00:14 - 00:21 SPEAKER_01
```

------------------------------------------------------------------------

### **6.2. Runtime Metrics có thể lấy ngay**

Source đã cung cấp thời gian:

``` text
diarize_s
stt_s
wall_s
```

Vì vậy checkpoint Metrics sau này có thể tận dụng trực tiếp thay vì đo
lại từ đầu.

------------------------------------------------------------------------

## 📋 7. Đánh giá Analyst

Analyst hiện tạo:

``` text
Summary
├── overview
├── block_topics
└── items
      └── evidence
```

Source hiện tại đã yêu cầu evidence chứa segment ID và quote.

### **7.1. Metric đề xuất**

``` text
Evidence Segment Validity
Evidence Quote Match Rate
Unsupported Summary Item Rate
Summary Completeness
Summary Faithfulness
```

------------------------------------------------------------------------

### **7.2. Structural Accuracy**

Có thể kiểm bằng Python:

``` text
Evidence Segment Validity
=
valid_segment_ids / total_evidence
```

``` text
Evidence Quote Match Rate
=
quotes_found_in_segment / total_quotes
```

Hai metric này không cần LLM judge.

------------------------------------------------------------------------

### **7.3. Semantic Accuracy**

Các claim còn lại cần đánh giá:

``` text
Supported
Partial
Unsupported
```

Có thể tận dụng logic Critic hiện tại để tạo evaluation evidence.

------------------------------------------------------------------------

## 🛡 8. Đánh giá Critic

Source hiện tại cho thấy Critic có **3 tầng**:

``` text
Tier 1
segment_id có tồn tại?

Tier 2
quote có nằm trong text_cleaned?

Tier 3
đoạn gốc có thật sự hỗ trợ claim?
```

### **8.1. Metric cần đo**

Tạo bộ test có nhãn:

``` text
supported
partial
unsupported
```

Sau đó tính:

``` text
Critic Accuracy
Critic Precision
Critic Recall
Critic F1
```

Nếu dataset nhỏ, tối thiểu cần:

``` text
Critic Verdict Accuracy
```

------------------------------------------------------------------------

### **8.2. Failure Matrix**

Nên lưu:

  **Expected**   **Predicted**   **Result**
  -------------- --------------- --------------
  supported      supported       PASS
  unsupported    supported       FALSE ACCEPT
  supported      unsupported     FALSE REJECT
  partial        partial         PASS

------------------------------------------------------------------------

## 🧾 9. Đánh giá Fact Extractor

`src/agents/nodes/fact_extractor.py` hiện đã có:

-   `ExtractedFact`
-   Evidence
-   `validate_fact_evidence()`
-   `FactValidator`
-   Deduplication
-   Confidence / review logic

### **9.1. Accuracy**

Cần golden dataset:

``` json
{
  "transcript_id": "fact_001",
  "expected_facts": [
    {
      "type": "decision",
      "content": "Chọn PostgreSQL làm cơ sở dữ liệu",
      "segment_ids": ["S12"]
    }
  ]
}
```

Đo:

-   **Precision**
-   **Recall**
-   **F1**

------------------------------------------------------------------------

### **9.2. Evidence Accuracy**

Ngoài fact content cần đo:

``` text
Evidence Segment Accuracy
Evidence Quote Accuracy
```

------------------------------------------------------------------------

### **9.3. Anti-Hallucination**

Fact được sinh ra nhưng không có evidence hợp lệ:

``` text
Hallucinated Fact
```

Metric:

``` text
Fact Hallucination Rate
=
unsupported facts / generated facts
```

------------------------------------------------------------------------

## ✂️ 10. Đánh giá Highlighter

Highlighter hiện chạy sau Critic.

Output:

``` text
start_ms
end_ms
label
importance
segment_ids
```

### **10.1. Structural Metrics**

Có thể kiểm tự động:

``` text
Valid Segment IDs
Valid Timestamp Range
Non-empty Highlight
Budget Compliance
```

------------------------------------------------------------------------

### **10.2. Semantic Independence**

Một highlight tốt phải có thể hiểu tương đối độc lập.

Metric này có thể dùng:

-   Human evaluation
-   LLM-as-a-Judge

Score đề xuất:

``` text
1 = không hiểu độc lập
2 = thiếu nhiều context
3 = hiểu được một phần
4 = khá độc lập
5 = hoàn toàn độc lập
```

------------------------------------------------------------------------

## 🔎 11. Kiến trúc RAG hiện tại

Source hiện tại cho thấy RAG không còn là naïve vector-only retrieval.

`src/services/retrieval.py` mô tả:

``` text
Vector Search
     +
Full-text Search
     ↓
RRF Fusion
```

Ngoài ra retrieval còn có:

-   ACL filtering
-   `needs_review = False`
-   fallback LIKE search

Vì vậy **baseline hiện tại của source không nên được gọi là naïve RAG**.

Nếu cần evidence "baseline → improved", phải:

1.  Tạo một baseline riêng
2.  Giữ retrieval hiện tại làm improved candidate

Ví dụ:

``` text
Baseline V1
Vector Search Only

        VS

Improved V2
Vector Search
+
Full-text Search
+
RRF
```

------------------------------------------------------------------------

## 🔁 12. Query Rewriter Evaluation

`src/agents/nodes/query_rewriter.py` có nhiệm vụ biến follow-up thành
query độc lập.

Ví dụ:

``` text
History:
"Nhóm chọn PostgreSQL làm database."

Question:
"Vậy ai phụ trách cái đó?"
```

Expected rewrite:

``` text
"Ai phụ trách PostgreSQL/database của dự án?"
```

### **12.1. Dataset**

Cần hai loại case:

``` text
Standalone Query
Follow-up Query
```

------------------------------------------------------------------------

### **12.2. Metrics**

Có thể đo:

``` text
Standalone Preservation Rate
Follow-up Resolution Accuracy
Pronoun Resolution Accuracy
Entity Preservation Accuracy
```

Và một metric tổng:

``` text
Independent Query Accuracy
```

------------------------------------------------------------------------

## 📚 13. Retrieval Evaluation

### **13.1. Golden Dataset**

Tạo:

``` text
data/evaluation/rag/rag_golden.json
```

Ví dụ:

``` json
[
  {
    "id": "rag_001",
    "question": "Ai phụ trách backend?",
    "relevant_fact_ids": ["fact_91"],
    "expected_answer": "Người A"
  }
]
```

------------------------------------------------------------------------

### **13.2. Retrieval Metrics**

Cần implement:

-   **Recall@K**
-   **Precision@K**
-   **Hit Rate@K**
-   **MRR**

------------------------------------------------------------------------

### **13.3. Recall@K**

``` text
Relevant:
F1
F7

Retrieved Top 5:
F1
F3
F7
F12
F21

Recall@5
=
2 / 2
=
1.0
```

------------------------------------------------------------------------

### **13.4. Precision@K**

``` text
Precision@5
=
2 / 5
=
0.4
```

------------------------------------------------------------------------

### **13.5. Hit Rate@K**

``` text
Có relevant fact trong Top K
→ hit = 1
```

------------------------------------------------------------------------

### **13.6. MRR**

Nếu relevant fact đầu tiên ở rank 2:

``` text
RR = 1 / 2 = 0.5
```

MRR là trung bình RR toàn dataset.

------------------------------------------------------------------------

## 💬 14. ChatRAG Evaluation

`src/agents/nodes/rag_answer.py` hiện có prompt rất rõ:

``` text
Chỉ dùng các FACT dưới đây.
Không bịa.
Không dùng kiến thức ngoài danh sách.
Mỗi khẳng định phải kèm mã [F1], [F2], ...
```

Do đó evaluation phải bám đúng contract này.

### **14.1. Faithfulness**

Đo:

> Answer có được support bởi retrieved facts hay không?

------------------------------------------------------------------------

### **14.2. Citation Accuracy**

Do prompt yêu cầu `[F1]`, `[F2]`:

``` text
Citation Precision
Citation Recall
Invalid Citation Count
Uncited Claim Count
```

Ví dụ:

``` text
Claim A [F1] → F1 support → PASS
Claim B [F3] → F3 không support → FAIL
Claim C      → không citation → FAIL
```

------------------------------------------------------------------------

### **14.3. Answer Correctness**

So với:

``` text
expected_answer
```

trong golden dataset.

------------------------------------------------------------------------

### **14.4. Answer Relevance**

Đánh giá answer có thực sự trả lời question hay không.

------------------------------------------------------------------------

### **14.5. Hallucination Rate**

``` text
Hallucination Rate
=
unsupported claims / total claims
```

------------------------------------------------------------------------

## 📊 15. Evaluation Architecture cần bổ sung

Đề xuất thêm:

``` text
src/
├── evaluation/
│   ├── __init__.py
│   ├── common.py
│   ├── stt_evaluator.py
│   ├── curator_evaluator.py
│   ├── diarization_evaluator.py
│   ├── analyst_evaluator.py
│   ├── critic_evaluator.py
│   ├── fact_evaluator.py
│   ├── highlighter_evaluator.py
│   ├── query_rewriter_evaluator.py
│   ├── rag_metrics.py
│   ├── rag_evaluator.py
│   └── report.py
```

Dữ liệu:

``` text
data/
└── evaluation/
    ├── stt/
    ├── curator/
    ├── critic/
    ├── facts/
    ├── highlighter/
    └── rag/
```

Output:

``` text
eval/
├── stt_results.json
├── curator_results.json
├── fact_results.json
├── rag_results.json
├── failures.jsonl
└── evaluation_report.md
```

------------------------------------------------------------------------

## 📝 16. Logging hiện tại

Project đã có:

``` text
src/core/logging.py
```

với:

``` python
setup_logging()
get_logger()
```

Format hiện tại:

``` text
timestamp | level | module | message
```

Đây là nền tảng tốt nhưng **chưa đủ cho correlation và evaluation**.

------------------------------------------------------------------------

## 🔧 17. Logging cần nâng cấp

Không cần tạo một logging system hoàn toàn tách biệt.

Nên mở rộng `src/core/logging.py` hoặc tạo module observability dùng
chung.

Các field cần có:

``` text
event
request_id
trace_id
audio_job_id
rq_job_id
meeting_id
evaluation_id
duration_ms
status
```

Ví dụ:

``` json
{
  "timestamp": "2026-08-16T07:20:00+07:00",
  "level": "INFO",
  "event": "rag_retrieval_completed",
  "trace_id": "trace-a82",
  "request_id": "req-b11",
  "duration_ms": 93,
  "top_k": 5,
  "retrieved_count": 5,
  "status": "success"
}
```

------------------------------------------------------------------------

## 🧷 18. Event Naming

### **18.1. Audio**

``` text
audio_job_started
audio_job_completed
audio_job_failed
```

### **18.2. STT**

``` text
stt_started
stt_completed
stt_failed
```

### **18.3. Diarization**

``` text
diarization_started
diarization_completed
diarization_failed
```

### **18.4. Agents**

``` text
curator_started
curator_completed
curator_failed

analyst_started
analyst_completed
analyst_failed

critic_started
critic_completed
critic_failed

fact_extractor_started
fact_extractor_completed
fact_extractor_failed

highlighter_started
highlighter_completed
highlighter_failed
```

### **18.5. RAG**

``` text
query_rewrite_started
query_rewrite_completed

rag_retrieval_started
rag_retrieval_completed
rag_retrieval_empty

rag_generation_started
rag_generation_completed
rag_generation_failed
```

### **18.6. Evaluation**

``` text
evaluation_run_started
evaluation_case_passed
evaluation_case_failed
evaluation_run_completed
```

------------------------------------------------------------------------

## 📈 19. Runtime Metrics cần triển khai

### **19.1. API**

``` text
http_requests_total
http_request_duration_seconds
http_errors_total
```

### **19.2. Audio**

``` text
audio_jobs_total
audio_jobs_failed_total
audio_job_duration_seconds
```

### **19.3. STT**

``` text
stt_duration_seconds
stt_failures_total
stt_segments_total
```

### **19.4. Diarization**

``` text
diarization_duration_seconds
diarization_failures_total
detected_speakers
```

### **19.5. Agent**

``` text
agent_calls_total
agent_failures_total
agent_duration_seconds
```

Label:

``` text
agent=curator
agent=analyst
agent=critic
agent=fact_extractor
agent=highlighter
agent=query_rewriter
agent=chat_rag
```

### **19.6. RAG**

``` text
rag_queries_total
rag_retrieval_duration_seconds
rag_generation_duration_seconds
rag_total_duration_seconds
rag_retrieved_facts
rag_empty_retrieval_total
```

### **19.7. LLM**

Nếu usage có sẵn:

``` text
llm_requests_total
llm_failures_total
llm_duration_seconds
llm_prompt_tokens_total
llm_completion_tokens_total
```

------------------------------------------------------------------------

## 🔍 20. Tracing Architecture

### **20.1. Audio Trace**

``` text
audio_job
│
├── download_audio
│
├── diarize_stt
│   ├── stt
│   └── diarization
│
├── save_transcript
│
├── meeting_pipeline
│   ├── curator
│   │
│   ├── analyst
│   │   ├── critic
│   │   └── highlighter
│   │
│   └── fact_extractor
│
├── save_summary
├── save_facts
└── embedding_facts
```

------------------------------------------------------------------------

### **20.2. RAG Trace**

``` text
rag_request
│
├── query_rewriter
│
├── retrieval
│   ├── embedding
│   ├── vector_search
│   ├── full_text_search
│   └── rrf_fusion
│
├── context_building
└── chat_rag
```

------------------------------------------------------------------------

### **20.3. Evaluation Trace**

``` text
evaluation_run
│
├── case_rag_001
│   ├── rewrite
│   ├── retrieval
│   ├── generation
│   └── scoring
│
├── case_rag_002
└── ...
```

------------------------------------------------------------------------

## 🔗 21. Correlation ID

Cần tối thiểu:

``` text
request_id
trace_id
```

Với background job:

``` text
audio_job_id
rq_job_id
```

Với evaluation:

``` text
evaluation_run_id
evaluation_id
```

Ví dụ:

``` text
evaluation_id = rag_017
trace_id      = trace_8af31
```

Từ report:

``` text
RAG_017 FAILED
       ↓
trace_id
       ↓
retrieval span
       ↓
log
       ↓
root cause
```

------------------------------------------------------------------------

## ❌ 22. Failure Analysis

Mỗi failure không chỉ ghi PASS/FAIL.

Cần lưu:

``` json
{
  "evaluation_id": "rag_017",
  "trace_id": "trace_8af31",
  "component": "retrieval",
  "question": "Ai phụ trách backend?",
  "expected_fact_ids": ["fact_91"],
  "retrieved_fact_ids": ["fact_12", "fact_43"],
  "metric": "recall_at_5",
  "score": 0,
  "failure_type": "retrieval_failure"
}
```

------------------------------------------------------------------------

## 🧩 23. Failure Categories

### **23.1. STT**

``` text
stt_substitution
stt_deletion
stt_insertion
```

### **23.2. Curator**

``` text
curator_no_improvement
curator_regression
curator_invented_term
curator_structure_violation
```

### **23.3. Fact Extractor**

``` text
fact_false_positive
fact_false_negative
fact_wrong_type
fact_invalid_evidence
fact_hallucination
```

### **23.4. RAG**

``` text
rewrite_failure
retrieval_failure
ranking_failure
empty_retrieval
citation_failure
hallucination
incorrect_answer
incomplete_answer
```

------------------------------------------------------------------------

## 🧪 24. Baseline và Improved RAG

Retrieval hiện tại đã là:

``` text
Vector
+
Full-text
+
RRF
```

Do đó baseline nên được tạo riêng:

### **Baseline V1**

``` text
Query
 ↓
Embedding
 ↓
Vector Search Only
 ↓
Top K
 ↓
ChatRAG
```

### **Improved V2**

``` text
Query
 ↓
Query Rewriter
 ↓
Vector Search
   +
Full-text Search
 ↓
RRF
 ↓
Top K
 ↓
ChatRAG
```

Sau đó chạy **cùng một golden dataset**.

------------------------------------------------------------------------

## 📊 25. Before / After Evidence

Ví dụ format report:

  **Metric**                **Baseline V1**   **Improved V2**   **Thay đổi**
  ----------------------- ----------------- ----------------- --------------
  **Recall@5**                         0.71              0.89          +0.18
  **Precision@5**                      0.46              0.72          +0.26
  **MRR**                              0.68              0.86          +0.18
  **Hit Rate@5**                       0.78              0.93          +0.15
  **Faithfulness**                     0.79              0.91          +0.12
  **Citation Accuracy**                0.81              0.95          +0.14

> Các số trên chỉ là **format minh họa**, không phải kết quả hiện tại
> của dự án. Kết quả thật chỉ được ghi sau khi chạy benchmark.

------------------------------------------------------------------------

## 📁 26. Cấu trúc cuối cùng đề xuất

``` text
P-034/
│
├── src/
│   ├── evaluation/
│   │   ├── __init__.py
│   │   ├── common.py
│   │   ├── stt_evaluator.py
│   │   ├── curator_evaluator.py
│   │   ├── diarization_evaluator.py
│   │   ├── analyst_evaluator.py
│   │   ├── critic_evaluator.py
│   │   ├── fact_evaluator.py
│   │   ├── highlighter_evaluator.py
│   │   ├── query_rewriter_evaluator.py
│   │   ├── rag_metrics.py
│   │   ├── rag_evaluator.py
│   │   └── report.py
│   │
│   ├── observability/
│   │   ├── __init__.py
│   │   ├── context.py
│   │   ├── metrics.py
│   │   └── tracing.py
│   │
│   ├── core/
│   │   └── logging.py
│   │
│   └── ... code hiện tại
│
├── data/
│   └── evaluation/
│       ├── stt/
│       ├── curator/
│       ├── critic/
│       ├── facts/
│       ├── highlighter/
│       └── rag/
│
├── eval/
│   ├── results/
│   ├── failures.jsonl
│   └── evaluation_report.md
│
├── scripts/
│   ├── evaluate_stt.py
│   ├── evaluate_curator.py
│   ├── evaluate_facts.py
│   ├── evaluate_rag.py
│   └── evaluate_all.py
│
└── tests/
    └── evaluation/
```

------------------------------------------------------------------------

## 🚦 27. Các Checkpoint triển khai

### **CP1 --- Dựng Evaluation Foundation**

Tạo:

``` text
src/evaluation/
data/evaluation/
eval/
tests/evaluation/
```

Thêm:

``` text
common.py
rag_metrics.py
report.py
```

**CP1 PASS khi:**

-   Import được package evaluation
-   Có schema chung cho evaluation case/result
-   Chưa phá business logic hiện tại

------------------------------------------------------------------------

### **CP2 --- STT + Curator Accuracy**

Triển khai:

``` text
WER
CER
WER Raw
WER Cleaned
CER Raw
CER Cleaned
Improvement
Structural Integrity
Invented Term Rate
```

**CP2 PASS khi:**

-   Có ít nhất 1--2 audio ground truth
-   Script evaluation chạy được
-   Sinh JSON result
-   Có bảng Raw vs Cleaned

------------------------------------------------------------------------

### **CP3 --- Fact / Agent Evaluation**

Triển khai:

``` text
Fact Precision
Fact Recall
Fact F1
Evidence Accuracy
Critic Verdict Accuracy
Highlighter Structural Checks
```

**CP3 PASS khi:**

-   Có golden cases
-   Có PASS/FAIL từng case
-   Có failure type

------------------------------------------------------------------------

### **CP4 --- RAG Evaluation**

Triển khai:

``` text
Recall@K
Precision@K
Hit Rate@K
MRR

Faithfulness
Answer Correctness
Answer Relevance
Citation Accuracy
Hallucination Rate
```

**CP4 PASS khi:**

-   Có `rag_golden.json`
-   Có retrieval benchmark
-   Có generation benchmark
-   Có failure records

------------------------------------------------------------------------

### **CP5 --- Logging**

Nâng cấp logging hiện tại.

Triển khai:

``` text
Structured Log
request_id
trace_id
audio_job_id
rq_job_id
evaluation_id
event
duration
status
```

**CP5 PASS khi:**

Một audio job có thể filter toàn bộ log bằng cùng:

``` text
trace_id
```

------------------------------------------------------------------------

### **CP6 --- Runtime Metrics**

Triển khai:

``` text
API latency
Error rate

STT duration
Diarization duration

Agent duration
Agent failure count

RAG retrieval latency
RAG generation latency
RAG total latency

LLM usage
```

**CP6 PASS khi:**

Có thể xuất được snapshot metric thực tế.

------------------------------------------------------------------------

### **CP7 --- Tracing**

Instrument:

``` text
Audio Pipeline
Agent Pipeline
RAG Pipeline
```

**CP7 PASS khi:**

Một trace hiển thị được waterfall của từng bước.

------------------------------------------------------------------------

### **CP8 --- Failure Analysis**

Liên kết:

``` text
evaluation_id
+
trace_id
+
logs
+
metrics
```

**CP8 PASS khi:**

Một case fail có thể truy ngược được nguyên nhân.

------------------------------------------------------------------------

### **CP9 --- Baseline vs Improved**

Chạy:

``` text
baseline_v1
vs
improved_v2
```

trên cùng golden dataset.

**CP9 PASS khi:**

Có bảng:

``` text
Before
vs
After
```

với metric thật.

------------------------------------------------------------------------

### **CP10 --- Final Evidence**

Sinh:

``` text
eval/evaluation_report.md
```

Report cuối cần có:

-   Dataset version
-   Số evaluation cases
-   STT WER/CER
-   Curator Raw vs Cleaned
-   Fact Precision/Recall/F1
-   Retrieval Recall@K
-   Precision@K
-   MRR
-   Hit Rate@K
-   Faithfulness
-   Citation Accuracy
-   Failure count
-   Failure categories
-   Runtime metrics
-   Trace evidence
-   Baseline vs Improved

------------------------------------------------------------------------

## 📋 28. Mapping yêu cầu → code hiện tại → checkpoint

  **Yêu cầu**                  **Code hiện tại**                                  **Checkpoint**
  ---------------------------- -------------------------------------------------- ----------------
  STT WER/CER                  `transcription.py`, `TranscriptSegment.text_raw`   CP2
  Curator improvement          `curator.py`, `text_cleaned`                       CP2
  Curator anti-hallucination   `guard_invented_terms()`                           CP2
  Diarization                  `diarize_stt.py`                                   CP2/CP6
  Analyst evidence             `analyst.py`                                       CP3
  Critic accuracy              `critic.py`                                        CP3
  Fact accuracy                `fact_extractor.py`                                CP3
  Highlighter                  `highlighter.py`                                   CP3
  Query rewrite                `query_rewriter.py`                                CP4
  Retrieval quality            `retrieval.py`                                     CP4
  ChatRAG faithfulness         `rag_answer.py`                                    CP4
  Logging                      `core/logging.py`                                  CP5
  Runtime metrics              pipeline/services                                  CP6
  Trace                        API → RQ → pipeline → RAG                          CP7
  Failure analysis             evaluation + trace                                 CP8
  Before/After                 vector baseline vs hybrid/RRF                      CP9

------------------------------------------------------------------------

## ⚠️ 29. Những điểm cần lưu ý trước khi code

### **29.1. Không tạo lại Logging từ đầu**

Project đã có:

``` text
src/core/logging.py
```

Nên **mở rộng** hoặc bọc nó bằng observability context.

------------------------------------------------------------------------

### **29.2. Không thay đổi business logic khi thêm observability**

Ví dụ:

``` text
STT hiện tại
```

không được viết lại chỉ để đo latency.

Chỉ thêm:

``` text
start timer
trace span
metric
log
```

xung quanh logic hiện có.

------------------------------------------------------------------------

### **29.3. Không gọi retrieval hiện tại là naïve RAG**

Source đã có:

``` text
vector
+
full-text
+
RRF
```

Nên nếu cần baseline, phải tạo **vector-only baseline** riêng.

------------------------------------------------------------------------

### **29.4. Không ghi số evaluation giả vào report**

Các số như:

``` text
Recall@5 = 0.89
WER = 7.8%
```

chỉ được ghi sau khi benchmark chạy thật.

------------------------------------------------------------------------

### **29.5. Evaluation và Runtime Monitoring là hai việc khác nhau**

``` text
Evaluation
=
AI có đúng không?

Observability
=
Hệ thống đang chạy thế nào?
```

Không trộn:

``` text
WER
```

với:

``` text
STT latency
```

thành cùng một loại metric.

------------------------------------------------------------------------

## ✅ 30. Definition of Done

### **Accuracy**

-   [ ] Có STT Ground Truth
-   [ ] Có **WER Raw**
-   [ ] Có **CER Raw**
-   [ ] Có **WER Cleaned**
-   [ ] Có **CER Cleaned**
-   [ ] Có Curator Improvement
-   [ ] Có Curator Structural Integrity
-   [ ] Có Fact Precision
-   [ ] Có Fact Recall
-   [ ] Có Fact F1
-   [ ] Có Critic Accuracy
-   [ ] Có Query Rewriter evaluation
-   [ ] Có Recall@K
-   [ ] Có Precision@K
-   [ ] Có Hit Rate@K
-   [ ] Có MRR
-   [ ] Có Faithfulness
-   [ ] Có Citation Accuracy
-   [ ] Có Hallucination Rate

### **Metrics**

-   [ ] Có API latency
-   [ ] Có error count/rate
-   [ ] Có STT duration
-   [ ] Có diarization duration
-   [ ] Có agent duration
-   [ ] Có retrieval duration
-   [ ] Có generation duration
-   [ ] Có total RAG duration
-   [ ] Có LLM usage nếu provider hỗ trợ

### **Logging**

-   [ ] Có structured event
-   [ ] Có `request_id`
-   [ ] Có `trace_id`
-   [ ] Có `audio_job_id`
-   [ ] Có `rq_job_id`
-   [ ] Có `evaluation_id`
-   [ ] Có failure event
-   [ ] Không log secret
-   [ ] Không log dữ liệu nhạy cảm không cần thiết

### **Tracing**

-   [ ] Có Audio trace
-   [ ] Có STT span
-   [ ] Có Diarization span
-   [ ] Có Curator span
-   [ ] Có Analyst span
-   [ ] Có Critic span
-   [ ] Có Fact Extractor span
-   [ ] Có Highlighter span
-   [ ] Có Query Rewriter span
-   [ ] Có Retrieval span
-   [ ] Có ChatRAG span

### **Evaluation Evidence**

-   [ ] Có golden dataset
-   [ ] Có version dataset
-   [ ] Có result JSON
-   [ ] Có failure JSONL
-   [ ] Có report Markdown
-   [ ] Có baseline
-   [ ] Có improved version
-   [ ] Có Before / After
-   [ ] Có failure → trace → log → root cause

------------------------------------------------------------------------

## 🔄 31. Luồng hoàn chỉnh sau khi triển khai

``` text
                         PRODUCTION

User
 │
 ▼
API
 │
 ├────────────── LOG
 ├────────────── METRIC
 └────────────── TRACE
                  │
                  ▼
               RQ Job
                  │
        ┌─────────┴─────────┐
        ▼                   ▼
       STT             Diarization
        │                   │
        └─────────┬─────────┘
                  ▼
              Transcript
                  │
                  ▼
               Curator
                  │
          ┌───────┴────────┐
          ▼                ▼
       Analyst       Fact Extractor
          │
          ▼
        Critic
          │
          ▼
      Highlighter


                         RAG

Question
   │
   ▼
Query Rewriter
   │
   ▼
Retrieval
   │
   ├── Vector
   ├── Full-text
   └── RRF
   │
   ▼
Facts
   │
   ▼
ChatRAG
   │
   ▼
Answer


                    OFFLINE EVALUATION

Golden Dataset
      │
      ▼
Evaluation Runner
      │
      ├── STT Evaluation
      ├── Curator Evaluation
      ├── Agent Evaluation
      ├── Fact Evaluation
      └── RAG Evaluation
                │
                ▼
          Evaluation Result
                │
                ▼
          Failure Analysis
                │
                ▼
              Trace
                │
                ▼
               Log
                │
                ▼
            Root Cause
                │
                ▼
           Improvement
                │
                ▼
          Re-evaluation
```

------------------------------------------------------------------------

## 🏁 32. Kết luận

Code hiện tại đã có nền tảng khá thuận lợi để hoàn thành nhiệm vụ:

-   `TranscriptSegment` đã tách **`text_raw` / `text_cleaned`**
-   Curator đã có **guard chống invented terms**
-   Analyst đã có **evidence**
-   Critic đã có **3 tầng kiểm chứng**
-   Fact Extractor đã có **evidence validation + validator**
-   RAG answer đã có contract **chỉ dùng FACT + citation `[F#]`**
-   Retrieval hiện tại đã có **Vector + Full-text + RRF**
-   `diarize_stt.py` đã có các giá trị thời gian xử lý
-   Project đã có **logging module cơ bản**

Do đó không cần viết lại pipeline.

Chiến lược triển khai là:

``` text
GIỮ NGUYÊN BUSINESS LOGIC
          ↓
THÊM EVALUATION
          ↓
THÊM STRUCTURED LOGGING
          ↓
THÊM METRICS
          ↓
THÊM TRACING
          ↓
LIÊN KẾT FAILURE VỚI TRACE
          ↓
CHẠY BASELINE
          ↓
CẢI TIẾN
          ↓
RE-EVALUATE
          ↓
SINH EVIDENCE
```

Thứ tự checkpoint chính thức:

``` text
CP1  Evaluation Foundation
 ↓
CP2  STT + Curator Accuracy
 ↓
CP3  Fact + Agent Evaluation
 ↓
CP4  RAG Evaluation
 ↓
CP5  Logging
 ↓
CP6  Runtime Metrics
 ↓
CP7  Tracing
 ↓
CP8  Failure Analysis
 ↓
CP9  Baseline vs Improved
 ↓
CP10 Final Evaluation Report
```

Sau tài liệu phân tích này, bước code đầu tiên nên bắt đầu từ **CP1 ---
Evaluation Foundation**, sau đó mới triển khai **CP2 --- STT + Curator
Accuracy**.
