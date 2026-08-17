# README - Phân tích và phương pháp đo Evaluation AIVIN P-034

## 1. Mục tiêu Evaluation

Bộ Evaluation này được xây dựng để đánh giá theo từng thành phần của
pipeline AIVIN P-034, thay vì chỉ đánh giá đầu ra cuối cùng. Các nhóm
được đo gồm:

1.  PhoWhisper/STT.
2.  Curator.
3.  Query Rewriter.
4.  Chat RAG.
5.  Analyst/Critic.
6.  Field Mapper.
7.  Template Field Parser.
8.  Highlighter.
9.  Langfuse/Observability.

Nguyên tắc chung là ưu tiên **ground truth, human reference, semantic
label và trace thật**. Chỉ số nào chưa có bằng chứng phù hợp được đánh
dấu `BLOCKED`, thay vì tự suy diễn kết quả. Sau khi bổ sung dữ liệu đánh
giá, báo cáo hiện tại không còn metric nào bị `BLOCKED`.

## 2. Phạm vi dữ liệu đã đo

Evidence coverage của lần đánh giá hiện tại:

  Nguồn đánh giá                   Số lượng
  ------------------------------ ----------
  File audio có metrics                   2
  RAG claims có semantic label           38
  Field Mapper cases                     10
  Template Field Parser cases            20
  Langfuse traces                        20

Vì tập đánh giá hiện còn nhỏ, đặc biệt chỉ có 2 file audio, các kết quả
nên được xem là **baseline kỹ thuật của phiên bản hiện tại**, chưa phải
bằng chứng thống kê đủ lớn để khẳng định chất lượng production trên mọi
loại dữ liệu.

------------------------------------------------------------------------

# 3. PHOWHISPER / STT

## 3.1. Chỉ số

``` text
WER Raw = 69.95%
```

### WER là gì?

WER (Word Error Rate) đo mức sai khác giữa transcript do hệ thống STT
sinh ra và bản transcript chuẩn do con người cung cấp
(`human_reference`).

Công thức:

``` text
WER = (S + D + I) / N
```

Trong đó:

-   `S` - Substitution: từ bị nhận sai thành từ khác.
-   `D` - Deletion: từ có trong reference nhưng STT làm mất.
-   `I` - Insertion: STT sinh thêm từ không tồn tại trong reference.
-   `N` - tổng số từ trong human reference.

WER càng thấp càng tốt. `0%` tương ứng với transcript trùng hoàn toàn
với reference theo phép chuẩn hóa đang dùng.

## 3.2. Cách đã đo

Mỗi file evaluation có transcript đầu ra của model và `human_reference`
do con người chuẩn bị. Trước khi tính WER, text được chuẩn hóa bằng
`jiwer`:

``` python
jiwer.Compose([
    jiwer.ToLowerCase(),
    jiwer.RemovePunctuation(),
    jiwer.RemoveMultipleSpaces(),
    jiwer.Strip(),
])
```

Sau đó:

``` python
raw_wer = jiwer.wer(reference, text_raw)
```

Kết quả tổng hợp trên 2 file:

``` text
WER Raw = 69.95%
```

## 3.3. Đánh giá

69.95% là WER cao. Đây hiện là một trong những điểm yếu lớn nhất của
pipeline.

Điều này đặc biệt quan trọng vì transcript là dữ liệu đầu vào cho
Curator, Analyst, Fact Extractor, Highlighter và các tác vụ downstream
khác. Nếu STT sai ngay từ đầu, agent phía sau có thể xử lý đúng về mặt
logic nhưng vẫn dựa trên dữ liệu nguồn sai.

------------------------------------------------------------------------

# 4. CURATOR

## 4.1. Kết quả

``` text
WER Cleaned             68.19%
WER Improvement         1.76 pp
Structural Integrity    100.00%
Hallucinated Term Rate  0.00%
```

## 4.2. WER Cleaned

Sau Curator, `text_cleaned` được so sánh với cùng `human_reference`:

