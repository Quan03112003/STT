# Kiến trúc production

Bản chụp hệ thống đang chạy thật, kèm số đo lấy trực tiếp từ VPS ngày 27/08/2026. Mọi con số
dưới đây là **đo được**, không phải ước lượng — chỗ nào chưa đo thì ghi rõ là chưa đo.

Nguyên tắc xuyên suốt: **VPS chỉ làm việc nhẹ**. Nó phục vụ HTTP, render `.docx` và chạy Next
SSR. Mọi thứ nặng (STT, embedding, LLM) đẩy ra dịch vụ ngoài, vì máy chỉ có 2 vCPU / 4 GB.

---

## Toàn cảnh

```mermaid
flowchart TB
    subgraph NGUOI["Người dùng"]
        BROWSER["Trình duyệt"]
    end

    subgraph VPS["VPS — BKNS, Việt Nam · 2 vCPU / 4 GB"]
        CADDY["Caddy<br/>HTTPS tự động"]
        FE["frontend<br/>Next.js standalone<br/>~113 MB"]
        BE["backend<br/>FastAPI + uvicorn<br/>172 MB lúc khởi động"]
        WK["worker<br/>RQ · hàng đợi audio<br/>~47 MB"]
        RD[("redis<br/>~5 MB")]
    end

    subgraph NGOAI["Dịch vụ ngoài"]
        NEON[("Neon Postgres<br/>ap-southeast-1 Singapore")]
        R2[("Cloudflare R2<br/>audio + bản ghi")]
        DS["DeepSeek<br/>deepseek-chat"]
    end

    subgraph MODAL["Modal · workspace concainit452005"]
        STT["p034-stt-gpu<br/>PhoWhisperGPU"]
        EMB["p034-embed<br/>VietnameseEmbedder"]
        QR["p034-query-rewriter<br/>Qwen2.5-7B + LoRA<br/>min_containers=1"]
        LO["p034-libreoffice<br/>dự phòng"]
    end

    BROWSER -->|HTTPS| CADDY
    CADDY -->|c3-app-034.vinavoice.id.vn| FE
    CADDY -->|api.vinavoice.id.vn| BE
    BE --> RD
    RD --> WK
    BE --> NEON
    WK --> NEON
    BE --> R2
    WK --> R2
    BE --> DS
    BE --> QR
    BE --> EMB
    WK --> STT
    WK --> EMB
```

---

## Tên miền

| Địa chỉ | Vai trò |
|---|---|
| `c3-app-034.vinavoice.id.vn` | **Chính** — nơi người dùng vào |
| `vinavoice.id.vn` | Chuyển hướng 301 sang địa chỉ chính, giữ nguyên đường dẫn + query |
| `api.vinavoice.id.vn` | Backend |

`api.` phải **cùng tên miền gốc** với địa chỉ chính. Trình duyệt tính "site" theo eTLD+1, nên
`c3-app-034.vinavoice.id.vn` và `api.vinavoice.id.vn` là cùng site — cookie refresh token đi
lại bình thường. Tách sang tên miền gốc khác là cookie buộc `SameSite=None`, rồi Safari và chế
độ chặn cookie bên thứ ba của Chrome chặn nó: đăng nhập xong F5 là mất phiên.

---

## Vì sao web và worker là hai container

Đã kiểm bằng runtime, không phải đọc file cấu hình:

```
backend    uvicorn src.main:app        hostname dcc99a848234
worker     python scripts/rq_worker.py hostname 8df03a7d4ccd

RQ worker đăng ký với Redis:  hostname 8df03a7d4ccd  ← đúng container worker
RUN_WORKER_IN_PROCESS = false ở CẢ HAI
```

Job STT dài 15–20 phút. Gộp chung thì một lần restart web giết ngang job đang chạy, và web
đứng hình khi worker bận. Hai container dùng **chung một image**, chỉ khác lệnh chạy — không
dựng image thứ hai cho cùng một bộ mã.

---

## Nhanh chậm nằm ở đâu

Một tin nhắn chat mất **1.413–1.795 ms**, nhưng chỉ tiêu **48–77 ms CPU** — tức **~96% thời
gian CPU nằm không, chờ mạng**. Nâng cấu hình VPS không rút ngắn được gì.

