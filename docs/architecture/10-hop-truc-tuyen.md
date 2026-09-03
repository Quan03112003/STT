# 10 — Họp trực tuyến & streaming

> LiveKit, phụ đề trực tiếp, ghi âm, và những chỗ dễ hỏng.
>
> ⬅️ [09](09-mo-hinh-tu-finetune.md) · [Mục lục](ARCHITECTURE.md) · ➡️ [11](11-han-che-va-huong-mo-rong.md)

---

## 1. Ba luồng chạy song song trong một cuộc họp

| Luồng | Đường đi | Mục đích |
|---|---|---|
| **Video/audio** | LiveKit SFU (cloud) | Người nghe thấy nhau |
| **Phụ đề trực tiếp** | Redis Stream → streaming worker → WebSocket | Chữ hiện ngay khi nói |
| **Ghi âm bền vững** | MediaRecorder → segment `.webm` → đĩa + R2 | Nguồn cho transcript cuối |

Ba luồng **độc lập**: phụ đề chết không làm mất bản ghi, và ngược lại. Đó là chủ ý — phụ đề
là tiện ích, bản ghi là dữ liệu.

LiveKit cấu hình qua `livekit_url` / `livekit_api_key` / `livekit_api_secret`. Để trống thì
app vẫn boot, chỉ endpoint cấp token báo lỗi rõ.

## 2. Phụ đề trực tiếp

Kênh chính là **WebSocket**; rớt kênh thì client tự rơi về **polling 1,5 giây**. Không treo
UI, chỉ đổi nhãn `TRỰC TIẾP` → `ĐANG NỐI LẠI`.

Một lượt nói = **một `utterance_id` = một hàng**. Bản `partial` và bản `final` cùng id, client
gộp đè chứ không thêm dòng mới.

⚠️ **Chỉ được MỘT streaming worker.** Decoder state nằm trong RAM tiến trình; hai worker cùng
đọc một consumer group sẽ chia audio của cùng một câu vào hai decoder — ra hai `utterance_id`,
transcript nhân đôi và lệch thứ tự. Đã đo được 3 worker cùng sống vì mỗi lần chạy lại `dev.sh`
lại bỏ sót worker cũ; `dev.sh` giờ có guard.

## 3. Ghi âm và transcript cuối

Segment `.webm` được ghi **xuống đĩa trước**, rồi mới đẩy R2, rồi mới enqueue job canonical.
Thứ tự đó quan trọng: enqueue trước khi ghi là job chạy vào lúc chưa có file.

`meeting_canonical_batch_service` dựng lại tiền tố WebM có thứ tự — một mảnh MediaRecorder
đứng riêng **không tự giải mã được**, nên phải ghép từ đầu.

⚠️ Job canonical mồ côi: nếu cuộc họp bị xoá khỏi DB hoặc thư mục ghi âm biến mất, job vẫn
nằm trong hàng đợi và ném `RuntimeError: no_segments` khi worker khởi động. Không mất dữ
liệu, nhưng log rất ồn. Xem [11](11-han-che-va-huong-mo-rong.md).

## 4. Bố cục giao diện

Cột phụ đề (`.zoom-transcript-aside`) **phải có `width` + `flex-shrink:0`**. `.zoom-body` là
flex row, `.zoom-video-area` có `flex:1` (basis 0%) nên nó nhường hết chỗ cho item nào có
basis theo nội dung. Cột không width thì transcript càng dài càng phình và bóp khung hình
người nói **về 0** — đã đo: 921px vs 0px.

Dự án **không cài Tailwind**. Class kiểu `w-80 flex-shrink-0` là rỗng nghĩa.

## 5. Thời gian

`meetings.created_at` / `started_at` lưu **UTC**. Mọi chỗ hiển thị hoặc điền vào văn bản phải
đổi qua `settings.display_timezone`. Xem [06](06-luu-tru-va-schema.md) §6.
