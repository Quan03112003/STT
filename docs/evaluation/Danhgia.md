# 📊 OBSERVABILITY & AI EVALUATION ARCHITECTURE

Tài liệu này mô tả kiến trúc đo lường chất lượng cho **dự án**, tập trung vào 4 thành phần chính:

1. **Accuracy / AI Evaluation**
2. **Metrics**
3. **Logging**
4. **Tracing**

Mục tiêu là giúp hệ thống không chỉ **chạy được**, mà còn có thể **đo được chất lượng AI**, **theo dõi hiệu năng**, **truy vết lỗi**, **phân tích failure case** và **chứng minh quá trình cải tiến bằng số liệu**.

---

## 🎯 1. Mục tiêu

### **1.1. Mục tiêu tổng quát**

Thiết kế phần đo lường nhằm trả lời được các câu hỏi sau:

- **AI đang chính xác đến đâu?**
- **RAG retrieval có tìm đúng dữ liệu không?**
- **Câu trả lời sinh ra có bám sát context không?**
- **API hoặc pipeline đang chậm ở bước nào?**
- **Job nào bị lỗi?**
- **Một request đã đi qua những bước nào?**
- **Failure xảy ra do retrieval, ranking hay generation?**
- **Phiên bản mới có thực sự tốt hơn phiên bản cũ không?**

---

### **1.2. Yêu cầu về RAG chất lượng cao**

> **Mục tiêu:** Khi cần truy xuất tri thức, hệ thống phải vượt mức naïve RAG, có đo lường và có cải tiến chất lượng retrieval.

Hệ thống cần chứng minh:

- **Có naïve RAG baseline**
- **Có golden dataset / benchmark**
- **Có retrieval metrics**
- **Có evaluation pipeline**
- **Có phương pháp cải tiến retrieval**
- **Có kết quả Before / After**
- **Có bằng chứng định lượng rằng phiên bản improved tốt hơn baseline**

Các metric chính:

- **Recall@K**
- **Precision@K**
- **Hit Rate@K**
- **MRR**
- **Retrieval Latency**
- **Faithfulness**
- **Answer Relevance**
- **Correctness**

---

### **1.3. Yêu cầu về Evaluation & Optimization**

> **Mục tiêu:** Có eval pipeline / benchmark, tiêu chí đánh giá, kết quả đo và chuyển failure case thành hành động cải tiến.

Hệ thống cần có:

- **Evaluation Pipeline**
- **Benchmark Dataset**
- **Evaluation Criteria**
- **Kết quả đo có thể tái lập**
- **Failure Analysis**
- **Root Cause Analysis**
- **Improvement Action**
- **Re-evaluation**

Luồng chuẩn:

```text
Evaluation
    ↓
Failure
    ↓
Trace
    ↓
Log
    ↓
Root Cause
    ↓
Improvement
    ↓
Re-evaluation
```

---

## 🧩 2. Bốn thành phần chính

| **Thành phần** | **Mục đích** | **Ví dụ** |
|---|---|---|
| **Accuracy / Evaluation** | Đo AI làm đúng đến đâu | WER, CER, DER, F1, Recall@K |
| **Metrics** | Đo hệ thống chạy nhanh/chậm/lỗi bao nhiêu | latency, error rate, token usage |
| **Logging** | Ghi lại chuyện gì đã xảy ra | STT failed, job completed, retrieval empty |
| **Tracing** | Theo dõi request/job đi qua các bước nào | API → RQ → STT → RAG → LLM |

Luồng điều tra:

```text
Metric bất thường
        ↓
      Trace
        ↓
Span gây lỗi / chậm
        ↓
       Log
        ↓
   Root Cause
        ↓
   Improvement
```

---

## 🏗 3. Kiến trúc tổng thể

```text
                         ┌─────────────────────┐
                         │      Frontend       │
                         └──────────┬──────────┘
                                    │
                                    ▼
                         ┌─────────────────────┐
                         │       FastAPI       │
                         └──────────┬──────────┘
                                    │
                         request_id / trace_id
                                    │
                   ┌────────────────┼────────────────┐
                   │                │                │
                   ▼                ▼                ▼
                 LOG             METRIC           TRACE
                   │                │                │
                   └────────────────┼────────────────┘
                                    │
                                    ▼
                              Business Logic
                                    │
                                    ▼
                               Redis / RQ
                                    │
                                    ▼
                               RQ Worker
                                    │
                ┌───────────────────┼───────────────────┐
                │                   │                   │
                ▼                   ▼                   ▼
               STT             Diarization          Summary
                │                   │                   │
                └───────────────────┼───────────────────┘
                                    │
                                    ▼
                              Fact Extractor
                                    │
                                    ▼
                                  Facts
                                    │
                                    ▼
                                   RAG
                                    │
                       ┌────────────┴────────────┐
                       ▼                         ▼
                    Retrieval                Generation
                       │                         │
                       └────────────┬────────────┘
                                    ▼
                              AI Evaluation
                                    │
                ┌───────────────────┼───────────────────┐
                ▼                   ▼                   ▼
             Accuracy          RAG Metrics        Failure Analysis
```

