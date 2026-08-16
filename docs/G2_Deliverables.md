# Gate 2 — Báo cáo Deliverables

> Deadline: 23:59 ngày 16/8/2026 · Repo: [AI20K-Build-Phase-Cohort-3/P-034](https://github.com/AI20K-Build-Phase-Cohort-3/P-034)

---

## 1. MVP Demo — video 3 phút, user flow end-to-end

📹 **Link Drive:** https://drive.google.com/file/d/1yt0afjytAb27amUgyYVpyuS0ARle0F9q/view?usp=sharing

User flow quay: upload file MP3 cuộc họp → STT + tách người nói (PhoWhisper qua Modal GPU) →
AI tóm tắt + trích sự kiện có cấu trúc (quyết định/cam kết/rủi ro) → hỏi chatbot dựa trên nội
dung vừa tóm tắt, AI trả lời kèm trích dẫn `[F1]` bấm nghe lại đúng đoạn audio gốc. Không mock —
chạy bằng LLM (DeepSeek) và STT thật.

## 2. Architecture Diagram

- [`docs/architecture/ARCHITECTURE.md`](architecture/ARCHITECTURE.md) — sơ đồ tổng + giải thích
  4 nguyên tắc thiết kế nền
- [`docs/architecture/diagrams/`](architecture/diagrams/) — 5 sơ đồ `.mmd` (system overview,
  data flow ghi/đọc, voiceprint matching, meeting agent graph)

## 3. Repo — commit/PR history

- 67 commit trên nhánh `develop-v2`, 16 merge commit (nhánh tính năng → develop qua PR) tính từ
  commit đầu tiên (23/07/2026) tới nay.
- Số PR merged chính xác trên GitHub: xem tab **Pull requests → Closed** của repo (không lấy
  được qua API trong môi trường này — repo private, cần đăng nhập GitHub để xác nhận đủ ≥10).

## 4. README.md

[`README.md`](../README.md) (238 dòng) — đã có: vấn đề/giải pháp, tech stack + lý do chọn,
hướng dẫn chạy backend/frontend (`make migrate`, `make db-seed` — 2 tài khoản demo có sẵn),
biến môi trường bắt buộc, cấu trúc thư mục, deploy Modal cho STT/embedding.

## 5. Eval Evidences

[`eval/results/report.md`](../eval/results/report.md) — **7 test case thật** (vượt mức tối
thiểu 5), chạy trên môi trường thật (không mock), có output thật kèm timing đo được:

| # | Test case |
|---|---|
| TC1 | STT thật qua Modal (PhoWhisper GPU) + diarization (sherpa-onnx) |
| TC2 | Tóm tắt (LLM) + Fact Extractor + citation + embedding |
| TC3 | Chat RAG theo file, câu hỏi trực tiếp |
| TC4 | Chat RAG, câu hỏi nhiều từ đệm (regression test AND→OR tsquery) |
| TC5 | Vòng duyệt Human-in-the-loop đầy đủ |
| TC6 | Nghe lại audio gốc từ citation (`[F]` → phát đúng đoạn) |
| TC7 | Nhận diện người nói xuyên file bằng vân giọng (voiceprint) |

Báo cáo cũng ghi lại 1 bug tìm thấy khi eval (đã sửa — app Modal STT lệch phiên bản) và 1 vấn
đề chưa đạt mục tiêu (latency chat RAG >3s, xem §7 Action Items trong report).
