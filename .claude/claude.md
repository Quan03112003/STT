# Claude.md — Dự án Meeting & Messaging AI Platform (Phase 1)

> Tài liệu này mô tả phạm vi, kiến trúc và các quyết định kỹ thuật đã chốt cho **Phase 1**.
> Mục tiêu: dùng làm ngữ cảnh (context) khi phát triển với Claude Code / Claude Cowork.

---

## 1. Tổng quan dự án

Nền tảng web kết hợp giao tiếp nhóm và AI hỗ trợ công việc, gồm 2 phase:

- **Phase 1 (hiện tại)**: Auth, Dashboard với 4 module — Tóm tắt cuộc họp từ MP3, Nhắn tin, Lập kế hoạch AI, Cuộc họp trực tuyến realtime có AI take note.
- **Phase 2 (chưa làm)**: mở rộng sau, KHÔNG nằm trong phạm vi hiện tại. Không tự ý implement các tính năng ngoài phạm vi Phase 1 bên dưới (ví dụ: chia sẻ màn hình nâng cao, phân tích sentiment, đa ngôn ngữ giao diện, phân quyền theo vai trò trong từng nhóm, tìm kiếm ngữ nghĩa toàn bộ lịch sử...).

Giao diện: **thuần tiếng Việt**, không cần i18n đa ngôn ngữ ở Phase 1.

---

## 2. Tech Stack

| Thành phần | Lựa chọn | Ghi chú |
|---|---|---|
| Backend | FastAPI | Python, async |
| Frontend | Next.js | |
| Database | PostgreSQL (Neon) | ưu tiên dịch vụ online |
| Cache / Pub-Sub / Queue broker | Redis | dùng cho Celery/RQ + WebSocket scaling |
| Background job queue | Celery hoặc RQ (chọn RQ nếu muốn đơn giản hơn) | xử lý STT, tóm tắt, note meeting |
| Realtime | WebSocket (FastAPI WebSocket) | chat, presence, live meeting note |
| STT (Speech-to-Text) | PhoWhisper (VinAI, self-host) | model ASR fine-tune cho tiếng Việt, **miễn phí**; chạy trên background worker, không giới hạn 25MB/request như Whisper API |
| LLM Provider | OpenRouter | dùng cho tóm tắt, chatbot, lập kế hoạch, note meeting |
| Object storage (audio) | Cloudflare R2 | xem lý do chọn ở mục 6 |
| WebRTC (meeting) | Đề xuất: LiveKit (self-host hoặc LiveKit Cloud) | **quyết định cuối cùng khi bắt đầu module Meeting** — vì đây là hạng mục làm sau cùng |
| Deploy | Render | backend + frontend + background workers |
| Vector DB | pgvector (extension của Postgres) | **Phase 1: bật `CREATE EXTENSION vector` sẵn** nhưng CHƯA embedding dữ liệu; pipeline embedding/tìm kiếm ngữ nghĩa để Phase 2 |

---

## 3. Authentication

- Đăng ký / đăng nhập bằng email + mật khẩu
- **JWT**: access token (thời gian sống ngắn, ví dụ 15 phút) + refresh token (dài hơn, ví dụ 7-30 ngày)
- **Refresh token lưu trong httpOnly cookie** (Secure, SameSite=Strict/Lax) — không lưu localStorage để tránh XSS đánh cắp token
- Access token trả về trong response body, frontend giữ trong memory (không localStorage)
- **OAuth2 Google login**: flow authorization code chuẩn — backend nhận code, đổi lấy token từ Google, tạo/liên kết user, phát JWT pair riêng của hệ thống
- **Phân quyền**: 2 role — `admin` (quản trị hệ thống) và `user` (người dùng thường). Phase 1 chỉ cần phân quyền ở cấp hệ thống, chưa cần phân quyền chi tiết trong từng nhóm chat (ví dụ owner/member) — để Phase 2.

---

## 4. Thứ tự triển khai đề xuất (build order)

> **Quan trọng: module Cuộc họp (Meeting) phải làm SAU CÙNG** — đây là hạng mục phức tạp kỹ thuật nhất (WebRTC) và Lập kế hoạch cần dữ liệu sẵn có từ Nhắn tin/Tóm tắt trước.