---

## 📁 4. Cấu trúc code đề xuất

```text
├── src/
│   ├── observability/
│   │   ├── __init__.py
│   │   ├── context.py
│   │   ├── logging.py
│   │   ├── metrics.py
│   │   └── tracing.py
│   │
│   ├── evaluation/
│   │   ├── __init__.py
│   │   ├── evaluator.py
│   │   ├── stt_evaluator.py
│   │   ├── diarization_evaluator.py
│   │   ├── summary_evaluator.py
│   │   ├── fact_evaluator.py
│   │   ├── rag_metrics.py
│   │   ├── rag_evaluator.py
│   │   └── failure_analysis.py
│   │
│   └── ... code nghiệp vụ hiện tại
│
├── data/
│   └── evaluation/
│       ├── stt_golden.json
│       ├── diarization_golden.json
│       ├── summary_golden.json
│       ├── fact_golden.json
│       └── rag_golden.json
│
├── scripts/
│   ├── evaluate_stt.py
│   ├── evaluate_diarization.py
│   ├── evaluate_summary.py
│   ├── evaluate_fact.py
│   ├── evaluate_rag.py
│   └── evaluate_all.py
│
└── tests/
    └── evaluation/
        ├── test_stt_evaluator.py
        ├── test_rag_metrics.py
        └── test_failure_analysis.py
```

---

## 🧱 5. Phân tách trách nhiệm

### **5.1. `src/observability/context.py`**

Quản lý các identifier dùng xuyên hệ thống:

```text
request_id
trace_id
audio_job_id
rq_job_id
meeting_id
user_id
```

Mục đích:

- Tránh truyền thủ công identifier ở mọi module
- Giữ correlation giữa log, trace và metric
- Giúp truy ngược từ failure về đúng request/job

---

### **5.2. `src/observability/logging.py`**

Chịu trách nhiệm:

- **Structured Logging**
- **JSON Log**
- Chuẩn hóa event name
- Gắn `trace_id`
- Gắn `request_id`
- Gắn `job_id`
- Gắn exception/error context

> **Lưu ý:** File này không chứa business logic.

---

### **5.3. `src/observability/metrics.py`**

Chịu trách nhiệm:

- Counter
- Histogram
- Latency
- Duration
- Error Count
- Token Usage
- RAG latency
- STT latency

---

### **5.4. `src/observability/tracing.py`**

Chịu trách nhiệm:

- Tạo trace
- Tạo span
- Propagate trace context
- Gắn metadata
- Gắn error
- Theo dõi duration từng bước

---

### **5.5. `src/evaluation/evaluator.py`**

Base evaluator dùng để:

- Chuẩn hóa interface evaluation
- Load test case
- Run evaluator
- Gom result
- Xuất evaluation report

---

### **5.6. `src/evaluation/rag_metrics.py`**

Chứa các metric thuần:

```text
Recall@K
Precision@K
Hit Rate@K
MRR
```

> **Không gọi database, API hoặc LLM trong file này.**

---

### **5.7. `src/evaluation/rag_evaluator.py`**

Điều phối luồng:

```text
Golden Case
    ↓
Run RAG
    ↓
Retrieved Facts
    ↓
Generated Answer
    ↓
Metrics
    ↓
Evaluation Result
```

---

### **5.8. `src/evaluation/failure_analysis.py`**

Chịu trách nhiệm:

- Phân loại failure
- Gắn failure type
- Lưu context
- Liên kết `evaluation_id` với `trace_id`
- Chuẩn bị dữ liệu cho root-cause analysis

---

## 📝 6. Logging

### **6.1. Mục tiêu**

Logging trả lời:

> **Chuyện gì đã xảy ra trong hệ thống?**

Không nên dùng `print()` làm hệ thống log chính.

Log nên ở dạng **structured JSON** để:

- Dễ filter
- Dễ search
- Dễ correlate
- Dễ kết nối với trace
- Dễ gom lỗi theo event

---

### **6.2. Structured Log Format**

Ví dụ:

```json
{
  "timestamp": "2026-08-15T07:30:21+07:00",
  "level": "INFO",
  "event": "stt_completed",
  "trace_id": "01f7ab...",
  "request_id": "req-82...",
  "audio_job_id": "581de406...",
  "rq_job_id": "943319...",
  "duration_ms": 31402,
  "segments": 82,
  "status": "success"
}
```

---

### **6.3. Các identifier cần có**