``` python
cleaned_wer = jiwer.wer(reference, text_cleaned)
```

Kết quả:

``` text
Raw     = 69.95%
Cleaned = 68.19%
```

Curator làm giảm WER:

``` text
69.95 - 68.19 = 1.76 percentage points
```

Vì vậy:

``` text
WER Improvement = 1.76 pp
```

### Ý nghĩa

Curator có cải thiện transcript, nhưng mức cải thiện còn nhỏ. Nó đang
làm tốt vai trò làm sạch câu chữ hơn là sửa toàn bộ lỗi nhận dạng của
STT.

## 4.3. Structural Integrity - 100%

Metric này kiểm tra Curator có phá cấu trúc transcript hay không.

Các kiểm tra gồm:

-   ID segment trước và sau có giữ nguyên thứ tự không.
-   Số segment có thay đổi không.
-   `start_ms` và `end_ms` có bị sửa ngoài ý muốn không.

Logic đo:

``` python
before_ids == after_ids
len(before) == len(after)
timestamp_errors == 0
```

Kết quả:

``` text
Structural Integrity = 100%
```

Nghĩa là Curator làm sạch text nhưng vẫn bảo toàn mapping 1-1 và
timestamp của transcript trong bộ test hiện tại.

## 4.4. Hallucinated Term Rate - 0%

Metric này tìm các thuật ngữ Latin/technical term xuất hiện trong
`text_cleaned` nhưng không tồn tại trong `text_raw` và cũng không thuộc
danh sách thuật ngữ cho phép.

Kết quả:

``` text
Hallucinated Term Rate = 0%
```

Trong các case được đánh giá, Curator chưa bị phát hiện tự thêm thuật
ngữ kỹ thuật mới không có căn cứ từ transcript.

------------------------------------------------------------------------

# 5. QUERY REWRITER

## 5.1. Kết quả

``` text
Independent Query Acc = 85.00%
Entity Preservation   = 100.00%
```

Bộ test Query Rewriter gồm **20 cases**. Mỗi case chứa:

``` json
{
  "history": "...",
  "message": "...",
  "required_entities": ["..."],
  "rewritten_query": "..."
}
```

Ví dụ một câu follow-up:

``` text
History:
Dự án Ánh Dương đang được review.

Message:
Ngân sách của nó là bao nhiêu?
```

được rewrite thành dạng độc lập:

``` text
Ngân sách của dự án Ánh Dương là bao nhiêu
```

## 5.2. Entity Preservation - 100%

Mỗi test case có `required_entities`. Evaluation kiểm tra các entity bắt
buộc có còn xuất hiện trong rewritten query hay không.

Ví dụ:

``` json
"required_entities": [
  "dự án Ánh Dương"
]
```

Metric về entity được tính dựa trên số entity bắt buộc được giữ lại
trong query rewrite.

Kết quả:

``` text
Entity Preservation = 100%
```

Điều này cho thấy Query Rewriter giữ được các thực thể quan trọng trong
toàn bộ tập case hiện tại.

## 5.3. Independent Query Accuracy - 85%

Metric kiểm tra rewritten query có thể đứng độc lập hay vẫn chứa đại
từ/tham chiếu mơ hồ như:

``` text
nó
họ
đó
này
kia
anh ấy
chị ấy
bên đó
```

Ngoài việc không còn tham chiếu mơ hồ, query phải chứa đủ required
entities.

Kết quả 85% trên 20 case tương ứng khoảng 17/20 case đạt tiêu chí độc
lập theo phép đo hiện tại.

### Đánh giá

Khả năng bảo toàn entity rất tốt, nhưng việc biến follow-up thành câu
hoàn toàn độc lập vẫn còn lỗi ở một số trường hợp. Đây là phần nên tối
ưu prompt hoặc logic hậu kiểm trước retrieval.

------------------------------------------------------------------------

# 6. CHAT RAG

## 6.1. Kết quả

