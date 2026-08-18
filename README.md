# P-034 — Meeting & Messaging AI Platform

Nền tảng họp & nhắn tin nội bộ có AI hỗ trợ, **thuần tiếng Việt**. Người dùng đưa vào âm thanh
(file ghi âm, tin nhắn thoại, cuộc họp trực tuyến), hệ thống trả lại bản tóm tắt **mà mọi ý đều
chỉ ra được nguồn** (bấm nghe lại đúng đoạn người ta nói), đồng thời tích luỹ dần một bộ nhớ tổ
chức dạng sự kiện để trả lời câu hỏi qua chatbot.

> Kiến trúc chi tiết + sơ đồ: [`ARCHITECTURE.md`](docs/architecture/ARCHITECTURE.md) ·
> Quyết định phạm vi/hạ tầng đã chốt: [`.claude/CLAUDE.md`](.claude/CLAUDE.md)

---

## 1. Vấn đề

Sau mỗi cuộc họp hoặc luồng chat dài, thông tin quan trọng (ai chốt gì, hạn nào, rủi ro nào)
chìm trong hàng chục phút audio hoặc hàng trăm tin nhắn — không ai đọc lại từ đầu, và khi cần
tra cứu thì không nhớ chính xác ai đã nói câu đó, lúc nào.

Các công cụ tóm tắt AI phổ biến giải quyết nửa vấn đề: tóm tắt được, nhưng **không chỉ ra được
nguồn** — người đọc phải tin AI 100%, và không thể tự kiểm tra khi nghi ngờ AI đọc sai hoặc bịa.

## 2. Giải pháp

4 module trong Phase 1, chia sẻ chung một **bộ nhớ tổ chức** (bảng `facts` + `citations`):

| Module | Làm gì |
|---|---|
| **Tóm tắt cuộc họp từ MP3** | Upload file → STT (PhoWhisper) → tách người nói → LLM tóm tắt + trích **sự kiện có cấu trúc** (quyết định / cam kết / câu hỏi mở / rủi ro), mỗi sự kiện kèm câu trích dẫn nguyên văn + mốc thời gian để nghe lại |
| **Nhắn tin** | Chat cá nhân/nhóm, text + voice, mỗi nhóm có AI riêng theo ngữ cảnh hội thoại của nhóm đó |
| **Chatbot hỏi-đáp** | Hỏi theo từng file hoặc theo nhóm — trả lời **chỉ dựa trên fact đã trích được**, kèm nút "Nghe lại" phát đúng đoạn audio gốc cho từng nguồn `[F1][F2]...` |
| **Lập kế hoạch AI** | Đề xuất việc cần làm dựa trên fact đã tích luỹ từ họp + tin nhắn, người dùng duyệt/sửa trước khi áp dụng |

Bốn ý tưởng nền chi phối toàn bộ thiết kế (chi tiết: [`ARCHITECTURE.md` §3](docs/architecture/ARCHITECTURE.md)):
timestamp không bao giờ mất · bộ nhớ là *sự kiện* chứ không phải đoạn văn · không có bằng
chứng thì không được nói · luồng ghi (chậm, chạy nền) tách bạch khỏi luồng đọc (< 3 giây).

**Ngoài phạm vi ban đầu, đã build thêm:** nhận diện người nói **xuyên nhiều file** bằng vân
giọng (voiceprint 512-d) — đặt tên "Anh Tiến" một lần, lần sau AI tự nhận ra đúng người ở file
khác, không tạo `Person` trùng. Xem [sơ đồ 04](docs/architecture/diagrams/04-voiceprint-matching.mmd).

## 3. Tech Stack

