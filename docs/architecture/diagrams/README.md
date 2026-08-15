# Sơ đồ kiến trúc (mermaid, as-built)

Nguồn `.mmd` cho các sơ đồ mermaid dùng trong [`ARCHITECTURE.md`](../ARCHITECTURE.md).
Khác với `docs/architecture/01-12,18` (viết **trước khi build**, dạng roadmap/đề xuất), các
file ở đây mô tả **cái đang thật sự chạy** — kiểm chứng lại từ code, không phải từ kế hoạch.
Cập nhật file này khi kiến trúc đổi thật, đừng để nó rơi vào tình trạng cũ như
`docs/architecture_diagram.md` từng bị (generic template, không ai sửa lại theo dự án thật).

| File | Loại sơ đồ | Nội dung |
|---|---|---|
| [01-system-overview.mmd](01-system-overview.mmd) | `graph TB` | Toàn bộ component: FE, FastAPI, Redis/RQ, worker, Modal (STT+embedding), DeepSeek, Postgres, R2 |
| [02-data-flow-ghi.mmd](02-data-flow-ghi.mmd) | `sequenceDiagram` | Luồng **ghi**: upload MP3 → STT → diarization/voiceprint → LangGraph → facts+embedding |
| [03-data-flow-doc.mmd](03-data-flow-doc.mmd) | `sequenceDiagram` | Luồng **đọc**: chatbot RAG theo file → citations → nghe lại audio gốc |
| [04-voiceprint-matching.mmd](04-voiceprint-matching.mmd) | `flowchart TD` | Nhận diện người nói xuyên file bằng vân giọng (`voiceprint_service.py`) |
| [05-meeting-agent-graph.mmd](05-meeting-agent-graph.mmd) | `graph LR` | Node graph LangGraph thật (`meeting_graph.py::build_meeting_graph()`) |

## Xem / render

Không cần cài gì để đọc — GitHub và VS Code render mermaid trực tiếp nếu mở trong khối
` ```mermaid `. File `.mmd` ở đây là **mã nguồn thô**, ba cách xem nhanh:

- Dán vào [mermaid.live](https://mermaid.live) — xem ngay, xuất PNG/SVG cho slide/demo
- VS Code: cài extension "Markdown Preview Mermaid Support", mở file `.mmd`
- CLI: `npx @mermaid-js/mermaid-cli -i 01-system-overview.mmd -o 01-system-overview.svg`

## Vì sao tách riêng vào đây thay vì để mỗi diagram nằm rời trong docs

`ARCHITECTURE.md` embed lại đúng nội dung sơ đồ 01 để hiện ngay khi mở file (không ai đi tìm
file `.mmd` rời chỉ để xem sơ đồ tổng quan). Bốn sơ đồ chi tiết còn lại (02-05) chỉ nằm ở đây
— link từ `ARCHITECTURE.md`, không nhân bản nội dung — để sửa một chỗ, khỏi lệch hai bản.
