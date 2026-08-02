

# PHẦN 1: BRIEF — PROJECT OVERVIEW (TÓM TẮT 1 TRANG)

## 1. Tên dự án

**Meeting & Messaging AI Platform** (Nền tảng Giao tiếp & Trợ lý AI cho Doanh nghiệp - Phase 1)

## 2. Vấn đề cần giải quyết (Problem Statement)

Trong môi trường doanh nghiệp hiện đại, nhân viên phải đối mặt với tình trạng quá tải thông tin từ các cuộc họp kéo dài và hàng loạt tin nhắn/voice chat trong nhóm làm việc:

* **Tốn thời gian nghe lại:** Khó nắm bắt nhanh nội dung từ các file ghi âm dài hoặc các đoạn voice message mà không phải nghe toàn bộ.
* **Mất tập trung khi họp:** Việc vừa họp vừa ghi chép (take-note) thủ công làm giảm sự tập trung vào thảo luận chuyên môn.
* **Bỏ lỡ thông tin khi vắng mặt:** Nhân viên không thể tham gia (join) cuộc họp bị mất ngữ cảnh quan trọng, phải nhờ đồng nghiệp thuật lại mất thời gian.
* **Chi phí hạ tầng AI cao & lo ngại bảo mật:** Các giải pháp chuyển đổi giọng nói (STT) cloud hiện tại chi phí cao và gây lo ngại khi gửi dữ liệu âm thanh nhạy cảm của doanh nghiệp ra máy chủ bên thứ ba.

## 3. Khách hàng / Người dùng mục tiêu (Target Audience)

* **Nhân viên văn phòng / Các nhóm làm việc nội bộ:** Các team quy mô vừa và nhỏ (khoảng **10 thành viên/nhóm chat**) cần trao đổi công việc liên tục qua text và voice message.
* **Người tham dự & tổ chức cuộc họp:** Các cuộc họp nội bộ, seminar hoặc all-hands quy mô **trên 50 người tham gia đồng thời**, cần ghi chú và tóm tắt tự động.
* **Nhân viên vắng mặt:** Những người không thể tham dự cuộc họp trực tiếp cần bản tóm tắt ý chính và audio highlight để cập nhật tiến độ công việc.

## 4. Giải pháp đề xuất (Proposed Solution)

Nền tảng giao tiếp nội bộ tích hợp AI chuyên sâu cho tiếng Việt, gồm 4 module cốt lõi trong Phase 1:

1. **Hệ thống Auth & Quản trị:** Phân quyền Admin/User, đăng nhập an toàn với JWT (httpOnly cookie) và Google OAuth2.
2. **Nhắn tin nhóm tích hợp AI:** Hỗ trợ text & voice message cho nhóm (~10 người). Mỗi nhóm có một Trợ lý AI riêng biệt theo ngữ cảnh nhóm, kèm một AI Chatbot tổng quát ở sidebar phải.
3. **Tóm tắt cuộc họp & Voice Chat thông minh:** Xử lý file ghi âm MP3 (lên đến ~500MB/4 giờ). **Đặc biệt:** Chuyển đổi giọng nói thành văn bản (STT) chạy trực tiếp tại **trình duyệt người dùng (Client-side Inference)**, sau đó LLM tóm tắt ý chính và cắt các đoạn "Audio Highlight" gốc theo timestamp.
4. **Cuộc họp trực tuyến Real-time (WebRTC) & AI Take-note:** Hỗ trợ phòng họp **>50 người tham gia**, AI tự động lắng nghe và ghi biên bản cuộc họp (take-note) theo thời gian thực ngay khi cuộc họp đang diễn ra.

## 5. Điểm khác biệt độc đáo (USP - Unique Selling Point)