1. **Authentication** (JWT + Google OAuth2 + phân quyền)
2. **Nhắn tin** — text trước, sau đó voice message; kèm AI riêng theo nhóm và chatbot bên phải
3. **Tóm tắt cuộc họp từ MP3** — upload, transcribe, tóm tắt text + audio
4. **Lập kế hoạch AI** — dựa trên dữ liệu đã có từ bước 2 và 3
5. **Cuộc họp realtime** (WebRTC) + AI take note trực tiếp — làm sau cùng

---

## 5. Chi tiết tính năng

### 5.1 Tóm tắt cuộc họp từ file MP3

- Upload file mp3, giới hạn kỹ thuật: tối đa ~500MB / ~4 giờ audio (đủ cho hầu hết cuộc họp thực tế)
- **Xử lý bất đồng bộ** (background job qua Celery/RQ + Redis) — không xử lý đồng bộ trong request vì file dài mất nhiều thời gian
- STT dùng **PhoWhisper (self-host trên worker)** — không còn giới hạn cứng 25MB như Whisper API. Tuy vậy vẫn nên **chia file thành các đoạn nhỏ** (theo thời gian, ví dụ mỗi 10-15 phút) để giảm tải RAM/cho phép xử lý song song, sau đó **ghép lại transcript theo timestamp**
- Ngôn ngữ: **thuần tiếng Việt, ưu tiên xử lý tốt giọng địa phương**. PhoWhisper vốn fine-tune riêng cho tiếng Việt nên nền tảng tốt hơn Whisper gốc; vẫn nên thêm **bước hậu xử lý bằng LLM (qua OpenRouter)** để làm sạch/sửa lỗi transcript trước khi tóm tắt
- **Phân công**: bước voice-to-text (STT) do **Tiến** phụ trách — fine-tune PhoWhisper trên tập dữ liệu **ViMD** để cải thiện độ chính xác cho giọng địa phương/tiếng Việt. Bước tóm tắt (LLM/SLM, xem mục 9) làm **sau khi** có transcript đầu ra từ bước này — tức phụ thuộc dữ liệu/kết quả do Tiến bàn giao, không làm song song độc lập.
- Kết quả trả về gồm 2 dạng:
  - **Tóm tắt dạng text**: LLM đọc transcript (có timestamp) → tóm tắt ý chính
  - **Tóm tắt dạng giọng nói**: KHÔNG dùng TTS tổng hợp giọng mới, mà **cắt trực tiếp các đoạn audio quan trọng từ file gốc** (dùng ffmpeg cắt theo timestamp mà LLM xác định là đoạn chính) để tạo bản audio highlight ngắn hơn
- Trạng thái xử lý cần hiển thị cho người dùng (đang xử lý / hoàn tất / lỗi)

### 5.2 Nhắn tin

- Nhắn tin **cá nhân** và **theo nhóm**
- 2 loại tin nhắn: **text** và **voice**
- **Nhóm chat**: người dùng tự tạo nhóm và mời thành viên vào (chưa cần phân quyền owner/member chi tiết ở Phase 1)
- **Mỗi nhóm có 1 AI riêng** hỗ trợ, ngữ cảnh AI giới hạn trong lịch sử hội thoại của nhóm đó
- **Chatbot bên phải màn hình**: là **trợ lý AI riêng biệt, độc lập** với AI của từng nhóm — trợ lý tổng quát trên toàn dashboard
- Mỗi tin nhắn có thể **chọn để yêu cầu AI tóm tắt riêng tin nhắn đó** (áp dụng cho cả text và voice message)
- Realtime qua **WebSocket**; dùng **Redis pub/sub** để scale khi có nhiều server instance
- Voice message: transcribe qua PhoWhisper để làm dữ liệu đầu vào cho tóm tắt/tìm kiếm sau này

### 5.3 Lập kế hoạch

- AI tự động đề xuất kế hoạch dựa trên dữ liệu từ: nội dung cuộc họp đã tóm tắt (5.1) + tin nhắn text/voice người dùng đã gửi (5.2)
- Cần có UI cho phép người dùng xem/chỉnh sửa kế hoạch AI đề xuất trước khi áp dụng (không tự động hoá hoàn toàn)

### 5.4 Cuộc họp (Meeting) — làm sau cùng

