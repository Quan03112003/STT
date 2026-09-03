# 01 — Tổng quan hệ thống

> Ranh giới hệ thống, các luồng chính, cái gì chạy ở đâu.
>
> [Về mục lục](ARCHITECTURE.md) · ➡️ [02 — Luồng ghi](02-luong-ghi.md)

---

## 1. Ba thành phần chạy độc lập

| Tiến trình | Lệnh | Vì sao tách riêng |
|---|---|---|
| **Web** | `uvicorn src.main:app` | Trả request nhanh, không giữ việc dài |
| **Worker RQ** | `python scripts/rq_worker.py` | Job STT dài 15–20 phút. `uvicorn --reload` nhảy hoặc Ctrl+C server đều KHÔNG được giết job đang chạy |
| **Streaming STT worker** | `python scripts/streaming_stt_worker.py` | Đọc Redis Stream, giữ decoder state trong RAM |

⚠️ **Chỉ được có MỘT streaming worker.** Decoder state nằm trong RAM tiến trình; hai worker
cùng đọc một consumer group sẽ chia nhỏ audio của CÙNG một câu nói vào hai decoder khác nhau
— ra hai `utterance_id`, transcript nhân đôi và lệch thứ tự. `dev.sh` có guard chống điều này.

Redis là broker RQ **và** pub/sub cho WebSocket. Không có Redis thì nút STT/tóm tắt báo lỗi
ngay lúc bấm, chứ không treo im lặng.

## 2. Ba đường vào dữ liệu

| Nguồn | Bảng gốc | Đặc điểm |
|---|---|---|
| Tải file MP3 | `audio_jobs` | Xử lý bất đồng bộ, có thể vài chục phút |
| Họp trực tuyến | `meetings` | LiveKit SFU, có phụ đề trực tiếp — xem [10](10-hop-truc-tuyen.md) |
| Nhắn tin / voice message | `messages` | Voice cũng qua STT rồi mới thành fact |

Cả ba cuối cùng đều đổ về **cùng một dạng**: `transcript_segments` có `start_ms`/`end_ms`,
rồi thành `facts`. Nhờ vậy chat RAG không cần biết dữ liệu đến từ đâu.

## 3. GPU nằm ngoài, ở Modal

Không có model nặng nào chạy trong tiến trình web. Bảy app Modal, **cùng một workspace
`concainit452005`, environment `main`**:

| App | Việc | GPU |
|---|---|---|
| `p034-stt-gpu-*` | PhoWhisper + diarization | có |
| `p034-risk-assessor-v23` | Chấm P(Need-Curator) | L4 |
| `p034-templateparser-v5` | Đọc mẫu Word | T4 |
| `p034-query-rewriter` | Viết lại câu hỏi | T4 |
| `p034-curator-qwen` | Sửa lỗi ASR (SHADOW — production dùng DeepSeek) | L4 |
| `p034-embed` | Embedding tiếng Việt 1024 chiều | CPU |
| `p034-libreoffice` | docx → PDF | CPU |

Chi tiết model tự finetune: [09](09-mo-hinh-tu-finetune.md) và `Finetune/MODEL_REGISTRY.md`.

## 4. API — 13 nhóm route

`src/api/routes.py` gắn: `admin` · `health` · `auth` · `chat` · `storage` · `voice` ·
`dashboard` · `meeting` · `meeting_stream` · `meeting_summary` · `facts` · `persons` ·
`contracts`. Tất cả dưới `/api/v1`.

⚠️ `src/api/endpoints/chat.py` cuối file gọi `install_memory_hooks(router)`, và hook đó
**thay thế `chat_service._handle_rag_chat` lúc chạy** bằng
`memory_chat_service.handle_rag_chat_with_memory`. Đọc `chat_service.py` mà không biết điều
này là lần theo nhầm nhánh — luồng thật có thêm rerank và hồ sơ người dùng. Xem [05](05-rag-va-truy-hoi.md).

## 5. Ranh giới — cái gì KHÔNG thuộc hệ thống này

- Không tự huấn luyện model trong runtime. Việc finetune làm offline (Kaggle/Colab), sản
  phẩm là adapter đóng băng có sha256.
- Không lưu audio trên đĩa server làm nguồn sự thật — R2 là nơi bền vững.
- Không có GraphRAG, không có chunking theo độ dài. Xem [05](05-rag-va-truy-hoi.md) §2.
