# 09 — Mô hình tự finetune

> Ba model Qwen đang chạy production, một model shadow.
>
> ⬅️ [08](08-chat-luong-va-rui-ro.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [10](10-hop-truc-tuyen.md)

**Nguồn sự thật vận hành: [`Finetune/MODEL_REGISTRY.md`](../../Finetune/MODEL_REGISTRY.md).**
Tài liệu này chỉ nói chúng cắm vào kiến trúc ở đâu.

---

## 1. Ba model ACTIVE

| Model | Nền | Việc | Cắm vào đâu |
|---|---|---|---|
| **Risk Assessor V2.3** | Qwen2.5-3B | Chấm P(Need-Curator) từng đoạn | Trước Curator, [02](02-luong-ghi.md) §3 |
| **QueryRewriter Stage-1** | Qwen2.5-7B | Viết lại câu hỏi hội thoại | Đầu luồng RAG, [05](05-rag-va-truy-hoi.md) §1 |
| **TemplateParser V5** | Qwen3-4B | Đọc mẫu Word, tìm chỗ điền | [10](10-hop-truc-tuyen.md) không liên quan — xem `minutes_autofill_plan.md` |

Trạng thái ACTIVE chứng minh từ `.env` thật, không phải từ tên thư mục:
`CURATOR_RISK_ROUTER_ENABLED=true` · `QUERY_REWRITER_BACKEND=modal` · `TEMPLATE_PARSER_BACKEND=qwen_v5`.

## 2. Curator Qwen — SHADOW, không phải production

`curator_backend = "deepseek"`, `.env` không ghi đè. App `p034-curator-qwen` **có deploy**
nhưng chỉ chạy khi ai đó đổi `CURATOR_BACKEND=qwen` hoặc bật `CURATOR_COMPARE=true`.

Adapter giữ ở `Finetune/_archive/curator/model/` — đó là **bản duy nhất** dựng lại được app
đó, nên đừng xoá dù nó không chạy production.

## 3. Hai nguyên tắc chung, học bằng cách hỏng

**Ngưỡng phải đọc từ artifact, không hardcode.** `curator_risk_router_threshold_path` trỏ vào
`Finetune/RiskAssessor/configs/frozen_threshold.json`. Thiếu file → router **từ chối chạy**.
Lý do: 0,29 được đóng băng TRÊN CHÍNH bộ trọng số đó; đẩy nhầm checkpoint khác là ngưỡng mất
hết ý nghĩa mà không ai biết.

**Prompt phục vụ phải khớp prompt train — từng byte.** TemplateParser từng trả `field_key`
tiếng Anh và làm hỏng cả lô, chỉ vì bản deploy dùng prompt tiếng Anh không có danh sách khoá,
trong khi lúc train là prompt tiếng Việt **kèm 35 canonical key**. LoRA rơi ra ngoài phân bố
huấn luyện thì tiên nghiệm của model nền thắng. `field_key` đúng: 0,0000 → 0,6970 sau khi
chép lại đúng prompt.

## 4. Đường lùi theo từng hàng, không phải theo cả lô

TemplateParser: Qwen là model **chính**. Hàng nào Qwen trả về không dùng được theo hợp đồng
sản xuất thì **riêng hàng đó** mới hỏi DeepSeek; hàng hợp lệ không bao giờ bị gọi lại, và
DeepSeek **không được ghi đè** lên hàng hợp lệ.

Chỉ số phải theo dõi là **`fallback_rate`**, không phải "lô có chạy trọn không". Một lô 100%
thành công nhờ DeepSeek gánh nửa số hàng là một lô **đang hỏng**.

Đo 30/08/2026: Golden 34 hàng và 89 ứng viên từ 6 mẫu Word thật — `fallback_rate` = **0,0000**
ở cả hai.

## 5. Kho artifact

```
Finetune/
├── MODEL_REGISTRY.md          ← đọc cái này trước
├── QueryRewriter/  RiskAssessor/  TemplateParser/
│     model/ configs/ datasets/ benchmarks/ history/ README.md
├── _shared/corpus/            dữ liệu thô ~1,8 GB (gitignore)
└── _archive/curator/          model không chạy production
```

Mỗi model có `configs/MODEL_LOCK.json` với **hash tính thật**, không chép tay.