- Video call kiểu Zoom rút gọn — đề xuất dùng **LiveKit** (SFU mã nguồn mở, hỗ trợ tốt WebSocket signaling) thay vì tự build WebRTC từ đầu, nhưng quyết định cuối cùng chốt khi bắt đầu implement module này
- **AI take note real-time trong lúc họp đang diễn ra** (không phải xử lý sau khi họp xong) — nghĩa là cần luồng audio streaming liên tục vào STT + LLM trong lúc họp
- Ghi âm cuộc họp lưu lại vào object storage (mục 6) để có thể xem lại/tóm tắt bổ sung sau

---

## 6. Lưu trữ file (audio gốc + ghi âm cuộc họp)

**Đề xuất: Cloudflare R2**

Lý do:
- Tương thích API với S3 (dễ code, dễ dùng lại SDK S3 nếu sau này đổi)
- **Miễn phí phí egress** — quan trọng vì audio sẽ được phát lại nhiều lần bởi người dùng, AWS S3 tính phí mỗi lần tải xuống sẽ đội chi phí nhanh với use case nghe lại audio
- Free tier rộng rãi (10GB lưu trữ, hàng triệu request/tháng miễn phí), phù hợp ngân sách dự án nhóm
- Không dùng ổ đĩa server (Render) để lưu audio vì không đảm bảo bền vững qua các lần redeploy

---

## 7. Các quyết định kỹ thuật đã chốt (tóm tắt nhanh)

- Refresh token → httpOnly cookie
- Phân quyền: admin/user (cấp hệ thống)
- STT: **PhoWhisper (self-host, miễn phí, tiếng Việt)**, có bước hậu xử lý LLM sửa lỗi giọng địa phương
- pgvector: **bật extension ngay Phase 1**, nhưng CHƯA embedding dữ liệu (pipeline để Phase 2)
- Theo dõi chi phí: có bảng **`usage_logs` tối giản (chỉ logging** STT/OpenRouter), chưa làm dashboard/cảnh báo
- Tóm tắt giọng nói = cắt đoạn gốc, không tổng hợp giọng mới
- Realtime: WebSocket + Redis pub/sub (KHÔNG dùng Kafka ở Phase 1 — xem lý do bên dưới)
- Mỗi nhóm chat có AI riêng; chatbot bên phải là AI riêng biệt, độc lập
- AI take note: real-time trong lúc họp
- LLM: OpenRouter
- Object storage: Cloudflare R2
- Deploy: Render
- Giao diện: thuần tiếng Việt
- **Module Meeting làm sau cùng trong roadmap**

**Vì sao chưa dùng Kafka ở Phase 1**: Kafka phù hợp khi cần nhiều consumer độc lập đọc lại cùng một luồng sự kiện ở quy mô lớn, kèm chi phí vận hành cluster (không hợp với triển khai trên Render — nền tảng PaaS đơn giản). Ở quy mô Phase 1, Redis (broker cho Celery/RQ + pub/sub cho WebSocket) đáp ứng đủ nhu cầu realtime và xử lý nền với chi phí vận hành thấp hơn nhiều. Cân nhắc lại Kafka ở Phase 2 nếu cần pipeline phân tích dữ liệu quy mô lớn.

---

## 8. Việc còn cần quyết định trước/trong khi code

- ~~RQ hay Celery cho background job?~~ → **ĐÃ CHỐT: RQ** — đã xây và chạy được end-to-end (upload → R2 → STT → tóm tắt), thay `BackgroundTasks`. Chi tiết + việc còn tồn: [`docs/architecture/12-tien-do-du-an.md`](../docs/architecture/detail/12-tien-do-du-an.md) §1
- ~~Có cần pgvector ngay ở Phase 1?~~ → **ĐÃ CHỐT**: bật extension Phase 1, chưa embedding dữ liệu (pipeline để Phase 2)
- Giới hạn số thành viên tối đa/nhóm chat? — *còn mở (chỉ là validation ở service, không đổi schema)*
- Giới hạn số người tham gia/cuộc họp (ảnh hưởng lựa chọn LiveKit self-host vs cloud)? — *còn mở*
- ~~Cơ chế theo dõi chi phí Whisper/OpenRouter?~~ → **ĐÃ CHỐT**: bảng `usage_logs` tối giản (chỉ logging), chưa cần cảnh báo/giới hạn
- *(Mới)* Chi phí compute PhoWhisper self-host: cần GPU để chạy nhanh — cân nhắc worker có GPU hay chấp nhận chậm trên CPU khi deploy Render
- *(Mới)* Tự host SLM (Qwen 1.5B-3B) thay OpenRouter cho bước tóm tắt — xem chi tiết mục 9, **còn ở giai đoạn thử nghiệm, chưa chốt thay thế production**