* **Client-side STT Inference:** Chạy mô hình nhận dạng giọng nói tiếng Việt ngay trên trình duyệt (WebGPU/WASM), giúp **Zero-cost GPU server**, tốc độ xử lý nhanh và bảo mật tối đa âm thanh nội bộ.
* **Tóm tắt âm thanh nguyên bản (Audio Highlight):** Không dùng giọng máy đọc lại (TTS) gây thiếu tự nhiên; hệ thống tự động cắt ghép chính xác các đoạn giọng nói quan trọng của người họp từ file gốc dựa trên timestamp của LLM.
* **Trợ lý AI đa tầng:** Tách biệt giữa **AI theo ngữ cảnh từng nhóm chat** (hiểu sâu lịch sử project của nhóm) và **AI Chatbot trợ lý cá nhân** toàn trang.
* **Tối ưu 100% cho tiếng Việt:** Giao diện, ngữ cảnh và AI được tinh chỉnh để xử lý tốt tiếng Việt và giọng địa phương.

---

# PHẦN 2: PRD — PRODUCT REQUIREMENT DOCUMENT (TÀI LIỆU ĐẶC TẢ YÊU CẦU SẢN PHẨM)

## 1. Phạm vi dự án (Scope & Bounds)

* **Trong phạm vi Phase 1:**
* Authentication (Email/Pass + Google OAuth2, JWT httpOnly cookie).
* Dashboard & Nhắn tin nhóm (max ~10 người/nhóm, text + voice, AI nhóm + AI sidebar).
* Tóm tắt cuộc họp từ file MP3 (Client-side STT + LLM OpenRouter + Audio highlight).
* Lập kế hoạch AI từ lịch sử chat & tóm tắt họp.
* Cuộc họp Realtime WebRTC (>50 người, LiveKit, AI take-note trực tiếp).


* **Ngoài phạm vi Phase 1 (Đã khóa - để dành cho Phase 2):**
* Chia sẻ màn hình nâng cao, phân tích cảm xúc (sentiment analysis).
* Đa ngôn ngữ giao diện (i18n), phân quyền chi tiết trong nhóm (Owner/Member).
* Tìm kiếm ngữ nghĩa toàn bộ lịch sử bằng Vector DB (Phase 1 chỉ bật sẵn extension `pgvector` trên Postgres, chưa implement embedding pipeline).



---

## 2. Đặc tả yêu cầu chức năng (Functional Requirements - FR)

### FR-01: Authentication & Authorization (Xác thực & Phân quyền)

* **FR-01.1:** Người dùng có thể đăng ký/đăng nhập bằng Email + Mật khẩu hoặc Google OAuth2 (Authorization code flow).
* **FR-01.2:** Sử dụng JWT pair: Access Token (15 phút, lưu trong memory frontend) và Refresh Token (7-30 ngày, bắt buộc lưu trong **httpOnly, Secure, SameSite Cookie** để chống XSS).
* **FR-01.3:** Phân quyền cấp hệ thống với 2 Role: `admin` (quản trị toàn hệ thống) và `user` (người dùng tiêu chuẩn).

### FR-02: Nhắn tin & AI Trợ lý nhóm (Messaging & AI Assistant)

* **FR-02.1:** Hỗ trợ nhắn tin cá nhân (1-1) và nhắn tin theo nhóm (giới hạn khuyến nghị ~10 thành viên/nhóm).
* **FR-02.2:** Gửi tin nhắn dạng Text và Voice Message. Khi người dùng gửi Voice Message, trình duyệt chạy **Client-side Inference** để transcribe thành text ngay phía client trước/trong khi gửi lên server.
* **FR-02.3:** **AI theo nhóm:** Mỗi nhóm có 1 Bot AI trong đoạn chat, chỉ được truy cập và trả lời dựa trên ngữ cảnh (context) tin nhắn của nhóm đó.
* **FR-02.4:** **Global AI Sidebar:** Chatbot bên phải màn hình dashboard là trợ lý độc lập, không bị ảnh hưởng bởi context riêng của từng nhóm.
* **FR-02.5:** Người dùng có thể bấm vào một tin nhắn bất kỳ (text hoặc voice) và chọn tính năng *"Yêu cầu AI tóm tắt tin nhắn này"*.

### FR-03: Tóm tắt cuộc họp từ file MP3 (Offline Meeting Summarizer)

* **FR-03.1:** Cho phép upload file MP3 cuộc họp (tối đa ~500MB / thời lượng ~4 giờ).
* **FR-03.2 — Client-side STT Pipeline:**
* Khi chọn file, trình duyệt người dùng sử dụng mô hình ASR (PhoWhisper/Whisper ONNX tối ưu cho WebGPU/WASM) để dịch âm thanh thành văn bản kèm timestamp ngay tại client.
* *Fallback/Chunking:* Trình duyệt chia đoạn âm thanh (10-15 phút/đoạn) để xử lý song song trên RAM client, ghép hoàn chỉnh transcript trước khi gửi lên Backend.


