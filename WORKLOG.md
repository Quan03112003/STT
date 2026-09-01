# Worklog — Team P034

> Nhật ký tổng hợp công việc của dự án P-034 — VinaVoice.
>
> Nguồn: [Nhật Ký làm Việc](https://docs.google.com/document/d/1b8TO4D0x-DYTsLzvJoaJZc__IhPKWw8KCz_Sfybv7H8/edit), cập nhật ngày 29/08/2026. Tài liệu nguồn không ghi ngày và số giờ cho từng nhiệm vụ, vì vậy nhật ký được tổ chức theo giai đoạn và để trống cột thời gian.

---

## Phase 1 — Xây dựng nền tảng

| Thành viên | Công việc / nhiệm vụ | Trạng thái | Kết quả / đầu ra | Thời gian |
|---|---|---|---|---|
| Hoàng Minh Quân | Nâng cấp, hoàn thiện giao diện website; kết nối giao diện phòng họp với hệ thống; kiểm thử luồng tạo/tham gia và xử lý nội dung cuộc họp; tìm kiếm biên bản mẫu và tạo dataset. | ✅ Hoàn thành | Giao diện website và phòng họp đã được chỉnh sửa, kết nối; đã tìm kiếm biên bản mẫu và tạo dataset. | — |
| Phan Trọng Tiến | Dựng pipeline STT tiếng Việt bằng PhoWhisper và sherpa-onnx; tối ưu tốc độ; sửa lỗi tách người nói; chuẩn hóa transcript; thêm hotword/từ điển; xây dựng Fact Extractor và Chat RAG có trích dẫn; triển khai hệ thống lên Render. | ✅ Hoàn thành | Pipeline chạy từ 05/08 và được tối ưu liên tục; thời gian xử lý file họp 28 phút giảm từ 17:36 xuống 7:34 rồi 6:59; ngưỡng phân tách người nói tăng từ 0,72 lên 0,80; các chức năng chuẩn hóa, hotword, Fact Extractor và RAG đã hoạt động. | — |
| Thắng | Phát triển full-stack cho role Admin; phát triển backend và frontend cho role User (trừ module meeting); quản lý tài liệu trên Cloudflare R2; tìm kiếm biên bản mẫu, tạo golden dataset và đo benchmark. | ✅ Hoàn thành | Hoàn thành các chức năng và giao diện phía Admin và các phần đã đảm nhiệm phía User; hỗ trợ quản lý dữ liệu upload lên cloud. | — |
| Nguyễn Xuân Hùng | PM/Leader; thiết kế kiến trúc và phát triển toàn bộ Multi-Agent, luồng AI end-to-end; cải thiện RAG bằng BM25 + Dense, RRF, rerank và grounding; tích hợp phòng họp; phát triển AI chat/transcript; phân chia nhiệm vụ, review và tích hợp module. | ✅ Hoàn thành | Hoàn thiện nền tảng Multi-Agent/RAG và hỏi đáp có căn cứ; đưa dữ liệu phòng họp vào pipeline tóm tắt, hỏi đáp và trích xuất facts; kiến trúc sẵn sàng cho streaming, autofill và fine-tune ở Phase 2. | — |

**Tổng kết Phase 1:** Nhóm đã hoàn thành nền tảng sản phẩm gồm giao diện, backend, quản lý dữ liệu, pipeline STT tiếng Việt, Multi-Agent/RAG và luồng xử lý dữ liệu cuộc họp. Hệ thống đủ ổn định để chuyển sang tối ưu streaming, bảo mật, autofill và fine-tune.

---

## Phase 2 — Hoàn thiện, tối ưu và triển khai

| Thành viên | Công việc / nhiệm vụ | Trạng thái | Kết quả / đầu ra | Thời gian |
|---|---|---|---|---|
| Hoàng Minh Quân | Nghiên cứu streaming transcript realtime; kết nối và kiểm thử luồng audio → STT → transcript; phát triển Silence Handling. | ✅ Hoàn thành | Đã triển khai và kiểm thử bước đầu streaming realtime và Silence Handling, tiến độ khoảng 30%. Tiến độ bị hạn chế do việc gia đình. | — |
| Phan Trọng Tiến | Chuyển hệ thống từ Render sang VPS; xử lý sự cố mã độc ClickFix; nâng Next.js 15.5.2 lên 15.5.24 và tăng cường bảo mật; cải thiện màn soát transcript; tự động điền biên bản theo Nghị định 30/2020. | ✅ Hoàn thành | Điều tra được cơ chế lợi dụng trường `digest` của Next.js; bổ sung hướng xử lý thiếu log truy vết; tự chuyển mẫu upload sang `.docx`; cấu hình Caddy tự động HTTPS; cải thiện HITL để tô đúng chữ nhận sai. | — |
| Thắng | Thu thập dữ liệu họp Zoom; hoàn thiện các phần mềm phát sinh; hỗ trợ cải tiến bảo mật; phát triển thu âm, chuyển giọng nói và phân biệt người nói realtime cho họp offline. | ✅ Hoàn thành | Đã thu thập 10 cuộc họp, chuyển sang `.mp3` và đưa vào hệ thống kiểm thử; bổ sung một số tính năng và cải thiện prompt. Tính năng realtime đã có bản thử nhưng chất lượng còn hạn chế do GPU. | — |
| Nguyễn Xuân Hùng | Fine-tune và đánh giá QueryRewriter, TemplateParser, Risk Assessor; xây dựng live ASR/VAD và transcript chuẩn; phát triển AI Autofill có guard; tích hợp Redis/RQ, Modal, CI/CD/deploy; review/merge và sửa lỗi end-to-end. | ✅ Hoàn thành | Ba agent được huấn luyện, benchmark và đóng gói theo hướng production; streaming và transcript ổn định hơn; autofill có kiểm chứng evidence; các nhánh tính năng được tích hợp để phục vụ demo/release. | — |

**Tổng kết Phase 2:** Nhóm tập trung hoàn thiện sản phẩm, triển khai hạ tầng, xử lý sự cố bảo mật, nâng chất lượng transcript realtime, phát triển autofill và đóng gói các agent. Các hạng mục chính đã được tích hợp; streaming realtime và một số tính năng do Thắng phụ trách vẫn cần tiếp tục tối ưu.

---

## Tổng hợp tỷ lệ đóng góp

| STT | Thành viên | Tỷ lệ | Căn cứ chính |
|---:|---|---:|---|
| 1 | Hoàng Minh Quân | 5% | Giao diện website, tích hợp phòng họp, kiểm thử, dataset và streaming realtime bước đầu. |
| 2 | Phan Trọng Tiến | 30% | STT/diarization, tối ưu transcript, Fact Extractor/RAG, DevOps, bảo mật và autofill biên bản. |
| 3 | Thắng | 25% | Full-stack Admin/User, Cloudflare R2, dataset/benchmark, dữ liệu kiểm thử và hỗ trợ hoàn thiện sản phẩm. |
| 4 | Nguyễn Xuân Hùng | 40% | PM/Leader, kiến trúc Multi-Agent/RAG, streaming, AI Autofill, fine-tune ba agent, tích hợp và review/merge. |
|  | **Tổng** | **100%** |  |

---

**Ngày tổng hợp:** 29/08/2026 — **Người tổng hợp theo tài liệu nguồn:** Nguyễn Xuân Hùng