---

## 9. Định hướng thử nghiệm: Tự host SLM cho bước tóm tắt (thay OpenRouter)

> Trạng thái: **ý tưởng đang cân nhắc, CHƯA chốt**. Chỉ áp dụng cho bước tóm tắt text sau STT (mục 5.1), không thay OpenRouter ở các chỗ khác (chatbot, lập kế hoạch, AI take note) trừ khi thử nghiệm thành công và có quyết định mở rộng riêng.

### 9.1 Ràng buộc hạ tầng

- Render **không có GPU instance** → SLM chỉ chạy được bằng CPU inference (quantize GGUF, Q4_K_M, qua llama.cpp/llama-cpp-python)
- Nếu triển khai, SLM phải chạy trên **RQ worker/queue riêng**, tách khỏi worker đang chạy PhoWhisper, để tránh tranh chấp RAM/CPU khi nhiều job chạy song song
- Vì là job bất đồng bộ (không realtime), độ trễ CPU vài chục giây–vài phút/bản tóm tắt là chấp nhận được

### 9.2 Model nền đề xuất

- **Qwen2.5-3B-Instruct** hoặc **Qwen2.5-1.5B-Instruct** làm base để fine-tune (multilingual, hỗ trợ tiếng Việt tốt trong nhóm SLM hiện có, cộng đồng lớn, dễ tìm/tạo GGUF quantize)
- Cân nhắc thêm: ViT5 (860M, encoder-decoder, huấn luyện riêng cho tóm tắt tiếng Việt, rất nhẹ nhưng yếu hơn ở việc hiểu hội thoại nhiều người nói)

### 9.3 Luồng huấn luyện (distillation từ OpenRouter)

1. **Sinh dữ liệu (offline, một lần/định kỳ)**: transcript sau PhoWhisper → gửi qua OpenRouter (model đang dùng) → lưu lại cặp (transcript, tóm tắt) làm nhãn huấn luyện
2. **Fine-tune (offline, trên Google Colab)**: LoRA/QLoRA trên Qwen2.5 base, dùng bộ cặp dữ liệu trên. Free tier T4 (15GB VRAM) đủ cho QLoRA 1.5B-3B; nếu dataset lớn/nhiều epoch cân nhắc Colab Pro
3. **Merge + quantize**: merge LoRA adapter vào base weights → quantize GGUF (Q4_K_M) để chạy CPU
4. **Serving (production)**: transcript → gửi thẳng tới Qwen fine-tune tự host trên RQ worker riêng, không qua OpenRouter nữa

### 9.4 Yêu cầu dữ liệu

- Cần tập transcript **đa dạng** (cuộc họp ngắn/dài, ít/nhiều người nói, nhiều chủ đề) — chất lượng/đa dạng quan trọng hơn số lượng thuần
- Tách 10-20% làm tập validation (không đưa vào train) để so sánh output Qwen fine-tune vs OpenRouter gốc trên cùng input

### 9.5 Giới hạn cần lưu ý

- Chất lượng Qwen fine-tune về lý thuyết **không vượt được "giáo viên" OpenRouter** — chỉ là học bắt chước, dễ kém hơn hẳn với input lệch xa phân bố dữ liệu train (giọng địa phương lạ, chủ đề chưa gặp)
- Nếu OpenRouter model có lỗi/hallucination hệ thống, Qwen fine-tune sẽ thừa hưởng lỗi đó
- Cần quy trình **retrain định kỳ** khi dữ liệu mới tích lũy hoặc chất lượng giảm dần — không phải train một lần là xong

### 9.6 Điều kiện để chuyển từ thử nghiệm sang production

- Benchmark chất lượng tóm tắt Qwen fine-tune vs OpenRouter trên tập validation phải ở mức chấp nhận được
- Thời gian xử lý thực tế trên CPU Render (worker riêng) phải nằm trong ngưỡng chấp nhận cho UX "đang xử lý / hoàn tất"
- Chi phí tiết kiệm được (giảm gọi OpenRouter cho bước tóm tắt) phải bù được công sức vận hành thêm (quản lý version model, retrain định kỳ, theo dõi drift)

