# 02 — Luồng ghi: từ âm thanh tới fact

> Ai gọi ai, chỗ nào bất đồng bộ, chỗ nào có thể hỏng.
>
> ⬅️ [01](01-tong-quan-he-thong.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [03](03-trich-dan-nguon.md)

---

## 1. Luồng file MP3

```
POST /api/v1/voice/jobs        voice_service.create_audio_job
    │                          → R2, status=pending
    ▼
RQ queue "audio"
    ▼
audio_pipeline_service._transcribe
    ├─ prewarm_risk_assessor()          đánh thức GPU router trước
    ├─ stt_modal → PhoWhisper (Modal GPU)
    ├─ diarization (sherpa-onnx)         gộp thành SpeakerTurn
    ├─ Curator  ← ĐÂY, không phải ở bước tóm tắt
    │     └─ Risk Assessor chấm từng đoạn → chỉ đoạn ≥ 0,29 mới gọi DeepSeek
    └─ ghi transcript_segments
    ▼
audio_pipeline_service._summarize   (skip_curator=True — đã làm ở trên)
    └─ meeting_graph: Analyst → Critic → Highlighter
                             └─► Fact Extractor
    ▼
summary_items + facts + citations
```

**Vì sao Curator nằm ở bước "chuyển thành văn bản" chứ không phải bước tóm tắt:** người dùng
đọc transcript ngay sau khi chuyển xong. Để Curator ở bước tóm tắt thì họ nhìn thấy bản thô
đầy lỗi trước, rồi văn bản tự đổi sau lưng.

## 2. Phân tầng "chunk" — ba tầng, đừng lẫn

| Tầng | Kích thước | Để làm gì |
|---|---|---|
| Chunk cho STT | 6–8 phút, cắt tại khoảng lặng | Giảm RAM, chạy song song |
| Segment theo VAD | 5–25 giây | **Đơn vị trích dẫn** `start_ms`/`end_ms` |
| Đơn vị cho RAG | — | Là `fact`, không phải hai cái trên |

Hai tầng đầu là **kỹ thuật xử lý âm thanh**, không liên quan RAG.

## 3. Router Curator — tiết kiệm gọi DeepSeek

`src/services/risk_assessor_router.py` đọc ngưỡng từ **artifact đóng băng**
`Finetune/RiskAssessor/configs/frozen_threshold.json` (**0,29**), không phải hằng số trong code.
Thiếu file hoặc file hỏng thì router **từ chối chạy**, không đoán bừa.

Đo trên `government_benchmark_v1` (77 đoạn, chạy đúng một lần):

| | |
|---|---|
| Gọi DeepSeek | 63/77 → còn **81,8%** so với gọi hết |
| WER sau định tuyến | 0,0710 — **bằng đúng** WER khi gọi DeepSeek toàn bộ |
| `quality_retained` | 1,00 · tụt hạng nghiêm trọng: 0 |

⚠️ Đầu `need_curator` trả lời *"DeepSeek có làm giảm WER đoạn này không"*, **không phải**
*"đoạn này có lỗi không"*. Đừng dùng nó làm bộ phát hiện lỗi cho UI — đầu đúng là
`needs_correction`.

## 4. Ba trạng thái của một từ trong transcript

| Hiển thị | Nghĩa | Cột |
|---|---|---|
| Bình thường | STT tự tin | `text_cleaned_by IS NULL` |
| **Đỏ** | Nghi sai, chưa ai sửa được | dưới ngưỡng, Curator không sửa |
| **Vàng** | Curator đã sửa | `text_cleaned_by = 'curator'` |

`text_cleaned_by = 'human'` thì Curator **không được đụng vào nữa**. Người sửa luôn thắng máy.

## 5. Chỗ hỏng đã biết

| Hỏng ở đâu | Hệ quả | Xử lý hiện tại |
|---|---|---|
| Modal STT hết giờ chờ | Job `failed` | Có `Retry(interval=[30,120])`, cần scheduler bật |
| Risk Assessor không gọi được | — | Router tắt → quay về gọi DeepSeek mọi đoạn |
| DeepSeek lỗi | Đoạn giữ nguyên text thô | Không chặn job |
| Fact Extractor lỗi | Vẫn có tóm tắt | `add_edge` thường, hai nhánh không đọc lỗi của nhau |
