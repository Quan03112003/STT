# 12 — Tiến độ dự án

> Cập nhật 30/08/2026. Chỉ ghi trạng thái xác minh được từ mã nguồn và bộ đo.
>
> ⬅️ [11](11-han-che-va-huong-mo-rong.md) · [Mục lục](ARCHITECTURE.md)

---

## 1. Đã chạy được end-to-end

| Hạng mục | Trạng thái |
|---|---|
| Auth (JWT + Google OAuth2, refresh token httpOnly) | Xong |
| Nhắn tin cá nhân/nhóm, text + voice | Xong |
| Tóm tắt cuộc họp từ MP3 | Xong — upload → R2 → STT → Curator → tóm tắt |
| Chat RAG + trích dẫn nguồn | Xong |
| Họp trực tuyến (LiveKit) + phụ đề trực tiếp | Xong |
| Biên bản Word tự động điền | Xong — có cả mẫu dựng sẵn, không bắt tải về |
| Hàng đợi nền | Xong — **RQ** (đã chốt, thay `BackgroundTasks`) |

## 2. Quyết định đã chốt

| Câu hỏi | Chốt |
|---|---|
| RQ hay Celery | **RQ** |
| pgvector Phase 1 | Bật extension, **chưa** embedding toàn bộ |
| Theo dõi chi phí | Bảng `usage_logs` tối giản, chưa có cảnh báo |
| WebRTC | **LiveKit Cloud** |
| Curator backend | **DeepSeek** — Qwen Curator là shadow |
| QueryRewriter | Stage-1 tự host **đang chạy** (`QUERY_REWRITER_BACKEND=modal`) |
| Workspace Modal | Gom về **một** — `concainit452005` / env `main` |

## 3. Ba model Qwen tự finetune — đang chạy production

Xem [09](09-mo-hinh-tu-finetune.md) và [`Finetune/MODEL_REGISTRY.md`](../../Finetune/MODEL_REGISTRY.md).

Số mới nhất: [08](08-chat-luong-va-rui-ro.md) §2.

## 4. Việc mở

- Giới hạn số thành viên/nhóm chat — chỉ là validation ở service, không đổi schema.
- Giới hạn số người/cuộc họp — ảnh hưởng chi phí LiveKit.
- Có cắt QueryRewriter sang Stage-1 hoàn toàn không — benchmark vẫn xếp DeepSeek trên,
  nhưng biên rất mỏng nên cần đo lại trên bộ chưa dùng.
- Có mở rộng bộ Golden TemplateParser không — xem [11](11-han-che-va-huong-mo-rong.md) §5.

## 5. Nhật ký thay đổi lớn gần đây

| Ngày | Việc |
|---|---|
| 30/08 | Viết lại toàn bộ `docs/architecture` từ mã nguồn hiện tại |
| 30/08 | Biên bản ghi giờ Việt Nam thay vì UTC (trước đó **sai một ngày**) |
| 30/08 | Toast mang mức độ riêng — trước đó mọi thông báo đều hiện dấu ✗ đỏ |
| 30/08 | Mẫu biên bản dựng sẵn: dùng thẳng, không bắt tải về rồi tải lên lại |
| 30/08 | TemplateParser: DeepSeek cứu **từng hàng**, Qwen vẫn là model chính |
| 30/08 | Sửa gốc TemplateParser: prompt phục vụ khớp prompt train (`field_key` 0,0 → 0,697) |
| 30/08 | Dọn `Finetune/` 3,44 GB → 2,1 GB, dựng `MODEL_REGISTRY.md` |
| 29/08 | Tích hợp Curator Risk Router V2.3 vào luồng transcript |