- **`request_id`**
- **`trace_id`**
- **`audio_job_id`**
- **`rq_job_id`**
- **`meeting_id`**
- **`user_id`**

---

### **6.4. Các event cần log**

#### **API**

```text
api_request_started
api_request_completed
api_request_failed
```

#### **Audio Job**

```text
audio_uploaded
audio_job_created
audio_job_queued
audio_job_started
audio_job_completed
audio_job_failed
```

#### **STT**

```text
stt_started
stt_completed
stt_failed
```

#### **Diarization**

```text
diarization_started
diarization_completed
diarization_failed
```

#### **Summary**

```text
summary_started
summary_completed
summary_failed
```

#### **Fact Extractor**

```text
fact_extraction_started
fact_extraction_completed
fact_extraction_failed
```

#### **RAG**

```text
rag_query_started
rag_retrieval_completed
rag_generation_completed
rag_query_failed
```

#### **Evaluation**

```text
evaluation_started
evaluation_completed
evaluation_failed
evaluation_case_failed
```

---

## 📈 7. Metrics

### **7.1. Mục tiêu**

Metrics trả lời:

> **Hệ thống đang hoạt động tốt đến đâu?**

Metrics được chia thành:

```text
Metrics
│
├── Runtime / System Metrics
└── AI Quality Metrics
```

---

### **7.2. API Metrics**

```text
request_count
request_latency
error_count
error_rate

p50_latency
p95_latency
p99_latency
```

---

### **7.3. Audio Pipeline Metrics**

```text
audio_job_total
audio_job_completed
audio_job_failed
audio_processing_duration
```

---

### **7.4. STT Runtime Metrics**

```text
stt_duration
stt_failure_count
stt_segment_count
```

---

### **7.5. Diarization Runtime Metrics**

```text
diarization_duration
diarization_failure_count
detected_speaker_count
```

---

### **7.6. LLM Metrics**

Áp dụng cho Summary, Fact Extractor và RAG:

```text
llm_request_count
llm_latency
llm_failure_count

prompt_tokens
completion_tokens
total_tokens
```

---

### **7.7. RAG Runtime Metrics**

```text
rag_query_count

rag_retrieval_latency
rag_generation_latency
rag_total_latency

retrieved_document_count
retrieval_empty_count
```

---

### **7.8. Các percentile cần theo dõi**

Nên theo dõi ít nhất:

- **p50**
- **p95**
- **p99**

Ví dụ:

```text
RAG Retrieval p50 = 110 ms
RAG Retrieval p95 = 310 ms
RAG Retrieval p99 = 520 ms
```

---

## 🔍 8. Tracing

### **8.1. Mục tiêu**

Tracing trả lời:

> **Một request hoặc job đi qua những bước nào và bước nào gây chậm/lỗi?**

Mỗi trace gồm nhiều span.

Ví dụ:

```text
Trace
│
├── API Span
├── DB Span
├── Queue Span
├── STT Span
├── Diarization Span
├── Retrieval Span
└── Generation Span
```

---

### **8.2. Audio Processing Trace**

```text
Trace: trace-82a1

POST /audio                         125 ms
│
├── authenticate                     7 ms
├── create_audio_job                25 ms
├── upload_storage                  81 ms
└── enqueue_rq                      12 ms
        │
        ▼
   process_audio                  48.1 s
        │
        ├── load_audio             0.8 s
        ├── STT                   31.4 s
        ├── diarization            8.7 s
        ├── fact_extraction        2.2 s
        ├── summary                4.4 s
        └── save_database          0.6 s
```

Trong ví dụ trên:

- Tổng pipeline: **48.1s**
- STT: **31.4s**

=> **STT là bottleneck chính.**

---

### **8.3. RAG Trace**

```text
RAG Query
│
├── query_preprocessing
├── embedding
├── retrieval
├── reranking
├── context_building
└── llm_generation
```

Ví dụ:

```text
Trace: rag-8127

rag_query                    1.21 s
│
├── preprocessing              8 ms
├── embedding                 42 ms
├── vector_search             93 ms
├── reranking                112 ms
├── context_building          18 ms
└── llm_generation           937 ms
```

---

## 🎯 9. Accuracy / AI Evaluation

### **9.1. Không dùng một Accuracy chung**

Không nên ghi:

```text
Accuracy = 95%
```

cho toàn bộ hệ thống.

Mỗi AI task phải có metric riêng:

```text
AI Evaluation
│
├── STT
│   ├── WER
│   └── CER
│
├── Diarization
│   └── DER
│
├── Fact Extraction
│   ├── Precision
│   ├── Recall
│   └── F1
│
├── Summary
│   ├── Correctness
│   ├── Completeness
│   ├── Faithfulness
│   └── Relevance
│
└── RAG
    ├── Retrieval Evaluation
    └── Generation Evaluation
```

