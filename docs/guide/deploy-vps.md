# Deploy lên VPS (BKNS — Ubuntu 22.04, 2 vCPU / 4 GB / 40 GB)

Hướng dẫn dựng bản chạy thật trên VPS. Đọc một lượt trước khi làm — có vài bước phải đúng
thứ tự, đặc biệt là DNS phải trỏ xong **trước khi** khởi động Caddy.

Kiến trúc: VPS chỉ chạy HTTP, render `.docx` và Next SSR. Mọi thứ nặng nằm ngoài — STT và
embedding trên Modal, database trên Neon, audio trên Cloudflare R2.

```
Internet ──HTTPS──> Caddy ─┬─> frontend  (Next.js standalone)
                           └─> backend   (FastAPI) ──> redis ──> worker (RQ)
                                              │
                                              ├──> Neon (Postgres)
                                              ├──> Cloudflare R2 (audio)
                                              └──> Modal (STT, embedding)
```

---

## 0. Chuẩn bị (làm trước khi tạo VPS)

| Việc | Ghi chú |
|---|---|
| Tên miền | Mua ở đâu cũng được, không cần mua ở BKNS |
| Tài khoản Neon | Đã có sẵn từ giai đoạn dev |
| Cloudflare R2 | Đã có sẵn |
| Modal | Đã có sẵn (workspace `concainit452005`) |

---

## 1. Tạo VPS

Chọn **Ubuntu-22-x64** trong danh sách hệ điều hành của BKNS. Đây là bản LTS mới nhất họ
có; 24.04 chưa xuất hiện trong danh sách.

Ô **Tên miền/Hostname** chỉ là tên nội bộ của máy, không đăng ký gì cả — điền `p034`.

> **Đừng chọn** Cyberpanel/aaPanel: chúng cài sẵn panel quản trị hosting, chiếm RAM và giữ
> cổng 80/443, xung đột với Caddy. Cũng đừng chọn Windows Server: nó ăn ~1,5 GB RAM chỉ để
> chạy không, và nhánh Word COM trong code chỉ dành cho máy dev (xem docstring
> `docx_to_pdf.py` — Microsoft không hỗ trợ tự động hoá Office phía máy chủ).

---

## 2. Trỏ DNS

Ở trang quản lý DNS của **nhà cung cấp tên miền**, thêm 2 bản ghi:

| Type | Name | Trỏ tới | Vai trò |
|---|---|---|---|
| `A` | `app` (hoặc tên bạn chọn) | IPv4 của VPS | `DOMAIN` — nơi người dùng thật sự vào |
| `A` | `api` | IPv4 của VPS | `API_DOMAIN` — backend |
| `A` | `@` | IPv4 của VPS | `REDIRECT_DOMAIN` — chỉ đẩy sang `DOMAIN` |

TTL 300 cho cả ba lúc mới dựng, để đổi ý còn sửa nhanh.

Đợi 5–30 phút rồi kiểm **cả ba**:

```bash
nslookup app.domain.com
nslookup api.domain.com
nslookup domain.com
```

Ra đúng IP của VPS mới đi tiếp. **Chưa trỏ xong mà đã chạy Caddy thì Let's Encrypt từ
chối, và mỗi lần thất bại đều tính vào hạn mức 5 lần/tuần cho cùng bộ tên miền** — chạm
trần thì phải chờ sang tuần.

Điều này áp cho **từng tên miền một**: thêm một tên miền mới vào `.env` rồi khởi động lại
Caddy trước khi bản ghi A của nó kịp lan là đốt một lượt trong hạn mức, dù hai tên miền cũ
vẫn chạy tốt. Trỏ DNS trước, kiểm bằng `nslookup`, xong mới sửa `.env`.

### Vì sao tách `api.` thành tên miền con

`domain.com` và `api.domain.com` được trình duyệt coi là **cùng một "site"** (site tính
theo eTLD+1). Nhờ vậy cookie refresh token đi qua lại bình thường.

Nếu để frontend và backend ở hai tên miền gốc khác nhau thì thành khác site, cookie bắt
buộc `SameSite=None; Secure`, và Safari cùng chế độ chặn cookie bên thứ ba của Chrome sẽ
chặn nó — đăng nhập xong F5 là mất phiên.

---

## 3. Cài Docker trên VPS

SSH vào máy rồi:

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker            # nạp lại nhóm, khỏi phải đăng xuất
docker version           # xác nhận chạy được không cần sudo
```

Thêm **2 GB swap** — không phải để chạy thường xuyên, mà để một đợt tăng đột biến không bị
OOM killer giết ngang:

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

---

## 4. Đưa file cấu hình lên VPS

VPS **không cần toàn bộ mã nguồn** — chỉ cần 2 file cấu hình, vì image đã dựng sẵn:

```bash
mkdir -p ~/p034/deploy && cd ~/p034