``` text
Faithfulness            100.00%
Citation Precision      100.00%
Citation Coverage       73.53%
Unsupported Claim Rate  0.00%
```

Bộ semantic evaluation hiện có:

``` text
38 RAG claims có semantic label
```

## 6.2. Faithfulness - 100%

Faithfulness đánh giá claim trong câu trả lời có được nguồn retrieved hỗ
trợ về mặt ngữ nghĩa hay không.

Các claim được gắn semantic label dựa trên evidence thật. Tỷ lệ claim
được nguồn hỗ trợ đạt:

``` text
100%
```

Đồng thời:

``` text
Unsupported Claim Rate = 0%
```

Hai số này nhất quán: trong tập 38 claim đã được human/semantic
labeling, không có claim unsupported.

## 6.3. Citation Precision - 100%

RAG yêu cầu câu trả lời gắn citation:

``` text
[F1], [F2], ...
[M1], [M2], ...
```

Evaluation dùng regex:

``` python
r"\[([FM]\d+)\]"
```

và so citation trong answer với `allowed_fact_ids`.

Cách hiểu:

``` text
Citation Precision =
số citation hợp lệ / tổng số citation được sinh
```

Kết quả:

``` text
100%
```

Tức là khi hệ thống đã trích citation, citation đó đều trỏ vào nguồn
được phép trong tập test.

## 6.4. Citation Coverage - 73.53%

Answer được tách thành các statement/claim. Sau đó kiểm tra từng
statement có chứa citation `[F...]` hoặc `[M...]` hay không.

Về bản chất:

``` text
Citation Coverage =
số claim có citation / tổng số claim
```

Kết quả:

``` text
73.53%
```

### Đánh giá

Đây là một khác biệt quan trọng:

-   **Precision 100%**: citation đã gắn thì đúng.
-   **Coverage 73.53%**: chưa phải mọi claim đều được gắn citation.

Do đó RAG đang mạnh về groundedness, nhưng format/evidence attribution
vẫn cần cải thiện. Mục tiêu tiếp theo nên là tăng coverage mà không làm
giảm precision.

------------------------------------------------------------------------

# 7. ANALYST / CRITIC

## 7.1. Kết quả

``` text
Tier 1 Pass Rate = 100.00%
Tier 2 Pass Rate = 100.00%
Tier 3 Accuracy  = 94.44%
Macro F1         = 94.41%
```

Pipeline Analyst/Critic được đánh giá theo nhiều tầng.

## 7.2. Tier 1

Tier 1 kiểm tra các điều kiện deterministic/cấu trúc cơ bản của
evidence.

Kết quả:

``` text
100%
```

Tất cả case hiện tại vượt qua các kiểm tra Tier 1.

## 7.3. Tier 2

Tier 2 kiểm tra lớp validation/critic tiếp theo theo Evaluation
Strategy.

Kết quả:

``` text
100%
```

Điều này cho thấy các đầu ra đáp ứng đầy đủ các kiểm tra ở hai tầng đầu
trong dataset hiện tại.

## 7.4. Tier 3 Accuracy - 94.44%

Tier 3 sử dụng semantic ground truth để so verdict/classification dự
đoán với nhãn kỳ vọng.

Công thức accuracy:

``` text
Accuracy =
số prediction đúng / tổng số prediction
```

Kết quả:

``` text
94.44%
```

## 7.5. Macro F1 - 94.41%

Với từng label, hệ thống tính:

``` text
Precision = TP / (TP + FP)
Recall    = TP / (TP + FN)

F1 = 2 * Precision * Recall
         / (Precision + Recall)
```

Sau đó lấy trung bình F1 của tất cả class:

``` text
Macro F1 = mean(F1 của từng label)
```

Kết quả:

``` text
94.41%
```

Macro F1 gần Accuracy cho thấy hiệu năng classification tương đối cân
bằng giữa các label trong tập đánh giá, thay vì chỉ đạt accuracy cao nhờ
một class chiếm ưu thế.

------------------------------------------------------------------------