---

## 🎙 10. STT Evaluation

### **10.1. Metrics**

Speech-to-Text sử dụng:

- **WER — Word Error Rate**
- **CER — Character Error Rate**

---

### **10.2. Luồng đánh giá**

```text
             Audio
               │
       ┌───────┴───────┐
       ▼               ▼
   STT Prediction    Ground Truth
       │               │
       └───────┬───────┘
               ▼
             Compare
               │
         ┌─────┴─────┐
         ▼           ▼
        WER         CER
```

---

### **10.3. Ví dụ**

```text
Ground Truth:
"Hôm nay chúng ta triển khai hệ thống"

Prediction:
"Hôm nay chúng ta triển khai hệ thóng"
```

> ⚠️ **WER/CER phải được tính với human-labelled ground truth. Không được dùng output AI làm ground truth.**

---

## 🗣 11. Diarization Evaluation

### **11.1. Metric**

Speaker diarization sử dụng:

- **DER — Diarization Error Rate**

---

### **11.2. Ground Truth**

Ví dụ:

```text
00:00 - 00:08 SPEAKER_01
00:08 - 00:16 SPEAKER_02
00:16 - 00:22 SPEAKER_01
```

Prediction được so với speaker timeline chuẩn để tính DER.

---

## 🧠 12. Fact Extractor Evaluation

### **12.1. Metrics**

Fact Extractor sử dụng:

- **Precision**
- **Recall**
- **F1**

---

### **12.2. Ground Truth**

```json
{
  "facts": [
    "Thời hạn dự án là ngày 30/08",
    "Người A phụ trách backend"
  ]
}
```

---

### **12.3. Prediction**

```json
{
  "facts": [
    "Thời hạn dự án là ngày 30/08",
    "Người A phụ trách backend",
    "Dự án sử dụng AWS"
  ]
}
```

Nếu `"Dự án sử dụng AWS"` không tồn tại trong transcript/ground truth thì đây là **false positive**.

---

## 📝 13. Summary Evaluation

Summary nên đánh giá theo 4 tiêu chí:

| **Metric** | **Ý nghĩa** |
|---|---|
| **Correctness** | Nội dung có đúng không |
| **Completeness** | Có bỏ sót thông tin quan trọng không |
| **Faithfulness** | Có bám vào transcript/context không |
| **Relevance** | Có đúng trọng tâm không |

Có thể sử dụng **LLM-as-a-Judge**.

Ví dụ:

```text
Correctness     4.5 / 5
Completeness    4.2 / 5
Faithfulness    4.8 / 5
Relevance       4.6 / 5
```

---

## 🔎 14. RAG Evaluation

### **14.1. Hai lớp đánh giá**

```text
RAG Evaluation
│
├── Retrieval Evaluation
└── Generation Evaluation
```

---

### **14.2. Retrieval Metrics**

Các metric chính:

- **Recall@K**
- **Precision@K**
- **Hit Rate@K**
- **MRR**
- **Retrieval Latency**

Có thể bắt đầu với:

```text
K = 5
```

---

## 📚 15. Recall@K

Recall@K trả lời:

> **Trong các facts/documents đúng cần tìm, top-K retrieval tìm được bao nhiêu?**

Ví dụ:

```text
Relevant Facts:
fact_01
fact_07

Retrieved Top 5:
fact_01
fact_03
fact_07
fact_12
fact_21
```

Kết quả:

```text
Recall@5 = 2 / 2 = 1.0
```

---

## 🎯 16. Precision@K

Precision@K trả lời:

> **Trong K kết quả retrieval lấy về, bao nhiêu kết quả thực sự relevant?**

Ví dụ:

```text
Relevant Retrieved = 2
Retrieved = 5

Precision@5 = 2 / 5 = 0.4
```

---

## ✅ 17. Hit Rate@K

Nếu có ít nhất một relevant document trong top K:

```text
hit = 1
```

Nếu không có:

```text
hit = 0
```

Hit Rate là tỷ lệ query có ít nhất một relevant result.

---

## 🥇 18. MRR

MRR đánh giá relevant result đầu tiên xuất hiện ở rank nào.

Ví dụ:

```text
Relevant ở Rank 1
RR = 1
```

Hoặc:

```text
Relevant ở Rank 3
RR = 1 / 3
```

MRR là trung bình của Reciprocal Rank trên toàn benchmark.

---

## 💬 19. RAG Generation Evaluation

Generation đánh giá câu trả lời cuối cùng bằng:

- **Faithfulness**
- **Answer Relevance**
- **Correctness**

### **19.1. Faithfulness**

> Câu trả lời có được hỗ trợ bởi retrieved context không?

### **19.2. Answer Relevance**

> Câu trả lời có thực sự trả lời đúng câu hỏi không?