| Lớp | Công nghệ | Vì sao |
|---|---|---|
| Backend | FastAPI (async) | |
| Frontend | Next.js (App Router) | |
| Database | PostgreSQL (Neon) + `pgvector` + `tsvector` | Hybrid search (full-text OR + vector cosine) |
| Queue / pub-sub | Redis + RQ | Job STT/tóm tắt chạy nền, tách khỏi tiến trình web (`BackgroundTasks` cũ làm job chết khi restart) |
| Realtime | FastAPI WebSocket + Redis pub/sub | Chat, tiến trình xử lý, live meeting note |
| STT | PhoWhisper (fine-tune ViMD) qua Modal (GPU serverless) | Không giới hạn 25MB/request như Whisper API; Render không có GPU |
| Diarization + voiceprint | sherpa-onnx (CPU, chạy trong RQ worker) | Nhẹ, không cần GPU cho bước này |
| LLM | DeepSeek (`deepseek-chat`, OpenAI-compatible) | Đổi provider bằng `.env`, xem [§6](#6-biến-môi-trường-quan-trọng) |
| Embedding tiếng Việt | `AITeamVN/Vietnamese_Embedding` (1024-d) qua Modal (CPU serverless) | Tránh cài `torch`+`sentence-transformers` (~2GB) vào image Render |
| Multi-agent | LangGraph (`Curator → Analyst ∥ Fact Extractor → Critic → Highlighter`) | Xem [sơ đồ 05](docs/architecture/diagrams/05-meeting-agent-graph.mmd) |
| Object storage | Cloudflare R2 | Miễn phí egress — audio bị nghe lại nhiều lần |
| Auth | JWT (access trong body, refresh trong httpOnly cookie) + Google OAuth2 | |
| Meeting (WebRTC) | LiveKit Cloud | |
| Deploy | Render (backend + frontend + worker) | |

## 4. Bắt đầu nhanh

### Yêu cầu

Python 3.11+, Node 18+, Docker (cho Redis local — hoặc trỏ `DATABASE_URL`/Redis vào dịch vụ
online có sẵn), tài khoản Neon (Postgres) và Modal (STT + embedding).

### Backend

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Mở .env, điền tối thiểu: DATABASE_URL, OPENAI_API_KEY (DeepSeek), JWT_SECRET_KEY
# Xem chi tiết từng biến ở §6 bên dưới

make migrate       # alembic upgrade head — tạo toàn bộ bảng
make db-seed       # 2 tài khoản demo: admin@p034.vn / user@p034.vn (mật khẩu: matkhau12345)
make run           # http://localhost:8000 — Swagger UI ở /docs
```

### Frontend (terminal khác)

```bash
cd frontend
npm install
cp .env.local.example .env.local   # mặc định đã trỏ đúng http://localhost:8000
npm run dev                        # http://localhost:3000
```

### Chạy cả hai cùng lúc

```bash
./dev.sh
```

Tự bật Redis (`docker compose up -d redis`), chạy `uvicorn --reload`, chạy RQ worker
(**không** `--reload` — job STT dài 15-20 phút, reload giữa chừng sẽ giết job), và `npm run dev`
song song. `Ctrl+C` tắt cả ba.

> Không có Redis thì backend vẫn chạy được, nhưng nút "Tóm tắt" / STT sẽ báo lỗi ngay khi bấm.

### Deploy bằng Modal (STT + embedding)

```bash
pip install modal
modal token new --profile <ten-profile>
modal profile activate <ten-profile>
modal deploy modal_app.py      # STT — app "p034-stt-gpu"
modal deploy modal_embed.py    # Embedding — app "p034-embed"
```

## 5. Cấu trúc dự án

```
src/
├── agents/          # LangGraph: graph.py (Curator→Analyst∥FactExtractor→Critic→Highlighter)
│   ├── nodes/        #  từng agent: curator, analyst, critic, highlighter, fact_extractor
│   └── PIPELINE.md   #  chi tiết hợp đồng dữ liệu giữa các node
├── api/endpoints/    # 1 domain = 1 file: auth, chat, voice, facts, persons, meeting, dashboard
├── services/         # business logic — audio_pipeline_service, retrieval, voiceprint_service...
├── db/models/        # SQLAlchemy ORM
├── models/           # Pydantic request/response schemas
├── core/              # logging, exception handling, security
├── config.py         # Pydantic Settings — mọi biến môi trường khai báo ở đây
└── main.py           # FastAPI app entry point

frontend/              # Next.js App Router (app/, components/, hooks/, lib/, types/)
alembic/versions/       # migration lịch sử — nguồn sự thật về schema thật (không phải database.md)
scripts/                # rq_worker.py, seed_demo.py, init_db.py, backfill_fact_embeddings.py...
tests/                  # pytest — mirror cấu trúc src/ (test_agents/, test_api/, test_services/)
docs/architecture/       # 01-12,18 = roadmap viết trước khi build; diagrams/ = sơ đồ as-built
docs/database/           # 1 file / bảng — mô tả cột thật
modal_app.py             # Modal app: PhoWhisper STT (GPU)
modal_embed.py           # Modal app: Vietnamese_Embedding (CPU)
```

Quy ước đặt tên/vị trí file: [`HUONG_DAN_CAU_TRUC_DU_AN.md`](HUONG_DAN_CAU_TRUC_DU_AN.md).
Luồng chạy 1 request từ FE đến DB: [`HUONG_DAN_LUONG_CODE.md`](HUONG_DAN_LUONG_CODE.md).

## 6. Biến môi trường quan trọng

Danh sách đầy đủ + comment giải thích từng dòng: [`.env.example`](.env.example). Tối thiểu cần
điền để chạy được:

| Biến | Ý nghĩa | Ghi chú |
|---|---|---|
| `DATABASE_URL` | Postgres (Neon khuyến nghị) | Cần `?sslmode=require` với Neon. SQLite chạy được nhưng **không hỗ trợ `pgvector`** |
| `OPENAI_API_KEY` + `OPENAI_BASE_URL` | Key + endpoint LLM | Mặc định trỏ DeepSeek (`https://api.deepseek.com`), đổi `LLM_PROVIDER`/`OPENAI_BASE_URL` để dùng OpenAI/Gemini/Ollama gốc |
| `JWT_SECRET_KEY` | Ký JWT | Sinh key mới: `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Bắt buộc đổi khi `APP_ENV=production` — app từ chối khởi động nếu không |
| `EMBEDDING_BACKEND` | `modal` \| `local` | `modal` = gọi Modal app `p034-embed` (khuyến nghị production); `local` = nạp model 2GB ngay trong worker; thiếu cả hai → RAG tự rớt về full-text-only, không crash |
| `MODAL_EMBED_APP_NAME`, `MODAL_ENVIRONMENT` | Định danh app Modal cho embedding | Chỉ cần khi `EMBEDDING_BACKEND=modal` |
| `DIARIZATION_SEGMENTATION_MODEL`, `DIARIZATION_EMBEDDING_MODEL` | Model sherpa-onnx local | Tải bằng `scripts/download_diarization_models.ps1` |
| R2 (`.env.example` mục storage) | Bucket lưu audio gốc/highlight | Presigned URL, bucket phải để **private** |
| `GOOGLE_CLIENT_ID`/`SECRET`/`REDIRECT_URI` | Google OAuth2 | Chỉ cần nếu bật đăng nhập Google |
| `LIVEKIT_URL`/`API_KEY`/`API_SECRET` | Meeting realtime (WebRTC) | Chỉ cần khi dùng module Meeting |

## 7. API mẫu

Base URL: `http://localhost:8000/api/v1`. Xem đầy đủ + thử trực tiếp ở Swagger: `/docs`.

```bash
# Đăng ký
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"demo@p034.vn","password":"matkhau12345","full_name":"Demo User"}'

# Đăng nhập — access token trong body, refresh token vào httpOnly cookie
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@p034.vn","password":"matkhau12345"}'
# → { "access_token": "...", "user": {...} }

TOKEN="<access_token ở trên>"

# Upload MP3 → tạo job (201, trả ngay, chưa xử lý gì)
curl -X POST http://localhost:8000/api/v1/voice/jobs \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@meeting.mp3" -F "title=Họp sprint review"
# → { "id": "<job_id>", "status": "pending", ... }

# Đẩy vào hàng đợi RQ (202 ngay, chạy nền — không chờ xong trong request này)
curl -X POST http://localhost:8000/api/v1/voice/jobs/{job_id}/transcribe \
  -H "Authorization: Bearer $TOKEN"

# Theo dõi tiến trình
curl http://localhost:8000/api/v1/voice/jobs/{job_id} \
  -H "Authorization: Bearer $TOKEN"
# → { "status": "processing", "progress_stage": "nhận dạng giọng nói (3/8)" }

# STT xong (status="transcribed") → gọi tiếp bước tóm tắt (cũng chạy nền, 202 ngay)
curl -X POST http://localhost:8000/api/v1/voice/jobs/{job_id}/summarize \
  -H "Authorization: Bearer $TOKEN"

# Hỏi chatbot — CHỈ theo file này (job_id), độc lập với chat chung
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"message":"Cuộc họp chốt ngân sách bao nhiêu?","job_id":"<job_id>"}'
# → { "response": "...", "citations": [{ "content":"...", "audio_job_id":"...",
#     "citations":[{"quote":"...","start_ms":41200,"end_ms":44800}] }] }

# Gộp 2 Person bị nhận diện giọng thành 2 người khác nhau (mic kém, đoạn quá ngắn)
curl -X POST http://localhost:8000/api/v1/persons/merge \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"primary_person_id":"<giữ lại>","duplicate_person_id":"<gộp vào rồi xoá>"}'
```

## 8. Test & lint

```bash
make test        # pytest tests/ -v
make lint         # ruff check
make typecheck    # mypy src/
cd frontend && npm run typecheck
```

Bằng chứng đánh giá thủ công: [`eval/results/report.md`](eval/results/report.md) — **còn là
template rỗng, chưa điền** (deliverable #10, chưa làm).

## 9. Team

| Thành viên | Phụ trách |
|---|---|
| **Thắng** | UI/UX, một số phần backend, chat realtime qua WebSocket |
| **Quân** | Module Cuộc họp (LiveKit, ghi âm, tóm tắt trực tiếp trong lúc họp) |
| **Tiến** | Tầng tiếng nói — STT (fine-tune PhoWhisper trên ViMD), diarization |
| **Hùng** | Tầng hiểu — FastAPI, LangGraph multi-agent, RAG, frontend; đồng thời bổ sung, hoàn thiện code của các thành viên khác |

Ranh giới bàn giao Tiến ↔ Hùng (tầng tiếng nói → tầng hiểu):

| | **Tiến** | **Hùng** |
|---|---|---|
| Đo bằng | WER trên ViMD (`scripts/eval_wer.py`) | % claim có trích dẫn, recall truy hồi |
| Ranh giới bàn giao | `transcript_segments.text_raw` + `start_ms`/`end_ms` | `text_cleaned`, `summary_items`, `facts`, `citations` |

## 10. Tài liệu liên quan

| Tài liệu | Nội dung |
|---|---|
| [`ARCHITECTURE.md`](docs/architecture/ARCHITECTURE.md) | Kiến trúc as-built + sơ đồ tổng quan |
| [`docs/architecture/diagrams/`](docs/architecture/diagrams/README.md) | 5 sơ đồ mermaid chi tiết (data flow ghi/đọc, voiceprint, node graph) |
| [`docs/database/`](docs/database/README.md) | Mô tả từng bảng thật trong DB |
| [`.claude/CLAUDE.md`](.claude/CLAUDE.md) | Phạm vi Phase 1, quyết định hạ tầng đã chốt |
| [`HUONG_DAN_CAU_TRUC_DU_AN.md`](HUONG_DAN_CAU_TRUC_DU_AN.md) | Quy ước đặt tên/vị trí file |
| [`HUONG_DAN_LUONG_CODE.md`](HUONG_DAN_LUONG_CODE.md) | Luồng chạy 1 request |
