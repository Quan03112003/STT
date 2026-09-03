# 11 — Hạn chế & hướng mở rộng

> Biết mà chưa làm. Chỉ liệt kê thứ đã xác minh, không liệt kê ý tưởng suông.
>
> ⬅️ [10](10-hop-truc-tuyen.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [12](12-tien-do-du-an.md)

---

## 1. Hạn chế đã đo được

**Chưa có so sánh chiến lược chunking.** Không có đối chứng fixed-size / semantic /
hierarchical, không có GraphRAG. Bộ Golden Retrieval 61 ca và runner đã sẵn nên đo được,
nhưng chưa ai làm. **Đừng nói là đã so sánh.**

**Fact-based mất chất liệu hội thoại.** *"Hôm đó mọi người tranh luận thế nào?"* không fact
nào trả lời được. Khối episodic đỡ được phần nào nhưng chưa đo riêng.

**Bộ đo TemplateParser quá nhỏ.** n=34, đúng 1 hàng âm → không đo được độ đặc hiệu. `field_key`
0,6970 nghĩa là 23/33 — một hàng đổi ±3 điểm.

**Router Risk Assessor chưa có số production.** 18,2% giảm gọi đo trên họp chính phủ + FLEURS.
Audio sạch thì cắt được nhiều hơn, audio nhiễu thì gần như gọi hết.

**`person_role` chỉ 0,4444 trên 9 hàng** — nhưng trường này **không có consumer nào phía sau**
(`TruongSuyDoan`, `ParsedField.__slots__`, bảng `template_fields` đều không có). Đã thử suy
tất định từ registry: **tệ hơn** (3/9 vs 4/9) vì registry đánh phần lớn khoá là
`CONTEXT_DEPENDENT`.

## 2. Nợ kỹ thuật

**Monkeypatch luồng chat.** `install_memory_hooks()` thay `chat_service._handle_rag_chat` lúc
chạy. Hoạt động đúng nhưng khiến người đọc code lần theo nhầm nhánh — đọc `chat_service.py`
không thấy dấu vết nào của rerank hay hồ sơ.

**`vai_goi_y` chỉ phủ 7/35 canonical key.** `thanh_vien_tham_du` không map ra `nguoi_tham_du`
dù `VAI_HOP_LE` có vai đó — có vẻ thiếu alias trong `_VAI_THEO_KEY`. Là quyết định miền, chưa sửa.

**Job canonical mồ côi.** Cuộc họp bị xoá mà job còn trong hàng đợi → `RuntimeError: no_segments`
lặp lại khi worker khởi động. Không mất dữ liệu, chỉ ồn. Chỗ sửa đúng: kiểm meeting còn tồn
tại trước khi xử lý, không còn thì bỏ job im lặng. **Chưa làm** — vì nuốt lỗi kiểu đó cũng
làm mất tín hiệu khi audio biến mất vì bug thật.

**Hai test fail cố định.** `test_audio_pipeline_facts.py` — pgvector trên SQLite. Có sẵn từ
trước, không phải hồi quy.

## 3. Việc đã chốt nhưng chưa làm

| Việc | Trạng thái |
|---|---|
| pgvector | Đã bật extension, **chưa** embedding toàn bộ dữ liệu Phase 2 |
| `usage_logs` | Chỉ logging, **chưa** có dashboard/cảnh báo chi phí |
| Personalizer | `user_profiles` đã ghép vào prompt; chưa có luồng tự cập nhật hồ sơ |

## 4. Việc KHÔNG làm — có lý do

**Kafka.** Redis (broker RQ + pub/sub) đủ cho quy mô hiện tại với chi phí vận hành thấp hơn
hẳn. Kafka đáng cân nhắc lại ở Phase 2 nếu cần pipeline phân tích quy mô lớn.

**TTS tổng hợp giọng cho bản tóm tắt audio.** Cắt trực tiếp đoạn gốc bằng ffmpeg theo timestamp
— nghe được giọng thật, và không thể bịa nội dung.

**Chat cạnh file MP3 không nhớ giữa các lần hỏi.** Cố ý. UX là "chỉ hỏi file này".

## 5. Nếu mở rộng — thứ tự đề nghị

1. Đo `fallback_rate` và tỉ lệ gọi DeepSeek trên **lưu lượng thật**, không phải bộ golden.
2. Mở rộng Golden TemplateParser: thêm hàng âm, thêm tài liệu thật thay cho bản dựng lại.
3. Dựng nhánh chunking đối chứng trên cùng bộ Golden Retrieval để trả lời được câu hỏi
   "fact-based có thật sự tốt hơn không".