# Lấy 2 file từ repo (hoặc scp từ máy bạn lên)
curl -O https://raw.githubusercontent.com/AI20K-Build-Phase-Cohort-3/P-034/main/docker-compose.vps.yml
curl -o deploy/Caddyfile https://raw.githubusercontent.com/AI20K-Build-Phase-Cohort-3/P-034/main/deploy/Caddyfile
curl -o .env.example https://raw.githubusercontent.com/AI20K-Build-Phase-Cohort-3/P-034/main/.env.vps.example
```

Repo đang private thì `curl` không lấy được — dùng `scp` từ máy dev:

```powershell
scp docker-compose.vps.yml .env.vps.example root@<IP>:~/p034/
scp deploy/Caddyfile root@<IP>:~/p034/deploy/
```

---

## 5. Điền `.env`

```bash
cd ~/p034
cp .env.vps.example .env
nano .env
```

Chép phần lớn giá trị từ `.env` đang chạy được ở máy dev sang, rồi **đổi 6 biến bắt buộc**:

```bash
APP_ENV=production
JWT_SECRET_KEY=<sinh mới, xem bên dưới>
DOMAIN=app.domain.com
API_DOMAIN=api.domain.com
REDIRECT_DOMAIN=domain.com
CORS_ORIGINS=https://app.domain.com
FRONTEND_URL=https://app.domain.com
GOOGLE_REDIRECT_URI=https://api.domain.com/api/v1/auth/google/callback
```

`CORS_ORIGINS` và `FRONTEND_URL` phải là `DOMAIN`, KHÔNG phải `REDIRECT_DOMAIN`: người dùng
luôn bị đẩy về `DOMAIN` nên mọi request đều xuất phát từ đó. Để tên miền gốc ở đây thì trình
duyệt chặn hết vì origin không khớp.

Sinh khoá JWT mới:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

> App **từ chối khởi động** nếu `APP_ENV=production` mà khoá vẫn là bản dev. Đó là chủ ý,
> xem `Settings._check_production_secrets`.

Nhớ khai thêm redirect URI mới ở **Google Cloud Console → Credentials → OAuth client**.
Lệch một ký tự (kể cả dấu `/` cuối) là Google trả `redirect_uri_mismatch`.

---

## 6. Đăng nhập GHCR trên VPS

Image nằm ở GHCR private nên phải đăng nhập trước khi kéo. Tạo **Personal Access Token**
(classic) với quyền `read:packages` tại `github.com/settings/tokens`:

```bash
echo "<PAT>" | docker login ghcr.io -u <github-username> --password-stdin
```

---

## 7. Khởi động

```bash
cd ~/p034
docker compose -f docker-compose.vps.yml config    # kiểm cú pháp trước
docker compose -f docker-compose.vps.yml pull
docker compose -f docker-compose.vps.yml up -d
docker compose -f docker-compose.vps.yml ps
```

Xem Caddy có xin được chứng chỉ không:

```bash
docker compose -f docker-compose.vps.yml logs -f caddy
```

Thấy `certificate obtained successfully` là xong. Mở `https://domain.com`.

---

## 8. Deploy tự động về sau

Workflow [`.github/workflows/deploy-vps.yml`](../../.github/workflows/deploy-vps.yml) dựng
image trên runner, đẩy lên GHCR, rồi SSH vào VPS bảo nó kéo về. Cần khai ở repo
**Settings → Secrets and variables → Actions**:

| Loại | Tên | Giá trị |
|---|---|---|
| Variable | `VPS_API_URL` | `https://api.domain.com` |
| Secret | `VPS_HOST` | IPv4 của VPS |
| Secret | `VPS_USER` | `root` (hoặc user bạn dùng) |
| Secret | `VPS_SSH_KEY` | Nội dung khoá riêng SSH |
| Secret | `VPS_APP_DIR` | `/root/p034` |

Tạo cặp khoá riêng cho CI (đừng dùng khoá cá nhân):

```bash
ssh-keygen -t ed25519 -f ~/.ssh/p034_deploy -N ""
ssh-copy-id -i ~/.ssh/p034_deploy.pub root@<IP>
cat ~/.ssh/p034_deploy        # dán toàn bộ vào secret VPS_SSH_KEY
```

> **Workflow chạy trên `self-hosted` runner.** Đo được 2026-08-26: không có runner nào
> online, nên push lên `main` hôm đó không kích hoạt workflow nào. Runner phải bật thì job
> mới chạy — không bật thì job nằm chờ im lặng chứ không báo lỗi.