```
LLM trả lời (DeepSeek)   ~1.000-1.500 ms   70%
SQL (2 câu)                 tuỳ khoảng cách tới DB
rewriter                    0 ms ở câu đầu — bỏ qua khi chưa có lịch sử
```

Ba quyết định đã đo và chốt:

**Bỏ rewriter khi lịch sử rỗng.** Rewriter giải đại từ dựa vào lượt trước; chưa có lượt nào thì
không có gì để giải. Đo 5/6 câu tiếng Việt có dấu trả về y nguyên. Cắt được ~1,3 s ở câu đầu.
Câu thứ hai trở đi vẫn chạy bình thường. Tắt bằng `QUERY_REWRITER_BO_QUA_KHI_RONG=false`.

**`min_containers=1` cho rewriter.** Modal co container về 0 sau vài phút nhàn rỗi; lượt gọi
nguội đo được **37 giây**. Giữ một container sống đổi lấy tiền GPU chạy suốt.

> **Cập nhật 28/08/2026 — rewriter đã chuyển sang `deepseek`.** App `p034-query-rewriter`
> (Qwen2.5-7B + LoRA) bị xoá khỏi workspace Modal, và **file deploy của nó không có trong
> repo** (đã tìm cả lịch sử git) nên không dựng lại được.
>
> Điều đáng nói: production **không hỏng** — mã có sẵn đường dự phòng, Modal chết thì tự
> chuyển sang DeepSeek và câu trả lời vẫn đúng. Nhưng mỗi lượt phải chờ Modal báo lỗi trước:
>
> ```
> QUERY_REWRITER_BACKEND=modal     12,54 s   (cho Modal loi roi moi goi DeepSeek)
> QUERY_REWRITER_BACKEND=deepseek   1,12 s   (do lai 3 lan: 4,91 / 1,12 / 1,44)
> ```
>
> Đổi thiết lập **không làm chất lượng kém đi** vì đường dự phòng vốn đã dùng DeepSeek — chỉ
> cắt bỏ ~11 giây chờ vô ích. Muốn quay lại Qwen thì phải tìm được file deploy trước; đừng
> đổi ngược về `modal` khi app chưa tồn tại.

**Database chuyển sang Singapore.** Ở `us-east-2` (Ohio) thì `SELECT 1` — câu rẻ nhất có thể —
mất **237 ms**, vì đó là khoảng cách chứ không phải xử lý. Đo độ trễ mạng từ VPS:

| Region | RTT |
|---|---|
| us-east-2 (Ohio) | 270 ms |
| **ap-southeast-1 (Singapore)** | **60 ms** |
| ap-northeast-1 (Tokyo) | 80 ms |
| eu-central-1 (Frankfurt) | 222 ms |

> Đã đổi `DATABASE_URL` sang Singapore, nhưng **chưa đo lại `SELECT 1` từ VPS** sau khi đổi.
> Con số 60 ms ở trên là RTT tới AWS Singapore, không phải tới đúng endpoint Neon.

---

## Bảng chuyển `.doc` và xuất PDF

`PDF_BACKEND=local`: image VPS cài sẵn LibreOffice (`INSTALL_LIBREOFFICE=true`, +581 MB image).

```
chuyen .doc -> .docx    921 ms tai cho   |  ~9,8 s neu di vong Modal
```

`p034-libreoffice` trên Modal là **dự phòng**, hiện không nằm trên đường chạy. Giữ nó để nếu
đổi `PDF_BACKEND=modal` hoặc image mất LibreOffice thì không gãy.

---

## Lớp phòng thủ sau sự cố chèn mã độc (28/08/2026)

Ngày 27/08 site bị chèn mã độc ClickFix vào bộ nhớ đệm SSR của Next.js: một thẻ
`<script src="data:text/javascript;base64,...">` nằm trong `<head>` của trang `/login`, tải
tiếp mã từ hợp đồng trên BSC testnet rồi đầu độc clipboard người dùng. Bốn thay đổi độc lập,
mỗi cái chặn một khâu khác nhau:

| Lớp | Việc đã làm | Chặn được gì |
|---|---|---|
| Vá gốc | Next.js `15.5.2` → `15.5.24` | 7 advisory cache poisoning, tất cả có cận trên ≤ 15.5.21 |
| Chặn thi hành | CSP không cho `data:` trong `script-src` | Đúng dạng mã đã bị chèn, kể cả lỗ hổng chưa biết |
| Giới hạn thiệt hại | `s-maxage` 31536000 → 300 giây | Bản nhiễm tự hết sau 5 phút thay vì nằm một năm |
| Truy vết | Bật log truy cập Caddy | Lần sau còn biết request nào, từ IP nào |

**CSP đã đo bằng phép thử đối chứng, không phải tin suông.** Dựng lại đúng đòn tấn công —
cùng một trang, cùng payload `data:` trong `<head>` — rồi chạy Chrome headless hai lần:

```
khong CSP : payload CHAY     (beacon ve server: 1 lan)
co CSP    : payload BI CHAN  (beacon ve server: 0 lan)
```

Phép thử đầu tiên của tôi cho kết quả 0/0 — tưởng CSP có tác dụng, thật ra là khung đo hỏng,
payload không chạy ngay cả khi không có CSP. Chỉ khi dựng lại trên trang tối giản mới ra được
cặp số 1/0 nói trên. **Số 0 một mình không chứng minh được gì; phải có nhóm đối chứng.**

`'unsafe-inline'` vẫn phải để ở cả `script-src` lẫn `style-src`: mã nguồn có 74 chỗ
`style={{...}}`, và Next.js nhúng dữ liệu hydrate bằng thẻ script inline. Siết nốt phải dựng
nonce theo từng request. Dù vậy vẫn chặn được `data:` — tức chặn đúng đòn đã dính.

**Việc "tắt cache theo query string" hoá ra không cần.** Đo lại thì `/login` và
`/login?utm_source=zalo` trả về **cùng một ETag** `9wjqagt0b2azr`, tức query string không hề
tạo bản ghi cache riêng. Vấn đề thật chỉ là thời hạn một năm.

Header tĩnh `/_next/static/*` vẫn giữ `max-age=31536000, immutable` — tên file có mã băm nên
đệm dài là đúng, chỉ hạ đệm của trang HTML.

---

## Hai vấn đề đã biết, chưa sửa

**Backend phình lên ~1 GB.** Đo được: khởi động sạch 172 MB, `torch` không có trong bản đồ bộ
nhớ; sau 11 phút chạy thì **1.040 MB** và torch/scipy/sklearn/pandas đều đã nạp. Trần container
là 1 GiB — lúc bắt được chỉ còn 94 MB dư trước khi OOM killer ra tay.

Đã loại ba giả thiết bằng đo: import `src.main` (168 MB, không torch), chạy lifespan (168 MB,
không torch), và live-meeting STT (log không có phiên nào). Nghi vấn còn lại là WebSocket họp
trực tiếp — `meeting_stream_service.py` import `get_whisper_model` lúc chạy, mà WebSocket do
uvicorn phục vụ, tức **trong tiến trình web**. Chưa bắt được tận tay.

**Healthcheck của worker luôn đỏ.** Nó thừa hưởng `HEALTHCHECK` của `Dockerfile` (viết cho
backend, gọi `http://localhost:8000/health`), nhưng worker không chạy web server nào. Worker
vẫn làm việc bình thường. Hại thật: ai đó thêm `depends_on: condition: service_healthy` trỏ vào
worker thì compose treo vĩnh viễn.

---

## Deploy

VPS dựng image tại chỗ từ `src-build/`, chưa qua CI. Workflow `.github/workflows/deploy-vps.yml`
đã viết nhưng **chưa chạy được**: `GITHUB_TOKEN` bị org chặn quyền đẩy package lên GHCR
(`denied: denied`), và chưa khai secrets `VPS_*`. Cổng SSH của VPS là **26266**, không phải 22 —
`appleboy/ssh-action` mặc định 22 nên phải khai `port`.

Dựng frontend ngốn đỉnh **~1,7 GB RAM**. Dừng container frontend trước khi build để chừa chỗ.
