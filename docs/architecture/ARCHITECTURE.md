# Kiến trúc P-034 · VinaVoice

> Viết lại toàn bộ ngày 30/08/2026 từ mã nguồn đang chạy. Mọi con số trong bộ tài liệu này
> đều đối chiếu được với một file cụ thể — chỗ nào chưa đo thì ghi rõ là chưa đo.

**Hệ thống làm gì:** biến lời nói trong cuộc họp thành dữ liệu có cấu trúc dùng được — bản
chép lời có mốc thời gian, các `fact` gắn trích dẫn, bản tóm tắt, và biên bản Word điền sẵn.

---

## Bản đồ một trang

```
NGƯỜI DÙNG
    │
    ├─ Tải file MP3 ─────────────► audio_jobs ──┐
    ├─ Họp trực tuyến (LiveKit) ─► meetings ────┤
    └─ Nhắn tin / voice ─────────► messages ────┤
                                                 │
                          ┌──────────────────────┘
                          ▼
              PhoWhisper (GPU Modal) + diarization
                          │
                          ▼  transcript_segments  (start_ms/end_ms — đơn vị trích dẫn)
                          │
              Curator ── Risk Assessor V2.3 quyết định gọi hay không
                          │
                          ▼
              Agent graph: Analyst → Critic → Highlighter
                                   └─► Fact Extractor
                          │
                          ▼
              facts (embed cái NÀY) + summary_items + citations
                          │
        ┌─────────────────┼──────────────────┐
        ▼                 ▼                  ▼
   Chat RAG          Biên bản Word      Nghe lại đúng giây
```

## Mục lục

### Kiến trúc hiện tại

| # | Tài liệu | Trả lời câu hỏi |
|---|---|---|
| 01 | [Tổng quan hệ thống](01-tong-quan-he-thong.md) | Ranh giới, các luồng chính, cái gì chạy ở đâu |
| 02 | [Luồng ghi — từ âm thanh tới fact](02-luong-ghi.md) | Upload/họp → transcript → fact, ai gọi ai |
| 03 | [Trích dẫn nguồn](03-trich-dan-nguon.md) | Vì sao mọi câu AI nói đều lần về được câu gốc |
| 04 | [Multi-agent](04-multi-agent.md) | 5 node, thứ tự, node nào hỏng thì sao |
| 05 | [RAG & truy hồi](05-rag-va-truy-hoi.md) | Embed cái gì, hybrid + RRF + rerank, 4 lớp bộ nhớ |
| 06 | [Lưu trữ & schema](06-luu-tru-va-schema.md) | 27 bảng, cái nào là nguồn sự thật |
| 07 | [Triển khai](07-trien-khai.md) | Render, VPS, Modal, CI/CD, biến môi trường |
| 08 | [Chất lượng & rủi ro](08-chat-luong-va-rui-ro.md) | Đo bằng gì, chỗ nào còn yếu |
| 09 | [Mô hình tự finetune](09-mo-hinh-tu-finetune.md) | 3 model Qwen đang chạy + router |
| 10 | [Họp trực tuyến & streaming](10-hop-truc-tuyen.md) | LiveKit, phụ đề trực tiếp, ghi âm |
| 11 | [Hạn chế & hướng mở rộng](11-han-che-va-huong-mo-rong.md) | Biết mà chưa làm |
| 12 | [Tiến độ dự án](12-tien-do-du-an.md) | Xong gì, đang làm gì |

### Nhật ký đo đạc (không phải kiến trúc — giữ nguyên làm bằng chứng)

`13`–`21` là các báo cáo tối ưu có số đo thật, không tái tạo được từ code. **Không sửa.**

| # | Nội dung |
|---|---|
| [13](13-toi-uu-diarization-bottleneck.md) | Nút cổ chai diarization |
| [14](14-tang-do-chinh-xac-phowhisper.md) · [15](15-tong-ket-toi-uu-phowhisper.md) | Tăng độ chính xác PhoWhisper |
| [16](16-chan-doan-audio-hop-that.md) | Chẩn đoán audio họp thật |
| [17](17-toi-uu-nhan-dang-nguoi-noi.md) | Nhận dạng người nói |
| [18](18-chuan-hoa-transcript-va-dau-cau.md) | Chuẩn hoá transcript & dấu câu |
| [19](19-toi-uu-toc-do-stt.md) | Tốc độ STT |
| [20](20-tu-dong-dien-bien-ban.md) | Tự động điền biên bản |
| [21](21-kien-truc-production.md) | Sơ đồ production |

Sơ đồ Mermaid: [`diagrams/`](diagrams/README.md)

---

## Ba quyết định định hình toàn bộ hệ thống

**1. Đơn vị của RAG là `fact`, không phải chunk văn bản.**
Không có tham số "chunk size". Ranh giới do LLM chia theo ngữ nghĩa. Lý do và đánh đổi:
[05](05-rag-va-truy-hoi.md).

**2. Mọi thứ AI sinh ra đều phải chỉ được về câu gốc.**
`citations` nối fact/summary về đúng `transcript_segments` và đúng mili-giây. Không có
trích dẫn thì không hiển thị. Chi tiết: [03](03-trich-dan-nguon.md).

**3. Chỗ nào dữ liệu đã tất định thì giữ tất định.**
`MinutesFieldResolver` điền biên bản bằng SQL thuần, không gọi LLM — vì
`SELECT * FROM facts WHERE type='decision'` **chính là** mục "Các quyết định". Thêm LLM vào
đó chỉ thêm đúng một thứ: khả năng bịa.

---

## Đọc theo mục đích

| Bạn muốn | Đọc |
|---|---|
| Hiểu hệ thống trong 10 phút | 01 → bản đồ trên |
| Sửa bug luồng xử lý audio | 02 → 04 |
| Sửa chất lượng câu trả lời chat | 05 |
| Thêm/đổi bảng | 06 |
| Deploy hoặc sửa hạ tầng | 07 |
| Đụng vào model Qwen | 09 + `Finetune/MODEL_REGISTRY.md` |