# 8. FIELD MAPPER

## 8.1. Kết quả

``` text
Verbatim Match Rate     70.00%
Normalization Accuracy  80.00%
Cases                    10
```

Field Mapper được chạy trên **10 test cases**.

Mỗi case chứa dữ liệu tương tự:

-   source text.
-   raw quote do mapper chọn.
-   normalized value dự đoán.
-   normalized value kỳ vọng.

## 8.2. Verbatim Match Rate - 70%

Evaluation chuẩn hóa quote và source text trước.

Trước tiên kiểm tra:

``` python
quote in source
```

Nếu không match chính xác, hệ thống dùng `SequenceMatcher` trên cửa sổ
từ với threshold mặc định:

``` text
0.8
```

Một case được coi là verbatim match nếu quote có thể đối chiếu đủ gần
với nội dung nguồn.

Kết quả:

``` text
70%
```

Tức khoảng 7/10 case đạt phép kiểm tra evidence/verbatim hiện tại.

## 8.3. Normalization Accuracy - 80%

So sánh:

``` text
predicted_normalized_value
```

với:

``` text
expected_normalized_value
```

sau normalize text.

Kết quả:

``` text
80%
```

Tương ứng khoảng 8/10 case đúng trên tập hiện tại.

### Đánh giá

Field Mapper là một trong những component cần cải thiện. Đặc biệt, một
hệ thống tự động điền field cần đảm bảo cả:

1.  Giá trị có nguồn chứng minh đúng.
2.  Giá trị sau chuẩn hóa đúng format/semantic mong muốn.

------------------------------------------------------------------------

# 9. TEMPLATE FIELD PARSER

## 9.1. Kết quả

``` text
Labeling Accuracy = 100.00%
Type Accuracy     = 100.00%
Cases             = 20
```

Template Field Parser v1 không dùng LLM để tự phát hiện placeholder.
Biến thật được lấy từ Jinja2/docxtpl:

``` text
{{ten_ben_a}}
{{ngay_ky}}
{{so_tien}}
```

LLM chỉ làm nhiệm vụ phụ:

-   đặt label dễ đọc.
-   dự đoán field type.

## 9.2. Labeling Accuracy

So sánh:

``` text
expected_label
```

và:

``` text
predicted_label
```

sau normalize.

Kết quả:

``` text
20/20 -> 100%
```

## 9.3. Type Accuracy

So sánh:

``` text
expected_type
predicted_type
```

Các type chính gồm:

``` text
text
date
currency
number
```

Ngoài ra code có rule deterministic cho các field dạng `list`.

Kết quả:

``` text
20/20 -> 100%
```

### Đánh giá

Đây là component đạt kết quả tốt nhất trong bộ test hiện tại. Tuy nhiên
cần lưu ý 20 case vẫn là tập test nhỏ. Nên mở rộng thêm tên biến khó,
viết tắt, tiếng Anh, tên field không theo convention và trường hợp
`list`.

------------------------------------------------------------------------

# 10. HIGHLIGHTER

## 10.1. Kết quả

``` text
Semantic Independence = 50.00%
Budget Compliance     = 100.00%
```

## 10.2. Semantic Independence - 50%

Các highlight được bổ sung human semantic label:

``` text
human_semantically_complete
```

Metric:

``` text
Semantic Independence =
số highlight được đánh giá đủ nghĩa độc lập
/
số highlight đã được human label
```

Kết quả:

``` text
50%
```

### Ý nghĩa

Chỉ khoảng một nửa highlight được đánh giá là có thể hiểu đủ nghĩa khi
đứng độc lập theo nhãn hiện tại.

Đây là điểm yếu đáng chú ý. Một highlight có timestamp hợp lệ nhưng cắt
thiếu câu trước/sau vẫn có thể khó hiểu đối với người dùng.

## 10.3. Budget Compliance - 100%

Highlighter bị giới hạn tổng duration được chọn.

Evaluation tính:

``` python
selected_duration =
sum(end_ms - start_ms)
```

sau đó so với `budget_ms`/budget được Evaluation Strategy quy định.

Trước khi sửa logic chọn highlight, kết quả từng có:

``` text
budget_usage_ratio > 1
budget_compliance = 0
```

Sau khi chạy lại Highlighter với logic budget đã sửa:

``` text
meeting_real_001:
budget_usage_ratio = 1.0
budget_compliance  = 1.0

meeting_real_002:
budget_usage_ratio = 1.0
budget_compliance  = 1.0
```

Báo cáo tổng hợp:

``` text
Budget Compliance = 100%
```

### Đánh giá

Giới hạn duration hiện được tuân thủ tốt, nhưng chất lượng semantic của
đoạn được chọn vẫn cần cải thiện. Tức là vấn đề hiện tại không còn là
"chọn quá dài", mà là "chọn đoạn nào để vừa ngắn vừa đủ nghĩa".

------------------------------------------------------------------------

# 11. LANGFUSE / OBSERVABILITY

## 11.1. Kết quả

``` text
Trace count      = 20
Failed traces    = 0
p95 LLM latency  = 2770 ms
```

Dữ liệu export thực tế:

``` text
Observations        = 60
Generations         = 20
Traces              = 20
Failed traces       = 0
Traces with latency = 20
```

## 11.2. Cách thu trace

Các structured LLM trong project được gắn Langfuse callback thông qua:

``` python
with_langfuse_config(...)
```

Khi có:

``` text
LANGFUSE_PUBLIC_KEY
LANGFUSE_SECRET_KEY
LANGFUSE_BASE_URL
```

LangChain runnable được gắn `CallbackHandler` của Langfuse.

Sau đó các evaluation thật, ví dụ Query Rewriter, được chạy để tạo
trace.

## 11.3. Export

Script:

``` text
scripts/export_langfuse_eval.py
```

đọc observations từ Langfuse Observations API.

Trong lần đo này:

``` text
60 observations
20 generations
20 traces
```

Các observation được group theo `trace_id`.

## 11.4. Failed traces - 0

Trace được coi là failed khi observation có level:

``` text
ERROR
FATAL
```

Kết quả:

``` text
0/20 failed
```

Trong tập trace được export, toàn bộ 20 trace hoàn thành mà không có
observation bị đánh dấu lỗi theo tiêu chí trên.

## 11.5. p95 LLM latency - 2770 ms

Chỉ observation loại:

``` text
GENERATION
```

được dùng để đo latency LLM, tránh lấy thời gian của các Python span
không phải model call.

Duration:

``` text
duration_ms = end_time - start_time
```

Mỗi trace lấy latency generation tương ứng theo artifact export, sau đó
report tính percentile 95.

Kết quả:

``` text
p95 LLM latency = 2770 ms
```

### p95 có nghĩa gì?

p95 = 2770 ms có nghĩa là khoảng 95% mẫu latency được đo nằm ở mức không
vượt quá khoảng 2.77 giây theo cách tính hiện tại, còn khoảng 5% nằm ở
phần đuôi chậm hơn.

p95 hữu ích hơn average trong observability vì nó cho thấy trải nghiệm
của nhóm request chậm, thay vì để các request rất nhanh kéo trung bình
xuống.

### Đánh giá

-   Trace coverage: có dữ liệu thật.
-   Failed trace: 0 trong 20 trace.
-   p95: khoảng 2.77 giây.

Đây là baseline tốt để theo dõi regression latency ở các lần chạy sau.
Tuy nhiên 20 traces vẫn chưa đủ lớn để coi p95 là SLO production ổn
định.

------------------------------------------------------------------------