### **19.3. Correctness**

> Câu trả lời có đúng với expected answer / ground truth không?

---

## 🧪 20. Golden Dataset

Evaluation phải chạy trên một dataset cố định.

File đề xuất:

```text
data/evaluation/rag_golden.json
```

Ví dụ:

```json
[
  {
    "id": "rag_001",
    "question": "Ai phụ trách backend?",
    "expected_answer": "Người A",
    "relevant_fact_ids": ["fact_91"]
  },
  {
    "id": "rag_002",
    "question": "Deadline của dự án là ngày nào?",
    "expected_answer": "30/08",
    "relevant_fact_ids": ["fact_103"]
  }
]
```

> ⚠️ **Golden dataset phải giữ cố định khi so sánh các phiên bản RAG.**

---

## ⚙️ 21. Evaluation Pipeline

```text
Golden Dataset
      │
      ▼
Load Evaluation Cases
      │
      ▼
Run RAG
      │
      ├──────────────┐
      ▼              ▼
 Retrieval        Generation
      │              │
      ▼              ▼
Recall@K       Faithfulness
Precision@K    Relevance
MRR            Correctness
Hit Rate
      │              │
      └───────┬──────┘
              ▼
       Evaluation Result
              │
              ▼
       Failure Analysis
```

---

## 🧱 22. Naïve RAG Baseline

Baseline đơn giản:

```text
Query
  │
  ▼
Embedding
  │
  ▼
Vector Search
  │
  ▼
Top K
  │
  ▼
LLM
```

Đóng băng thành:

```text
baseline_v1
```

Baseline phải được đo trước khi cải tiến.

---

## 🚀 23. Improved RAG

Có thể áp dụng một hoặc nhiều kỹ thuật:

- **Hybrid Search**
- **BM25 + Vector Search**
- **Reranker**
- **Metadata Filtering**
- **Query Rewriting**

Ví dụ:

```text
User Query
    │
    ▼
Query Processing
    │
    ├──────────────┐
    ▼              ▼
Vector Search     BM25
    │              │
    └──────┬───────┘
           ▼
        Fusion
           │
           ▼
        Reranker
           │
           ▼
         Top K
           │
           ▼
          LLM
```

Phiên bản cải tiến:

```text
improved_v2
```

---

## 📊 24. Baseline vs Improved

Cùng một golden dataset:

```text
                 Golden Dataset
                       │
              ┌────────┴────────┐
              ▼                 ▼
          Naïve RAG        Improved RAG
              │                 │
              ▼                 ▼
          Evaluation        Evaluation
              │                 │
              └────────┬────────┘
                       ▼
                    Compare
```

Ví dụ:

| **Metric** | **Naïve RAG** | **Improved RAG** |
|---|---:|---:|
| **Recall@5** | 0.71 | 0.89 |
| **Precision@5** | 0.46 | 0.72 |
| **MRR** | 0.68 | 0.86 |
| **Hit Rate@5** | 0.78 | 0.93 |
| **Faithfulness** | 0.79 | 0.91 |
| **Answer Relevance** | 0.81 | 0.90 |
| **Retrieval Latency** | 180 ms | 245 ms |

Kết quả này là bằng chứng định lượng cho quá trình cải tiến retrieval.

---

## ❌ 25. Failure Analysis

### **25.1. Mục tiêu**

Không dừng ở việc biết test case fail.

Luồng chuẩn:

```text
Failure
   ↓
Root Cause
   ↓
Improvement Action
   ↓
Re-evaluate
```

---

### **25.2. Failure Categories**

```text
retrieval_failure
ranking_failure
no_context
hallucination
incomplete_answer
incorrect_answer
```

---

### **25.3. Retrieval Failure**

Relevant fact không xuất hiện trong Top K.

```text
Question
    │
    ▼
Retrieval
    │
    ▼
Relevant Fact Missing
```

---

### **25.4. Ranking Failure**

Relevant fact có tồn tại nhưng bị rank quá thấp.

Ví dụ:

```text
Relevant Fact Rank = 17
Top K = 5
```

Kết quả:

> Relevant fact không được gửi vào context cho LLM.

---

### **25.5. Hallucination**

```text
Correct Context
      │
      ▼
     LLM
      │
      ▼
Unsupported Claim
```

---

### **25.6. Incomplete Answer**

Context đầy đủ nhưng LLM chỉ trả lời một phần.

---

## 📄 26. Failure Record

Mỗi failure cần lưu đủ thông tin:

```json
{
  "evaluation_id": "rag_017",
  "trace_id": "8af31...",
  "question": "Ai phụ trách dự án?",
  "expected_fact_ids": ["fact_91"],
  "retrieved_fact_ids": [
    "fact_12",
    "fact_43",
    "fact_82"
  ],
  "recall_at_5": 0,
  "answer_correct": false,
  "failure_type": "retrieval_failure"
}
```

