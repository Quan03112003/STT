# Weekly Journal — Team P034

> Nhật ký theo giai đoạn của dự án P-034 — VinaVoice.
>
> Nguồn: [Nhật Ký làm Việc](https://docs.google.com/document/d/1b8TO4D0x-DYTsLzvJoaJZc__IhPKWw8KCz_Sfybv7H8/edit). Tài liệu chỉ xác định Phase 1 và Phase 2, không cung cấp ngày bắt đầu/kết thúc từng tuần. Vì vậy các kỳ dưới đây được giữ theo phase để tránh suy diễn thời gian.

---

## Kỳ 1 — Phase 1: Xây dựng nền tảng

### Mục tiêu

- [x] Xây dựng giao diện website và các chức năng nền tảng cho Admin/User.
- [x] Kết nối phòng họp với backend và pipeline xử lý nội dung.
- [x] Xây dựng pipeline STT tiếng Việt, diarization và chuẩn hóa transcript.
- [x] Xây dựng kiến trúc Multi-Agent/RAG và luồng AI end-to-end.
- [x] Thu thập biên bản mẫu, tạo dataset/golden dataset và chuẩn bị benchmark.

### Đã hoàn thành

- Hoàn thiện giao diện website, các chức năng Admin và phần lớn chức năng User.
- Tích hợp giao diện phòng họp với các chức năng hệ thống và kiểm thử luồng tạo/tham gia cuộc họp.
- Dựng pipeline STT bằng PhoWhisper + sherpa-onnx; giảm thời gian xử lý file họp 28 phút từ 17:36 xuống 6:59.
- Cải thiện phân tách người nói, chuẩn hóa transcript, bổ sung hotword và từ điển thuật ngữ.
- Hoàn thiện Fact Extractor và Chat RAG theo từng file, có trích dẫn mốc thời gian.
- Xây dựng Multi-Agent/RAG với BM25 + Dense, RRF, rerank, citation và grounding.
- Đưa dữ liệu phòng họp vào pipeline AI để tóm tắt, hỏi đáp và trích xuất facts.
- Quản lý tài liệu trên Cloudflare R2 và triển khai phiên bản đầu lên Render.

### Khó khăn và cách xử lý

| Khó khăn | Cách xử lý | Kết quả |
|---|---|---|
| Xử lý STT cho cuộc họp dài còn chậm. | Tối ưu liên tục pipeline PhoWhisper + sherpa-onnx. | Thời gian xử lý giảm từ 17:36 xuống 7:34 rồi 6:59 cho file họp 28 phút. |
| Một người nói bị tách nhầm thành hai. | Điều chỉnh ngưỡng phân tách từ 0,72 lên 0,80. | Cải thiện độ ổn định của diarization. |
| Transcript thiếu dấu câu, viết hoa và thuật ngữ chuyên môn. | Chuẩn hóa hậu xử lý, bổ sung hotword và từ điển cuộc họp. | Transcript dễ đọc và nhận diện thuật ngữ tốt hơn. |
| Các module frontend, backend và AI cần vận hành đồng bộ. | Phân chia nhiệm vụ, review thiết kế và tích hợp theo kiến trúc chung. | Hình thành luồng xử lý cuộc họp end-to-end ổn định. |

### Bài học

- Tối ưu pipeline cần đo bằng dữ liệu thực tế; số liệu trước/sau giúp xác nhận hiệu quả thay đổi.
- Hotword và từ điển theo miền mang lại cải thiện rõ rệt cho STT tiếng Việt trong ngữ cảnh cuộc họp.
- Citation và grounding cần được thiết kế ngay trong RAG để kết quả hỏi đáp có thể kiểm chứng.
- Việc thống nhất kiến trúc và review tích hợp sớm giúp giảm lỗi khi ghép các module của nhiều thành viên.

### Trọng tâm kỳ tiếp theo

- [ ] Phát triển streaming transcript realtime và Silence Handling.
- [ ] Fine-tune, benchmark và đóng gói các agent.
- [ ] Phát triển AI Autofill biên bản có kiểm chứng nguồn.
- [ ] Hoàn thiện bảo mật, CI/CD và hạ tầng triển khai.

---

## Kỳ 2 — Phase 2: Hoàn thiện và triển khai

### Mục tiêu

- [x] Fine-tune và đánh giá QueryRewriter, TemplateParser và Risk Assessor.
- [x] Hoàn thiện AI Autofill biên bản/hợp đồng với guard chống điền sai.
- [x] Triển khai hệ thống lên VPS và tăng cường bảo mật.
- [x] Tích hợp các nhánh tính năng, sửa lỗi end-to-end và chuẩn bị demo/release.
- [ ] Hoàn thiện streaming realtime, Silence Handling và phân biệt người nói cho họp offline.

### Đã hoàn thành

- Huấn luyện, benchmark và đóng gói ba agent theo hướng production.
- Cải thiện live ASR/VAD, transcript ổn định và luồng STT + diarization chuẩn.
- Phát triển autofill có kiểm chứng evidence, hỗ trợ biên bản theo Nghị định 30/2020.
- Chuyển hệ thống từ Render sang VPS; cấu hình Caddy tự động HTTPS.
- Xử lý sự cố mã độc ClickFix, nâng Next.js từ 15.5.2 lên 15.5.24 và cải thiện bảo mật.
- Cải thiện màn soát transcript để tô đúng chữ nhận sai thay vì tô cả đoạn.
- Thu thập 10 cuộc họp Zoom, chuyển sang `.mp3` và đưa vào hệ thống kiểm thử.
- Tích hợp Redis/RQ, Modal, CI/CD/deploy; review, merge và xử lý conflict giữa các nhánh.

### Khó khăn và cách xử lý

| Khó khăn | Cách xử lý | Kết quả |
|---|---|---|
| Trang web bị chèn mã độc ClickFix và thiếu log để truy vết IP. | Điều tra cơ chế khai thác trường `digest`, nâng phiên bản Next.js và tăng cường bảo mật/hạ tầng. | Sự cố được xử lý; hệ thống được chuyển sang VPS và bổ sung HTTPS tự động. |
| Streaming realtime và Silence Handling chưa ổn định. | Kiểm thử luồng audio → STT → transcript và triển khai từng phần. | Có bản chạy thử, đạt khoảng 30%; cần tiếp tục hoàn thiện. |
| Realtime speech/diarization cho họp offline bị giới hạn bởi GPU. | Thu thập thêm dữ liệu thực tế, cải thiện prompt và thử nghiệm các tính năng theo từng bước. | Đã có kết quả ban đầu nhưng chất lượng chưa đạt mục tiêu. |
| Nhiều nhánh tính năng phát sinh conflict khi tích hợp. | Review/merge tập trung, sửa lỗi end-to-end và kiểm tra lại luồng tổng thể. | Các module chính vận hành đồng bộ hơn, sẵn sàng cho demo/release. |

### Bài học

- Bảo mật phải đi cùng logging và khả năng truy vết; thiếu log làm giảm hiệu quả ứng cứu sự cố.
- Streaming cần được đánh giá đồng thời về độ trễ, độ ổn định transcript, VAD và diarization.
- Autofill tài liệu cần evidence và guard nghiệp vụ để giảm lỗi điền sai ngữ nghĩa.
- Benchmark và đóng gói production là bước bắt buộc để biến mô hình thử nghiệm thành thành phần có thể tích hợp.

### Công việc còn lại

- [ ] Hoàn thiện 70% còn lại của streaming realtime và Silence Handling.
- [ ] Tối ưu chất lượng phân biệt người nói realtime trong điều kiện GPU hạn chế.
- [ ] Hoàn thiện các tính năng đang mock và kiểm thử lại với 10 cuộc họp đã thu thập.
- [ ] Tiếp tục hardening bảo mật, bổ sung logging phục vụ truy vết sự cố.
- [ ] Chạy kiểm thử tổng thể và chốt chất lượng cho bản demo/release.

---

## Tổng kết nhóm

Team P034 đã xây dựng được hệ thống VinaVoice với các thành phần chính: giao diện quản trị/người dùng, phòng họp, STT tiếng Việt, diarization, transcript, Multi-Agent/RAG, Fact Extractor, autofill tài liệu và hạ tầng triển khai. Phase 1 tập trung dựng nền tảng; Phase 2 chuyển sang tối ưu realtime, fine-tune agent, bảo mật và tích hợp sản phẩm. Tại mốc cập nhật 29/08/2026, phần lớn hạng mục cốt lõi đã hoàn thành; streaming realtime và một số tính năng hỗ trợ vẫn đang được tiếp tục cải thiện.

**Ngày tổng hợp:** 29/08/2026 — **Người tổng hợp theo tài liệu nguồn:** Nguyễn Xuân Hùng
