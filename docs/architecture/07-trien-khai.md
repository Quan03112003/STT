# 07 — Triển khai

> Chạy ở đâu, deploy bằng gì, biến môi trường nào bắt buộc.
>
> ⬅️ [06](06-luu-tru-va-schema.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [08](08-chat-luong-va-rui-ro.md)

Sơ đồ production: [21](21-kien-truc-production.md). Hướng dẫn VPS: [`docs/guide/deploy-vps.md`](../guide/deploy-vps.md).

---

## 1. Hai đích deploy song song

| | Render | VPS |
|---|---|---|
| Workflow | `.github/workflows/deploy-render.yml` | `deploy-vps.yml` |
| Cách chạy | GHCR image + Deploy Hook | GHCR image + SSH `docker compose pull` |
| LibreOffice | **không** (đổi `.doc`/PDF qua Modal) | **có** (`INSTALL_LIBREOFFICE=true`) |

Cả hai **build image trên runner**, không build trên đích. Lý do đo được: `next build` ngốn
đỉnh ~1,7 GB RAM; cộng dịch vụ đang chạy trên máy 4 GB là gặp OOM killer giữa chừng.

Runner là **self-hosted** ở cả ba workflow — runner GitHub cấp bị chặn bởi spending limit của
org. Runner phải ONLINE thì job mới chạy; không online thì job nằm chờ **im lặng**, không báo lỗi.

## 2. CI/CD **không** deploy Modal

Cả ba workflow chỉ dựng image và đẩy sang Render/VPS. Deploy Modal là **thao tác tay**:

```bash
modal profile activate concainit452005
modal deploy src/modal/modal_app.py            # PhoWhisper
modal deploy src/modal/risk_assessor_v23.py
modal deploy src/modal/templateparser_v5.py
modal deploy deploy/modal_query_rewriter.py
.venv/bin/python scripts/smoke_modal_all.py --profile concainit452005
```

**Toàn bộ 7 app nằm cùng một workspace `concainit452005`, environment `main`.** Trước
30/08/2026 mỗi app một workspace riêng (`thangg05` / `chirio2tien` / `hung-ai-labs`); đã gom
về một mối để deploy và CI/CD chỉ cần đúng một token.

## 3. Xác thực Modal lúc chạy

Backend trên Render/VPS gọi Modal bằng `MODAL_TOKEN_ID` + `MODAL_TOKEN_SECRET` +
`MODAL_ENVIRONMENT=main` lấy từ `.env` của server.

⚠️ **Bẫy đã gặp:** token sai workspace thì `Cls.from_name` báo *"không tìm thấy app"* —
nghe như app chưa deploy, chứ không nghe như sai xác thực. Máy dev không cần hai biến này
(SDK đọc `~/.modal.toml`), server thì **bắt buộc**.

⚠️ **Bẫy thứ hai:** sửa `.env` trên VPS xong phải `up -d --force-recreate`, **không** dùng
`restart` — `restart` dùng lại container cũ với biến đã nướng sẵn lúc tạo. Đã dính đúng bẫy
này ngày 28/08/2026 khi đổi `MODAL_TOKEN_ID`.

## 4. Nơi để trọng số model

| Model | Trọng số nằm đâu | Dựng lại |
|---|---|---|
| Risk Assessor V2.3 | Modal Volume `p034-risk-assessor-models` | `scripts/upload_risk_assessor_v23_modal.py` |
| TemplateParser V5 | Modal Volume `p034-templateparser-models` | `scripts/upload_templateparser_v5_modal.py` |
| QueryRewriter Stage-1 | **Nung vào image** lúc deploy (`add_local_dir`) | file phải có trên đĩa |
| Curator Qwen (shadow) | Modal Volume `p034-curator-models` | `scripts/upload_curator_qwen_modal.py` |

Mọi script upload đều **chốt sha256 và từ chối đẩy nếu lệch**. Với Risk Assessor điều này
bắt buộc: ngưỡng 0,29 được đóng băng TRÊN CHÍNH bộ trọng số đó.

⚠️ QueryRewriter nung trọng số vào image nên `Finetune/QueryRewriter/model/adapter_model.safetensors`
**phải có trên đĩa** thì `modal deploy` mới chạy — mà file đó bị `.gitignore` (`*.safetensors`).
Máy mới phải chép tay.

## 5. Ba tiến trình phải cùng sống

`dev.sh` cục bộ dựng đủ: web + RQ worker + streaming worker + Redis (Docker).
Trên production, worker phải là dịch vụ riêng, hoặc bật `run_worker_in_process=True` nếu chỉ
deploy một service.

## 6. Kiểm tra nhanh sau deploy

```bash
curl -fsS https://<host>/api/v1/health
modal app list --env main                       # phải thấy đủ 7 app "deployed"
.venv/bin/python scripts/smoke_modal_all.py --profile concainit452005
```