---

## 🔧 27. Failure → Improvement

Ví dụ:

```text
FAILURE
Relevant fact không lọt Top 5
        │
        ▼
ROOT CAUSE
Vector similarity xử lý tên riêng chưa tốt
        │
        ▼
ACTION
Thêm BM25 + Vector Hybrid Search
        │
        ▼
RE-EVALUATION
Recall@5: 0.71 → 0.89
```

Đây là vòng lặp:

```text
MEASURE
   ↓
ANALYZE
   ↓
IMPROVE
   ↓
RE-EVALUATE
```

---

## 🔗 28. Liên kết Evaluation với Trace

Mỗi evaluation case nên có:

- **`evaluation_id`**
- **`trace_id`**

Ví dụ:

```text
evaluation_id = rag_017
trace_id      = 8af31
```

Luồng:

```text
Evaluation Failed
       │
       ▼
 evaluation_id
       │
       ▼
    trace_id
       │
       ▼
      Trace
       │
       ▼
Retrieval Span
       │
       ▼
Relevant Fact Missing
```

---

## 🔗 29. Liên kết Trace với Log

Trace:

```text
trace_id = 8af31

rag_query
│
├── embedding
├── retrieval     ← suspicious
├── reranking
└── generation
```

Log:

```json
{
  "level": "WARNING",
  "event": "rag_retrieval_low_recall",
  "trace_id": "8af31",
  "evaluation_id": "rag_017",
  "recall_at_5": 0,
  "expected_fact_ids": ["fact_91"],
  "retrieved_fact_ids": ["fact_12", "fact_43"]
}
```

Luồng điều tra:

```text
METRIC
  │
  ▼
Evaluation Score Giảm
  │
  ▼
TRACE
  │
  ▼
Retrieval Span
  │
  ▼
LOG
  │
  ▼
Relevant Fact Missing
  │
  ▼
ROOT CAUSE
  │
  ▼
IMPROVEMENT
```

---

## 🌐 30. Online vs Offline Measurement

### **30.1. Online Measurement**

Chạy khi người dùng sử dụng hệ thống:

```text
Logging
Metrics
Tracing
```

Luồng:

```text
User Request
     ↓
Project
     ↓
LOG + METRIC + TRACE
```

---

### **30.2. Offline Evaluation**

Chạy khi benchmark AI:

```text
Golden Dataset
     ↓
Evaluation
     ↓
Accuracy
     ↓
Failure Analysis
```

> ⚠️ **Không nên chạy toàn bộ WER, DER hoặc golden benchmark cho mỗi production request.**

---

## 📋 31. Trách nhiệm từng file

| **File** | **Trách nhiệm** |
|---|---|
| `src/observability/context.py` | Quản lý request/trace/job context |
| `src/observability/logging.py` | Structured JSON Logging |
| `src/observability/metrics.py` | Counter, latency, error, duration, token |
| `src/observability/tracing.py` | Trace, span, metadata, error propagation |
| `src/evaluation/evaluator.py` | Base evaluation interface |
| `src/evaluation/stt_evaluator.py` | WER, CER |
| `src/evaluation/diarization_evaluator.py` | DER |
| `src/evaluation/fact_evaluator.py` | Precision, Recall, F1 |
| `src/evaluation/summary_evaluator.py` | Correctness, Completeness, Faithfulness, Relevance |
| `src/evaluation/rag_metrics.py` | Recall@K, Precision@K, Hit Rate@K, MRR |
| `src/evaluation/rag_evaluator.py` | Chạy benchmark RAG |
| `src/evaluation/failure_analysis.py` | Failure classification và root-cause data |

---

## 🛠 32. Thứ tự triển khai

### **Phase 1 — Logging**

Tạo:

```text
src/observability/context.py
src/observability/logging.py
```

Gắn vào:

- **FastAPI**
- **RQ Worker**
- **STT**
- **Diarization**
- **Summary**
- **RAG**

---

### **Phase 2 — Tracing**

Tạo:

```text
src/observability/tracing.py
```

Trace các bước:

- **FastAPI**
- **Audio Job**
- **STT**
- **Diarization**
- **Summary**
- **Fact Extractor**
- **RAG**

---

### **Phase 3 — Runtime Metrics**

Tạo:

```text
src/observability/metrics.py
```

Đo:

- **Latency**
- **Request Count**
- **Error Count**
- **Job Duration**
- **STT Duration**
- **RAG Duration**
- **LLM Tokens**

---

### **Phase 4 — RAG Evaluation**

Tạo:

```text
src/evaluation/rag_metrics.py
src/evaluation/rag_evaluator.py
src/evaluation/failure_analysis.py
data/evaluation/rag_golden.json
```