* **FR-03.3 — Xử lý tóm tắt & Cắt Audio Highlight (Backend - RQ Worker):**
* Backend gửi transcript lên OpenRouter (LLM) để làm sạch lỗi nhận dạng giọng địa phương và tạo **Tóm tắt dạng văn bản**.
* LLM xác định các mốc timestamp quan trọng nhất $\rightarrow$ Worker đẩy job vào **RQ (Redis Queue)** sử dụng `ffmpeg` cắt các đoạn từ file MP3 gốc lưu trên **Cloudflare R2**, tạo thành bản **Tóm tắt dạng âm thanh (Audio Highlight)**.



### FR-04: Lập kế hoạch AI (AI Action Planner)

* **FR-04.1:** AI tổng hợp dữ liệu từ **Tóm tắt cuộc họp (FR-03)** và **Lịch sử tin nhắn quan trọng (FR-02)** để tự động tạo danh sách công việc (Action Items) và kế hoạch thực hiện.
* **FR-04.2:** Giao diện cho phép người dùng xem, chỉnh sửa, xóa hoặc bổ sung các mục trong kế hoạch trước khi chốt lưu (không tự động hóa hoàn toàn).

### FR-05: Cuộc họp trực tuyến Realtime & AI Take-note (Meeting Module - Làm sau cùng)

* **FR-05.1:** Tạo và tham gia phòng họp trực tuyến qua **LiveKit** với quy mô chịu tải **trên 50 người tham gia đồng thời (50+ participants)**.
* **FR-05.2 — Realtime AI Take-note:**
* Trong khi họp, luồng âm thanh được stream liên tục để AI ghi chép biên bản theo thời gian thực (hiển thị live-note trên màn hình cuộc họp).


* **FR-05.3:** Toàn bộ bản ghi âm cuộc họp (Audio Recording) được lưu trữ tự động lên **Cloudflare R2** sau khi kết thúc để phục vụ nghe lại hoặc tóm tắt sau.

---

## 3. Đặc tả yêu cầu phi chức năng (Non-functional Requirements - NFR)

* **NFR-01 - Client-side Performance:** Mô hình STT chạy trình duyệt cần tải tối ưu (ưu tiên dùng WebGPU, fallback về WebAssembly/CPU) không làm treo trình duyệt (UI thread không bị block nhờ chạy trên Web Worker).
* **NFR-02 - Scale & Realtime:**
* WebSocket messaging sử dụng **Redis Pub/Sub** để sẵn sàng scale ngang khi có nhiều instance server.
* LiveKit room đảm bảo độ trễ âm thanh/video dưới 200ms cho phòng họp 50+ người.


* **NFR-03 - Storage Optimization:** Sử dụng **Cloudflare R2** để lưu file MP3 gốc và file Audio Highlight vì có ưu điểm **miễn phí 100% phí egress (phí tải ra)**, tiết kiệm chi phí khi nhân viên nghe lại nhiều lần.
* **NFR-04 - Security:** Không lưu Access Token hay Refresh Token trong `localStorage`. Mọi API liên quan đến dữ liệu nhóm phải kiểm tra user có thuộc nhóm (`membership verification`) trước khi trả về dữ liệu.

---

## 4. Kiến trúc & Tech Stack đã thống nhất (Tech Stack & Architecture)

```
[ Client Browser (Next.js) ]
  ├── Web Worker: Client-side STT (PhoWhisper/ONNX WebGPU) ---> Transcribe Audio tại máy user
  └── Realtime Signaling: WebSocket (Chat) & WebRTC (LiveKit Client - >50 users)
         │
         ▼  (REST API / WebSocket / Refresh Cookie)
[ Backend Layer (Render) ]
  ├── FastAPI (Python Async)
  ├── Redis (Pub/Sub cho WebSocket + Queue Broker cho RQ)
  └── RQ Worker (Xử lý ffmpeg cắt Audio Highlight, gọi OpenRouter LLM)
         │
         ├────────────────────────────────┬──────────────────────────────┐
         ▼                                ▼                              ▼
[ Database (Neon) ]              [ Object Storage ]              [ External LLM ]
  PostgreSQL + pgvector            Cloudflare R2                   OpenRouter API
  (Bật sẵn extension)              (Lưu MP3 & Ghi âm)              (Tóm tắt, Planning, Note)

```

