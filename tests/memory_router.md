# Bộ case — `memory_router` (bước A, episodic)

Đối chiếu [docs/architecture/detail/19a-buoc-a-router-episodic.md](../docs/architecture/detail/19a-buoc-a-router-episodic.md).

**Chạy:** `pytest tests/test_memory_router.py -v`

Không gọi LLM. Không sửa `chat_service` / `retrieval` / `/chat`. File mới:

- `src/services/memory_router.py`
- `tests/test_memory_router.py`

Kỳ vọng: **mọi case PASS**. FAIL = lệch rule 19a hoặc ACL.

---

## R — Phân loại câu (`phan_loai_ngu_canh`)

| ID | Câu | Phạm vi | Kỳ vọng | Ý nghĩa |
|---|---|---|---|---|
| R1 | dự án này đã chốt những gì? | không | `semantic` | RAG `facts` đã đủ |
| R2 | đã chốt những gì? | `job_id` | `semantic` | semantic thắng dù đang mở file |
| R3 | hôm đó mọi người tranh luận thế nào về database? | `job_id` | `episodic` | nhật ký — lấy tóm tắt + cửa sổ |
| R4 | nghe lại đoạn phút 3 | `job_id` | `episodic` | tín hiệu nghe lại |
| R5 | hôm đó tranh luận thế nào? | không | `semantic` | không mở segment toàn user |
| R6 | vậy còn cái đó thì sao? | `conversation_id` | `semantic` | short-term vẫn là `_lich_su_ngan` cũ |
| R7 | tóm tắt file này | `job_id` | `hybrid` | được thêm khối A, không dump transcript |
| R8 | ai nhận việc deadline tuần sau? | `job_id` | `semantic` | commitment / hạn |
| R9 | hôm đó đã chốt database chưa? | `job_id` | `semantic` | cả hai tín hiệu → semantic thắng |
| R10 | biên bản lúc mọi người nói về Postgres | `job_id` | `episodic` | cụm biên bản / mọi người nói |
| R11 | hôm đó tranh luận… | `job_id` **và** `conversation_id` | `episodic` | job thắng conversation |
| R12 | `can_lay_episodic` | — | True chỉ `episodic`/`hybrid` | hybrid không thay `retrieve_facts` |

## G — Ghép khối

| ID | Input | Kỳ vọng |
|---|---|---|
| G1 | có tóm tắt + cửa sổ | hai nhãn `TOM TAT…` và `DOAN GAN CAU HOI` |
| G2 | cả hai rỗng | `""` |
| G3 | chỉ tóm tắt | không có nhãn cửa sổ |

## S — Tóm tắt + ACL (`lay_tom_tat_episodic`)

Dữ liệu: user A sở hữu job/họp; user B là người ngoài.

| ID | Ai gọi | Nguồn | Dữ liệu | Kỳ vọng |
|---|---|---|---|---|
| S1 | chủ job | `job_id` | SummaryItem "Tranh luận Postgres vs MySQL" | có chữ Postgres |
| S2 | user khác | cùng `job_id` | "Ngân sách 50 triệu" | `""` |
| S3 | chủ | không nguồn / cả job+meeting | có item | `""` |
| S4 | host / người ngoài | `meeting_id` | "Nam nhận docs" | host có text; ngoài `""` |
| S5 | thành viên họp | `meeting_id` | "Dùng DeepSeek" | có DeepSeek |

## W — Cửa sổ segment (`lay_cua_so_segment`)

| ID | Dữ liệu | Query | Kỳ vọng |
|---|---|---|---|
| W1 | 3 đoạn: `hãy.` · tranh luận database @ 03:00 · cafe | hôm đó tranh luận database | có database + `03:00`; **không** `hãy.` / cafe |
| W2 | 3 đoạn chào hỏi | `xyzzy-khong-ton-tai` | `""` — cấm dump file |
| W3 | đoạn database của A | B hỏi `database` | `""` |
| W4 | 12 đoạn dài đều chứa `database` | `database`, `max_chars=400` | `len <= 400`, không có `đoạn 11` |
| W5 | job có đoạn, **không** truyền job/meeting | hôm đó tranh luận database | `""` |

---

## Việc cố ý chưa test (router thuần)

- Embed segment — module không import `embed_texts`.
- Fact `needs_review` — router không đọc `facts`.

---

## A-móc — chat dùng router

File: `src/services/memory_chat_service.py` · hook `install_memory_hooks()` cuối `chat.py`.

Chạy thêm: `pytest tests/test_memory_chat.py -v`

| ID | Câu / tình huống | Kỳ vọng |
|---|---|---|
| M0 | tóm tắt file này + `job_id` | `hybrid` (đã chốt) |
| M1 | hybrid + có `summary_items` | prompt có `TOM TAT…`; `memory=hybrid`; không bơm lịch sử chat |
| M2 | đã chốt những gì? + có summary | `memory=semantic`; không nhét tóm tắt; không fact → "Chưa có sự kiện" |
| M3 | hôm đó tranh luận database | `DOAN GAN CAU HOI` có database; không `hãy.` |
| M4 | hybrid, không fact, có summary | vẫn gọi LLM, không `KHONG_CO_FACT_FILE` |
| M5 | user khác + `job_id` của A | `NotFoundError` |
| M6 | `handle_chat` sau hook | `memory=hybrid` |
| M7 | hybrid | vẫn gọi `retrieve_facts(job_id=)` — không bỏ semantic |