---

### **Phase 5 — Baseline**

Đóng băng naïve RAG thành:

```text
baseline_v1
```

Sau đó:

1. Chạy benchmark
2. Lưu result
3. Ghi failure
4. Phân tích trace/log

---

### **Phase 6 — Improved Retrieval**

Ví dụ:

```text
Hybrid Search
+
Reranking
```

Tạo:

```text
improved_v2
```

Sau đó chạy lại đúng golden dataset cũ.

---

### **Phase 7 — Compare**

So sánh:

```text
baseline_v1
vs
improved_v2
```

---

### **Phase 8 — Remaining AI Evaluation**

```text
STT
↓
WER / CER

Diarization
↓
DER

Fact Extractor
↓
Precision / Recall / F1

Summary
↓
LLM Judge
```

---

## 📌 33. Evidence cần có

### **33.1. RAG Quality Evidence**

Cần có:

- [ ] **Golden RAG Dataset**
- [ ] **Naïve RAG Baseline**
- [ ] **Improved RAG**
- [ ] **Recall@K**
- [ ] **Precision@K**
- [ ] **MRR**
- [ ] **Hit Rate@K**
- [ ] **Retrieval Latency**
- [ ] **Before / After Result**

Ví dụ:

```text
Golden Dataset:
100 queries

Baseline:
Vector Similarity Search

Improvement:
Hybrid Retrieval + Reranker

Recall@5
0.71 → 0.89

MRR
0.68 → 0.86

Hit Rate@5
0.78 → 0.93
```

---

### **33.2. Evaluation & Optimization Evidence**

```text
Golden Dataset
       ↓
Evaluation Run v1
       ↓
13 Failures
       ↓
Failure Classification
       ↓
6 Retrieval Failures
       ↓
Trace Investigation
       ↓
Root Cause
       ↓
Hybrid Search
       ↓
Evaluation Run v2
       ↓
6 → 2 Retrieval Failures
```

---

## 📊 34. Evaluation Result Format

Một lần chạy evaluation nên sinh output tương tự:

```text
AI Evaluation Report
====================

Evaluation Version: v1
Dataset: rag_golden_v1

Cases
--------------------
Total:                  100
Passed:                  87
Failed:                  13

Retrieval
--------------------
Recall@5:              0.89
Precision@5:           0.72
MRR:                   0.86
Hit Rate@5:            0.93

Generation
--------------------
Faithfulness:          0.91
Answer Relevance:      0.88
Correctness:           0.87

Performance
--------------------
Retrieval p50:        112 ms
Retrieval p95:        310 ms
Generation p50:       820 ms
Generation p95:      1510 ms
RAG Total p95:       1840 ms

Failures
--------------------
Retrieval Failure:       6
Ranking Failure:         2
Hallucination:           2
Incomplete Answer:       3
```

---

## 📈 35. Kết quả cuối cùng mong muốn

```text
SYSTEM HEALTH
----------------------------

API p95                 310 ms
RAG p95                1.84 s
STT average            31.4 s
Error rate              1.7%


AI QUALITY
----------------------------

STT WER                 7.8%
STT CER                 3.2%
Diarization DER        10.1%
Fact F1                  0.91
Summary Judge            4.4/5


RAG QUALITY
----------------------------

Recall@5                 0.89
Precision@5              0.72
MRR                      0.86
Hit Rate@5               0.93
Faithfulness             0.91
Answer Relevance         0.88


IMPROVEMENT
----------------------------

                    Baseline     Improved

Recall@5              0.71          0.89
MRR                   0.68          0.86
Faithfulness          0.79          0.91
Failure Rate           27%           13%
```

---

## ✅ 36. Definition of Done

### **Logging**

- [ ] Structured JSON Logging
- [ ] Có **`request_id`**
- [ ] Có **`trace_id`**
- [ ] Có **`audio_job_id`**
- [ ] Có **`rq_job_id`**
- [ ] Log xuyên FastAPI → RQ → AI Pipeline
- [ ] Có error log
- [ ] Có duration trong log quan trọng

### **Tracing**

- [ ] Trace Audio Pipeline
- [ ] Trace RAG Pipeline
- [ ] Có span cho STT
- [ ] Có span cho Diarization
- [ ] Có span cho Fact Extractor
- [ ] Có span cho Summary
- [ ] Có span cho Retrieval
- [ ] Có span cho LLM Generation

### **Metrics**

- [ ] API latency
- [ ] Error rate
- [ ] Audio processing duration
- [ ] STT duration
- [ ] RAG retrieval latency
- [ ] RAG generation latency
- [ ] RAG total latency
- [ ] LLM token usage

### **Accuracy / Evaluation**