# 12. Bảng tổng hợp

  Component         Metric                     Kết quả Đánh giá
  ----------------- ------------------------ --------- ------------------------
  PhoWhisper        WER Raw                     69.95% Cần cải thiện mạnh
  Curator           WER Cleaned                 68.19% Có cải thiện nhưng nhỏ
  Curator           WER Improvement            1.76 pp Cải thiện nhẹ
  Curator           Structural Integrity          100% Tốt
  Curator           Hallucinated Term Rate          0% Tốt
  Query Rewriter    Independent Query Acc          85% Khá
  Query Rewriter    Entity Preservation           100% Tốt
  Chat RAG          Faithfulness                  100% Tốt trên tập label
  Chat RAG          Citation Precision            100% Tốt
  Chat RAG          Citation Coverage           73.53% Cần cải thiện
  Chat RAG          Unsupported Claim Rate          0% Tốt
  Analyst/Critic    Tier 1 Pass                   100% Tốt
  Analyst/Critic    Tier 2 Pass                   100% Tốt
  Analyst/Critic    Tier 3 Accuracy             94.44% Tốt
  Analyst/Critic    Macro F1                    94.41% Tốt
  Field Mapper      Verbatim Match                 70% Cần cải thiện
  Field Mapper      Normalization Accuracy         80% Khá
  Template Parser   Labeling Accuracy             100% Tốt
  Template Parser   Type Accuracy                 100% Tốt
  Highlighter       Semantic Independence          50% Cần cải thiện
  Highlighter       Budget Compliance             100% Tốt
  Langfuse          Trace count                     20 Có evidence thật
  Langfuse          Failed traces                    0 Tốt trong sample
  Langfuse          p95 LLM latency            2770 ms Baseline để theo dõi

------------------------------------------------------------------------

# 13. Phân tích tổng thể

## 13.1. Điểm mạnh

### Groundedness của RAG

Các semantic labels hiện tại cho thấy:

``` text
Faithfulness = 100%
Unsupported Claim Rate = 0%
Citation Precision = 100%
```

Đây là tín hiệu tốt: hệ thống chưa bị phát hiện tạo claim không được
nguồn hỗ trợ trong tập 38 claim đã label.

### Bảo toàn cấu trúc transcript

``` text
Structural Integrity = 100%
```

Curator không làm hỏng segment/timestamp trong dataset đánh giá.

### Analyst/Critic

``` text
Accuracy = 94.44%
Macro F1 = 94.41%
```

Hai metric đều cao và gần nhau, cho thấy tầng kiểm chứng semantic hoạt
động khá ổn định trong tập test.

### Template Field Parser

``` text
Labeling = 100%
Type = 100%
```

Thiết kế deterministic extraction + LLM chỉ hỗ trợ label/type đang cho
kết quả tốt trên 20 cases.

### Observability

Langfuse đã chuyển từ `BLOCKED` sang trace thật:

``` text
20 traces
0 failed
p95 = 2770 ms
```

Do đó Evaluation hiện không chỉ đo accuracy mà còn có evidence về vận
hành LLM.

## 13.2. Điểm yếu

### 1. STT là điểm nghẽn lớn nhất

``` text
WER Raw = 69.95%
```

Nếu transcript nguồn sai nhiều, chất lượng downstream bị giới hạn ngay
cả khi các agent phía sau đạt metric tốt.

### 2. Curator chưa sửa được nhiều lỗi STT

``` text
69.95% -> 68.19%
```

Chỉ cải thiện 1.76 percentage points. Curator bảo toàn cấu trúc tốt
nhưng không thể thay thế một STT chính xác hơn.

### 3. Citation Coverage chưa đầy đủ

``` text
73.53%
```

Citation đúng khi xuất hiện, nhưng vẫn có claim chưa được citation.

### 4. Field Mapper còn lỗi

``` text
Verbatim = 70%
Normalization = 80%
```

Đây là rủi ro đối với contract/minutes autofill vì field có thể đúng ý
nhưng evidence hoặc giá trị chuẩn hóa chưa chính xác.

### 5. Highlighter đủ budget nhưng chưa đủ nghĩa

``` text
Budget = 100%
Semantic Independence = 50%
```

