# 08 — Chất lượng & Rủi ro

> Hai bảo chứng biến dự án từ "demo chạy được" thành "sản phẩm bảo vệ được trước hội đồng",
> và bảng rủi ro cần canh.
>
> ⬅️ [07 — Lộ trình](07-lo-trinh-trien-khai.md) · [Về mục lục](../../ARCHITECTURE.md) · ➡️ [09 — Sơ đồ Database](09-so-do-database.md)

---

## 1. Ép cấu trúc đầu ra

Mọi agent trả **Pydantic**, không trả văn bản tự do. Parse lỗi → retry kèm thông báo lỗi, tối
đa 2 lần, sau đó ghi `error_message`.

> Không bao giờ để LLM trả markdown rồi đi regex. Đó là nguồn bug bất tận.

---

## 2. Bộ đánh giá cố định

Giữ **15–20 transcript có đáp án viết tay**. Mỗi lần đổi prompt hoặc đổi model thì chạy lại
và ghi số vào bảng:

| Chỉ số | Đo gì | Ngưỡng |
|---|---|---|
| Tỉ lệ claim có trích dẫn | % item map được về segment | > 95% |
| Độ phủ quyết định | % quyết định thật được trích ra | > 85% |
| Recall@8 | fact đúng có nằm trong top 8 | > 90% |
| Chi phí / giờ audio | USD | theo dõi xu hướng |
| Thời gian / giờ audio | phút | < 10 |

Có bảng này thì mọi thay đổi prompt đều **đo được**, và câu hỏi *"vì sao chọn model này?"*
trả lời bằng số liệu. Không có nó thì mọi thay đổi đều là đoán mò — và đây đúng là chỗ đa số
dự án cùng đề tài thua.

> Dựng bộ đánh giá **song song với Bước 4–5**, đừng để cuối.

---

## 3. Bảng rủi ro

| Rủi ro | Dấu hiệu | Xử lý |
|---|---|---|
| Render không GPU → PhoWhisper chậm | > 30 phút / 1 giờ audio | `PhoWhisper-small-ct2` + `beam=2` cho demo; worker GPU thuê ngoài khi chấm |
| LLM bịa `segment_id` | Critic drop nhiều | Đưa danh sách id hợp lệ vào prompt; hạ `temperature` về 0 |
| `facts` trùng lặp qua nhiều cuộc họp | Chatbot trả lời lặp | Khử trùng cosine > 0.95 trước khi ghi, giữ bản mới |
| Critic loại quá tay | Tóm tắt cụt lủn | Hạ `confidence` + gắn nhãn thay vì xoá |
| **Rò rỉ ngữ cảnh giữa các nhóm** | Nhóm A thấy nội dung nhóm B | Lọc `conversation_id` **trong SQL**; viết test riêng ca này |
| Chi phí DeepSeek vượt dự kiến | `usage_logs` tăng vọt | Bảng đã có sẵn — dựng query tổng theo ngày; chuyển Curator sang Qwen local |
| R2 đầy 10 GB | Upload lỗi | Chính sách giữ 30–90 ngày ([06 §4](06-luu-tru-va-schema.md)); nén 32 kbps mono |
| Tiến chậm bàn giao model | Tầng hiểu bị chặn | Đã gỡ bằng transcript seed ([01 §1](01-tong-quan-he-thong.md)) |

Rủi ro **rò rỉ ngữ cảnh** là loại nghiêm trọng nhất — đó là lỗi bảo mật, không phải lỗi chất
lượng. Đừng gộp nó vào "sẽ sửa sau".

---

## Đọc tiếp

- [09 — Sơ đồ Database](09-so-do-database.md)
- [Về mục lục](../../ARCHITECTURE.md)