---

## 9. Những điều đã đo, đừng đổi nếu chưa đo lại

### Không build trên VPS

`next build` ngốn đỉnh **~1,7 GB RAM** (đo 2026-08-26). Cộng dịch vụ đang chạy (~1 GB) là
~2,7 GB trên máy 4 GB — lọt, nhưng gặp lúc có job xuất PDF chen vào là OOM killer giết
ngang. Vì thế `docker-compose.vps.yml` **không có `build:`**, chỉ kéo image sẵn.

### Giữ `STT_BACKEND` và `EMBEDDING_BACKEND` ở `modal`

2 vCPU không chạy nổi PhoWhisper + diarization tại chỗ. Đổi sang `local` là máy đứng hình.

### Đừng tự host Postgres

Giữ trên Neon. 4 GB vừa đủ cho ứng dụng, thêm Postgres vào là tranh RAM với worker.

### LibreOffice có trong image VPS, không có trong image Render

`Dockerfile` cài LibreOffice sau `ARG INSTALL_LIBREOFFICE=false`:

```
Render : docker build .                              -> khong co LibreOffice (512 MB RAM)
VPS    : docker build --build-arg INSTALL_LIBREOFFICE=true .   -> +581 MB image
```

Đo thật trong container (2026-08-27, file `.doc` 33 KB):

| | Không LibreOffice | Có LibreOffice |
|---|---|---|
| Kích thước image | 187 MB | 768 MB (+581 MB) |
| Chuyển `.doc` → `.docx` | ~9,8 s (một vòng đi Modal) | **921 ms** tại chỗ |

Bản `.docx` do container sinh ra đã kiểm: `python-docx` đọc được 26 đoạn + 2 bảng, máy quét
nhận đúng 9 trường.

Vì thế `.env` trên VPS đặt `PDF_BACKEND=local`. Image kéo về phải là tag **`:vps`**, không
phải `:latest` (bản Render, không có LibreOffice).

### Tài nguyên đã đo

| Thành phần | RAM lúc chạy |
|---|---|
| Backend FastAPI | 166 MB |
| RQ worker | 68 MB |
| Next.js standalone | ~150–250 MB |
| Redis | 10 MB |
| LibreOffice (chỉ lúc chuyển, xong là tắt) | 225 MB |
| Linux + Docker daemon | ~400 MB |
| **Tổng** | **~1,0–1,2 GB / 4 GB** |

CPU lúc rảnh: 0,39% của một nhân. Render một `.docx`: 76 ms (~13 bản/giây/nhân).

---

## 10. Vận hành

```bash
cd ~/p034

# Xem log
docker compose -f docker-compose.vps.yml logs -f backend worker

# Khởi động lại sau khi sửa .env
#
# PHẢI là `up -d`, KHÔNG dùng `restart`. `restart` dùng lại container cũ với biến môi trường
# đã nướng sẵn lúc tạo, nên sửa .env xong `restart` là biến CŨ vẫn còn — đã dính đúng bẫy này
# ngày 28/08/2026 khi đổi MODAL_TOKEN_ID: file đã đổi mà trong container vẫn là token cũ.
# Kiểm chứng:  docker compose -f docker-compose.vps.yml exec backend printenv TEN_BIEN
docker compose -f docker-compose.vps.yml up -d --force-recreate backend worker

# Quay lui bản cũ: ghim SHA trong .env rồi up lại
echo 'BACKEND_IMAGE=ghcr.io/ai20k-build-phase-cohort-3/p-034:<sha>' >> .env
docker compose -f docker-compose.vps.yml up -d backend worker

# Dọn image cũ khi đĩa đầy dần
docker image prune -a -f

# Log truy cập (bật từ 28/08/2026, sau sự cố chèn mã độc). Nằm trong volume `caddy-logs`
# nên còn nguyên qua các lần dựng lại container. Xoay vòng: 10 file × 10 MB, giữ 30 ngày.
docker compose -f docker-compose.vps.yml exec caddy tail -f /var/log/caddy/access.log

# Tìm theo IP hoặc đường dẫn — mỗi dòng là một JSON
docker compose -f docker-compose.vps.yml exec caddy   sh -c 'grep "\"uri\":\"/login" /var/log/caddy/access.log | tail -20'
```

**Sửa `src/` xong phải khởi động lại CẢ backend LẪN worker** — worker là tiến trình riêng,
không bao giờ tự nạp lại code. Đây là hai lần mất thời gian nhất trong giai đoạn dev, xem
[`tu-dong-dien-bien-ban.md`](tu-dong-dien-bien-ban.md) §9. Trên VPS thì `docker compose up
-d` đã lo đủ vì cả hai dùng chung image.