Đây là ví dụ rõ ràng cho việc đạt constraint kỹ thuật không đồng nghĩa
với đạt chất lượng semantic.

------------------------------------------------------------------------

# 14. Thứ tự ưu tiên cải thiện

## Priority 1 - PhoWhisper/STT

Mục tiêu đầu tiên nên là giảm WER. Có thể đánh giá riêng theo:

-   audio sạch / audio nhiễu;
-   một người / nhiều người;
-   từ tiếng Anh và tên riêng;
-   tốc độ nói;
-   microphone;
-   meeting recording so với uploaded audio.

Không nên chỉ dựa vào một WER tổng.

## Priority 2 - Highlighter

Tăng Semantic Independence từ 50% nhưng vẫn giữ:

``` text
Budget Compliance = 100%
```

Hướng xử lý:

-   mở rộng context quanh highlight;
-   ưu tiên boundary theo câu/segment;
-   tránh cắt giữa một ý;
-   rerank candidate theo semantic completeness;
-   chạy lại human labeling sau mỗi thay đổi.

## Priority 3 - Field Mapper

Tập trung vào 3/10 case chưa đạt verbatim và 2/10 case normalization
sai.

Nên lưu chi tiết failure cases thay vì chỉ giữ aggregate percentage.

## Priority 4 - Citation Coverage

Mục tiêu:

``` text
73.53% -> >90%
```

nhưng phải giữ:

``` text
Citation Precision = 100%
Unsupported Claim Rate = 0%
```

Không nên tăng coverage bằng cách gắn citation bừa vào mọi câu.

## Priority 5 - Query Rewriter

Phân tích các case thất bại trong 20 case để nâng Independent Query
Accuracy từ 85% trong khi duy trì Entity Preservation 100%.

------------------------------------------------------------------------

# 15. Hạn chế của lần Evaluation hiện tại

Kết quả hiện tại cần được diễn giải cùng quy mô dữ liệu:

``` text
Files metrics             2
RAG semantic claims      38
Field Mapper cases       10
Template Parser cases    20
Langfuse traces          20
```

Vì vậy:

-   `100%` không có nghĩa component chắc chắn hoàn hảo.
-   `0% failure` không có nghĩa production sẽ không lỗi.
-   `p95 = 2770 ms` mới là baseline trên 20 trace.
-   WER trên 2 file rất nhạy với đặc điểm riêng của hai audio.
-   Các metric nên được chạy lại khi dataset mở rộng.

Để tăng độ tin cậy, cần giữ nguyên Evaluation Strategy và bổ sung nhiều
case hơn thay vì thay đổi test để làm điểm đẹp hơn.

------------------------------------------------------------------------

# 16. Kết luận

Evaluation hiện đã bao phủ đầy đủ các component chính và không còn
metric `BLOCKED`.

Kết quả cho thấy hệ thống có các tầng reasoning/grounding tương đối tốt:
RAG đạt faithfulness 100% trên 38 claim được label, Analyst/Critic đạt
khoảng 94.4%, Template Field Parser đạt 100% trên 20 case, và Langfuse
ghi nhận 20 trace không có failure.

Tuy nhiên, chất lượng end-to-end vẫn bị giới hạn đáng kể bởi đầu vào STT
với WER 69.95%. Ngoài ra Highlighter chỉ đạt 50% Semantic Independence,
Field Mapper đạt 70% Verbatim Match, và Citation Coverage của RAG là
73.53%.

Do đó, kết luận phù hợp không phải là "hệ thống đã đạt 100%", mà là:

> **Hệ thống đã có một Evaluation baseline có evidence cho toàn
> pipeline. Các tầng kiểm chứng và grounded generation đang cho kết quả
> tốt trên tập test hiện tại, trong khi STT, semantic completeness của
> Highlighter, Field Mapper và Citation Coverage là bốn khu vực cần ưu
> tiên cải thiện.**

Các con số hiện tại nên được lưu làm baseline để so sánh
regression/improvement ở các commit và phiên bản model tiếp theo.