- [ ] WER cho STT
- [ ] CER cho STT
- [ ] DER cho Diarization
- [ ] Precision cho Fact Extractor
- [ ] Recall cho Fact Extractor
- [ ] F1 cho Fact Extractor
- [ ] Summary Evaluation
- [ ] Golden RAG Dataset
- [ ] Recall@K
- [ ] Precision@K
- [ ] Hit Rate@K
- [ ] MRR
- [ ] Faithfulness
- [ ] Answer Relevance
- [ ] Correctness

### **Improvement Evidence**

- [ ] Có `baseline_v1`
- [ ] Có `improved_v2`
- [ ] Dùng cùng một golden dataset
- [ ] Có bảng Before / After
- [ ] Có Failure Classification
- [ ] Failure có **`trace_id`**
- [ ] Failure → Root Cause
- [ ] Root Cause → Improvement Action
- [ ] Chạy Re-evaluation

---

## 🔄 37. Luồng hoàn chỉnh

```text
ONLINE OBSERVABILITY

User Request
     │
     ▼
   FastAPI
     │
     ├──────── LOG
     ├──────── METRIC
     └──────── TRACE
                │
                ▼
           Business Logic
                │
                ▼
             AI / RAG


OFFLINE EVALUATION

Golden Dataset
     │
     ▼
Evaluation Pipeline
     │
     ├──── Retrieval Metrics
     ├──── Generation Metrics
     └──── Accuracy Metrics
                │
                ▼
         Failure Analysis
                │
                ▼
            Root Cause
                │
                ▼
           Improvement
                │
                ▼
          Re-evaluation
                │
                ▼
        Before / After
```

---

## 🧠 38. Quan hệ giữa Log, Metric, Trace và Accuracy

```text
                    PROJECT
                       │
          ┌────────────┼────────────┐
          │            │            │
          ▼            ▼            ▼
        LOG          METRIC        TRACE
          │            │            │
          └────────────┼────────────┘
                       │
                       ▼
                   Runtime View
                       │
                       ▼
                  AI Evaluation
                       │
          ┌────────────┼────────────┐
          │            │            │
          ▼            ▼            ▼
       Accuracy      Failure     Comparison
                       │
                       ▼
                  Improvement
```

---

## 📌 39. Nguyên tắc triển khai

### **39.1. Không phá business logic hiện tại**

Observability chỉ nên **instrument** code hiện tại.

Không viết lại toàn bộ pipeline chỉ để thêm metric/log/trace.

---

### **39.2. Online và Offline phải tách biệt**

**Online:**

- Logging
- Metrics
- Tracing

**Offline:**

- Accuracy
- Golden Dataset
- Benchmark
- Failure Analysis

---

### **39.3. Tất cả failure phải truy ngược được**

Một failure tốt phải có:

```text
evaluation_id
trace_id
request_id / job_id
failure_type
expected_result
actual_result
```

---

### **39.4. Evaluation phải tái lập được**

Cần giữ cố định:

- Dataset version
- Prompt version
- Model version
- Retrieval config
- Top K
- Evaluation criteria

---

### **39.5. Before / After phải dùng cùng benchmark**

Không được:

```text
Baseline chạy dataset A
Improved chạy dataset B
```

Phải:

```text
Baseline
   │
   ├── rag_golden_v1
   │
Improved
   │
   └── rag_golden_v1
```

---

## 🏁 40. Kết luận

Kiến trúc đo lường của dự án được chia thành hai lớp:

```text
OBSERVABILITY
│
├── Logging
├── Metrics
└── Tracing

EVALUATION
│
├── Accuracy
├── RAG Evaluation
└── Failure Analysis
```

**Observability** giúp trả lời:

- **Hệ thống đang xảy ra chuyện gì?**
- **Request/job nào bị lỗi?**
- **Bước nào đang chậm?**
- **Bottleneck nằm ở đâu?**
- **Một request đã đi qua những bước nào?**

**Evaluation** giúp trả lời:

- **AI tốt đến đâu?**
- **STT chính xác bao nhiêu?**
- **Diarization chính xác đến đâu?**
- **Fact Extractor đúng bao nhiêu?**
- **Retrieval có lấy đúng facts không?**
- **RAG có hallucination không?**
- **Phiên bản mới có tốt hơn baseline không?**

Mục tiêu cuối cùng là tạo vòng lặp:

```text
MEASURE
   ↓
ANALYZE
   ↓
IMPROVE
   ↓
RE-EVALUATE
```

Qua đó dự án có đầy đủ:

- **Accuracy**
- **Metrics**
- **Logs**
- **Traces**
- **Golden Dataset**
- **Evaluation Pipeline**
- **Failure Analysis**
- **Before / After Evidence**

và có đủ bằng chứng định lượng để chứng minh chất lượng của hệ thống và quá trình tối ưu RAG.
