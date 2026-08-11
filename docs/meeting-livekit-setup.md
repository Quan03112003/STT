# Hướng dẫn cài Meeting + LiveKit (nhánh `quanhm`)

Sau khi `git pull` nhánh `quanhm`, làm đủ các bước dưới đây trước khi chạy phòng họp.  
Thiếu deps hoặc env thì backend vẫn có thể boot, nhưng **vào phòng / ghi âm sẽ lỗi**.

---

## 1. Lấy code

```bash
git fetch origin
git checkout quanhm
git pull origin quanhm
```

---

## 2. Backend (Python)

### 2.1. Cài dependency

Trong thư mục gốc repo:

```bash
python -m venv .venv

# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt
```

Bắt buộc có package **`livekit-api`**. Nếu quên `pip install`, uvicorn sẽ crash khi import module meeting.

### 2.2. File `.env`

```bash
copy .env.example .env
# macOS / Linux: cp .env.example .env
```

Điền tối thiểu:

| Biến | Bắt buộc | Ghi chú |
|------|----------|---------|
| `DATABASE_URL` | Có | Postgres / Neon như team đang dùng |
| `JWT_SECRET_KEY` | Có | Giống môi trường local hiện tại |
| `LIVEKIT_URL` | Có (để họp) | Ví dụ `wss://xxxx.livekit.cloud` |
| `LIVEKIT_API_KEY` | Có (để họp) | Lấy từ LiveKit Cloud → Settings → Keys |
| `LIVEKIT_API_SECRET` | Có (để họp) | Cùng chỗ với API Key |

Đoạn mẫu trong `.env`:

```env
LIVEKIT_URL=wss://xxxx.livekit.cloud
LIVEKIT_API_KEY=APIxxxxxxxx
LIVEKIT_API_SECRET=xxxxxxxxxxxxxxxx
```

> Xin key thật từ thành viên đang giữ project LiveKit Cloud (không commit key lên git).

### 2.3. Migration DB

```bash
alembic upgrade head
```

### 2.4. Chạy API

Port `8000` đôi khi bị chiếm — có thể dùng `8001`:

```bash
uvicorn src.main:app --reload --port 8001
```

Swagger: http://127.0.0.1:8001/docs  
App title đúng: **AI20K Agent**.

---

## 3. Frontend (Next.js)

### 3.1. Cài dependency

```bash
cd frontend
npm install
```

Bắt buộc có package **`livekit-client`**.

### 3.2. File `.env.local`

```bash
copy .env.local.example .env.local
# macOS / Linux: cp .env.local.example .env.local
```

Điền:

```env
NEXT_PUBLIC_API_URL=http://localhost:8001
NEXT_PUBLIC_LIVEKIT_URL=wss://xxxx.livekit.cloud
NEXT_PUBLIC_USE_MOCK=false
NEXT_PUBLIC_USE_MOCK_AUTH=false
```

| Biến | Ghi chú |
|------|---------|
| `NEXT_PUBLIC_API_URL` | Phải trùng port backend (`8001` nếu bạn chạy như trên) |
| `NEXT_PUBLIC_LIVEKIT_URL` | **Cùng giá trị** `LIVEKIT_URL` ở backend `.env` |

### 3.3. Chạy FE

```bash
npm run dev
```

Mở http://localhost:3000 → vào dashboard Zoom / Meeting.

---

## 4. Checklist nhanh trước khi test họp

- [ ] `pip install -r requirements.txt` (có `livekit-api`)
- [ ] `npm install` trong `frontend/` (có `livekit-client`)
- [ ] Backend `.env` có đủ 3 biến LiveKit
- [ ] FE `.env.local` có `NEXT_PUBLIC_LIVEKIT_URL`
- [ ] `NEXT_PUBLIC_API_URL` đúng port backend
- [ ] Backend + FE đang chạy
- [ ] Browser cho phép mic

### Test tối thiểu

1. Host tạo phòng → Member join (2 trình duyệt / 2 account).
2. Bật mic, nói vài câu.
3. Host **Kết thúc**.
4. History: tải được **1 file MP3 mix**.
5. Trên server, kiểm tra file từng người (không hiện UI download riêng):

```text
data/meeting_recordings/{meeting_id}/speakers/{user_id}.mp3
```

---

## 5. Lỗi hay gặp

| Triệu chứng | Nguyên nhân thường gặp | Cách xử lý |
|-------------|------------------------|------------|
| Uvicorn crash lúc start, mention `livekit` | Chưa cài `livekit-api` | `pip install -r requirements.txt` |
| FE build/runtime lỗi `livekit-client` | Chưa `npm install` | `cd frontend && npm install` |
| API trả `livekit_not_configured` | Thiếu `LIVEKIT_*` trong `.env` | Điền 3 biến rồi restart uvicorn |
| Vào phòng nhưng không nghe / không connect | Sai hoặc thiếu `NEXT_PUBLIC_LIVEKIT_URL` | Sửa `.env.local`, restart `npm run dev` |
| FE gọi API 404 / network error | Sai port (`8000` vs `8001`) | Khớp `NEXT_PUBLIC_API_URL` với uvicorn |
| Docs mở ra app khác (vd. Day 13) | Đang trúng process khác trên port | Đổi port hoặc tắt process cũ |

---

## 6. Phạm vi code trên nhánh này

**Có trong scope:**

- Join phòng qua LiveKit Cloud (SFU)
- Ghi mic từng user → upload MP3 theo `user_id` khi leave / end
- Mix MP3 cho history (như trước)

**Không cần cài thêm** (trừ khi bạn làm STT riêng):

- `faster-whisper`, `noisereduce`, `scipy`… — chỉ dùng khi gọi pipeline transcript audio; **không** bắt buộc để họp + lưu MP3.

STT / `transcript_segments` do người khác phụ trách — đừng mở rộng phần đó trừ khi được giao.

---

## 7. Tài liệu liên quan

- Phân tích diarization (thiết kế, không phải setup): [`meeting-speaker-diarization.md`](./meeting-speaker-diarization.md)
- Env mẫu backend: [`.env.example`](../.env.example)
- Env mẫu frontend: [`frontend/.env.local.example`](../frontend/.env.local.example)