| Thành phần | Công nghệ được chọn | Lý do / Ghi chú cho Phase 1 |
| --- | --- | --- |
| **Backend** | **FastAPI** (Python, Async) | Xử lý tốt I/O bất đồng bộ, WebSocket và tích hợp AI. |
| **Frontend** | **Next.js** (React) | Hỗ trợ tốt Server-side Rendering & Web Workers cho Client-side STT. |
| **Database** | **PostgreSQL (Neon)** | Bật sẵn extension `pgvector` cho Phase 2. |
| **Cache / Pub-Sub** | **Redis** | Broker cho hàng đợi RQ và Pub/Sub cho WebSocket Messaging. |
| **Background Queue** | **RQ (Redis Queue)** | Đơn giản, gọn nhẹ, phù hợp xử lý cắt Audio và các job bất đồng bộ. |
| **STT Engine** | **Client-side Inference** | Chạy trực tiếp tại trình duyệt (Zero server compute cost, bảo mật). |
| **LLM Provider** | **OpenRouter** | API dùng cho Tóm tắt, AI Nhóm, Global Chatbot, Take-note. |
| **Object Storage** | **Cloudflare R2** | Tương thích S3 API, **miễn phí phí tải về (Egress free)**. |
| **WebRTC (Meeting)** | **LiveKit** | Hỗ trợ tốt SFU, chịu tải phòng họp **>50 người** ổn định. |
| **Hosting / Deploy** | **Render** | Deploy toàn bộ FastAPI Backend, Next.js Frontend và RQ Worker. |

---

## 5. Thứ tự phát triển bắt buộc (Build Order)

Nhóm tuân thủ đúng trình tự triển khai theo độ phụ thuộc dữ liệu và độ khó kỹ thuật:

1. **Gate 1 - Auth & Base Setup:** Cấu hình JWT (httpOnly cookie), Google OAuth2, Phân quyền Admin/User, Setup hạ tầng DB (Neon + pgvector) & Redis.
2. **Gate 2 - Module Nhắn tin:** Realtime chat (Text + Voice), Client-side STT cho Voice message, Bot AI nhóm & AI Sidebar.
3. **Gate 3 - Module Tóm tắt MP3:** Upload R2, Pipeline Client-side STT cho file MP3 dài, Tóm tắt LLM & Cắt audio highlight qua RQ Worker.
4. **Gate 4 - Module Lập kế hoạch AI:** Kéo dữ liệu từ lịch sử Chat & Tóm tắt họp để sinh Action Plan (có UI chỉnh sửa).
5. **Gate 5 - Module Cuộc họp Realtime (Sau cùng):** Tích hợp LiveKit (quy mô >50 người), tính năng AI Take-note trực tiếp và tự động ghi âm lên Cloudflare R2.

---

## 6. Tiêu chí nghiệm thu cốt lõi (Acceptance Criteria - Definition of Done)

* **Auth:** User đăng nhập qua Google OAuth2 thành công, tắt trình duyệt mở lại vẫn giữ phiên qua httpOnly Refresh Cookie.
* **Chat AI:** Gửi voice message vào nhóm 10 người $\rightarrow$ Trình duyệt tự dịch ra text $\rightarrow$ Bot AI nhóm có thể trả lời câu hỏi dựa trên nội dung voice message đó.
* **Tóm tắt MP3:** Upload file MP3 100MB $\rightarrow$ Trình duyệt chạy Client-side STT ra transcript $\rightarrow$ Hệ thống trả về 1 bản tóm tắt text rõ ràng và 1 clip audio mp3 highlight các ý chính (cắt từ file gốc).
* **Meeting:** Mở phòng họp LiveKit >50 người $\rightarrow$ AI Take-note hiển thị dạng text theo thời gian thực khi có người nói.