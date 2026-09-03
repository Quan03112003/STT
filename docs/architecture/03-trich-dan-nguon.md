# 03 — Trích dẫn nguồn

> Vì sao mọi câu AI nói đều lần được về câu gốc và đúng mili-giây.
>
> ⬅️ [02](02-luong-ghi.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [04](04-multi-agent.md)

---

## 1. Quy tắc

**Không có trích dẫn thì không hiển thị.** Một `fact` hay một ý trong bản tóm tắt mà không
chỉ được về câu gốc là một câu AI tự nói — với biên bản cuộc họp thì đó là thứ tệ nhất có thể
xảy ra, vì nó *trông* đáng tin.

## 2. Bảng `citations`

| Cột | Ý nghĩa |
|---|---|
| `claim_type` + `claim_id` | Cái được khẳng định: `fact` hoặc `summary_item` |
| `source_type` + `source_id` | Nguồn: `transcript_segment` hoặc `message` |
| `quote` | **Nguyên văn** câu gốc, chép không sửa |
| `start_ms` | Mốc để nút "Nghe lại" seek đúng chỗ |

`claim_id` và `source_id` **không có khoá ngoại cứng** vì trỏ tới nhiều bảng khác nhau. Đổi
lại, thêm loại nguồn mới (slide ở Phase 2) không cần migration — nhưng **toàn vẹn phải kiểm ở
tầng service**, DB không đỡ hộ.

## 3. Vì sao `quote` chép nguyên văn thay vì tham chiếu

Nếu chỉ lưu `source_id` rồi lúc hiển thị mới đi lấy text, thì transcript bị sửa (Curator hoặc
người dùng) là trích dẫn **âm thầm đổi nghĩa** — câu trích không còn là câu mà AI đã đọc lúc
kết luận. Chép nguyên văn giữ được bằng chứng đúng tại thời điểm suy luận.

## 4. Vì sao `start_ms` nằm ở segment chứ không ở fact

Một fact có thể trải trên nhiều segment ("chốt dùng Postgres" nói ở giây 120, giải thích ở
giây 180). Mốc thời gian thuộc về **bằng chứng**, không thuộc về kết luận. Nên mỗi citation
mang mốc riêng, và một fact có thể có nhiều citation.

## 5. Hệ quả xuống UI

- Chat trả lời kèm `[F1]`, `[F2]`… bấm vào là nhảy về đúng đoạn transcript và đúng giây.
- Biên bản tự động điền từ `facts` nên mọi ô điền đều truy được nguồn.
- Đoạn transcript được tô màu theo độ tin cậy — xem [02](02-luong-ghi.md) §4.

## 6. Ràng buộc kéo theo

`facts.needs_review = True` (do Critic đánh dấu) thì **cấm vào RAG**, bất kể nhánh truy hồi
nào. Đây là **ACL, không phải ranking** — không phải "xếp hạng thấp hơn" mà là "không được
xuất hiện". Xem [05](05-rag-va-truy-hoi.md) §3.
