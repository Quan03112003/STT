# 17 — Tối ưu nhận dạng người nói (diarization): ngưỡng gộp cụm

> Cập nhật: **2026-08-17**. Nối tiếp [13 — Nút cổ chai diarization](13-toi-uu-diarization-bottleneck.md).
> Tài liệu 13 lo **tốc độ** (đã xong: 0,69× → 0,126×). Tài liệu này lo **độ chính xác** —
> phần còn thiếu, và là thứ người dùng thật sự nhìn thấy trên biên bản.

---

## 0. Kết luận ngắn

`cluster_threshold` **0,72 → 0,80**.

Ngưỡng cũ **tách một người thành hai** — dựng ra một người phát biểu không tồn tại trên
biên bản họp. Đây là lỗi độ chính xác, không phải lỗi tốc độ, nên tài liệu 13 không phát
hiện được.

Đo thật qua đường production (`diarize_and_transcribe_modal`), không phải bench shim.

---

## 1. Phát hiện vấn đề

Chạy `data/IOT-NQU.mp3` (14,6 phút) ở cấu hình cũ:

| Chỉ số | Giá trị |
|---|---|
| Số speaker | 2 |
| Phân bố thời lượng | 94% / 6% |
| diarize_s | 113s (0,13× realtime) |

Phân bố 94/6 **thoạt nhìn** giống lỗi gộp nhầm (nhiều người bị dồn làm một). Đọc nội dung
transcript thì ngược hẳn:

- File là **bài giảng IoT của một người** — "cái này mình nói ở trong hệ thống", "bài thứ
  tư khá nặng", "chúng ta đến với bài đầu tiên".
- 10 lượt gán cho `SPEAKER_01` — "xong cái mô tả chung rồi chúng ta đến với bài đầu tiên"
  — **vẫn là chính giảng viên đó**.

→ Lỗi thật là **tách thừa**, ngược với chẩn đoán ban đầu. Bài học: chỉ nhìn con số thống
kê thì suy ra sai chiều; phải đọc nội dung mới biết.

---

## 2. Vì sao phải đo HAI chiều

Ngưỡng gộp cụm có hai kiểu hỏng đối nghịch:

| Ngưỡng | Kiểu hỏng | Hậu quả trên biên bản |
|---|---|---|
| Quá **thấp** | tách 1 người thành nhiều | dựng ra người phát biểu không có thật |
| Quá **cao** | dồn nhiều người thành 1 | mất hẳn việc ai nói câu nào |

Nếu chỉ đo trên file bài giảng (1 người), **ngưỡng càng cao càng "đẹp"** — sẽ chọn 0,90
hoặc hơn, và gộp nhầm mọi cuộc họp thật. Bắt buộc phải có file nhiều người để thấy cái giá.

**Vấn đề**: dự án không có file họp thật nào biết chắc số người. Bộ `data/testaudio` đều
là bài đọc TTS một giọng.

**Cách xử lý**: sinh file hội thoại 4 người bằng `edge-tts` (`.tmp/tao_file_nhieu_nguoi.py`)
— 2 giọng vi-VN gốc + 2 biến thể đổi tốc độ/cao độ, kịch bản họp 10 lượt xen kẽ, đáp án
biết trước. Đây là **dữ liệu tổng hợp, không thay được file họp thật**, nhưng đủ để phát
hiện ngưỡng dồn hai giọng rõ ràng khác nhau làm một.

---

## 3. Số đo

Quét 0,60 → 0,90 trên cả hai file:

| Ngưỡng | Bài giảng 1 người | Hội thoại 4 người |
|---|---|---|
| 0,60 | **3** ✗ tách thừa | 4 ✓ |
| 0,66 | **2** ✗ tách thừa | 4 ✓ |
| **0,72** ← cũ | **2** ✗ tách thừa | 4 ✓ |
| **0,78** | 1 ✓ | 4 ✓ |
| **0,80** ← chọn | **1 ✓** | **4 ✓** |
| **0,84** | 1 ✓ | 4 ✓ |
| 0,90 | 1 ✓ | **3** ✗ gộp nhầm |

Khoảng đúng cả hai chiều: **0,78–0,84**. Chọn **0,80** vì cách đều hai biên hỏng — 0,72
tách thừa và 0,90 gộp nhầm.

**Tốc độ không đổi**: diarize_s dao động 94–113s ở mọi mức, không theo xu hướng. Ngưỡng
chỉ ảnh hưởng bước gộp cụm sau khi đã tính xong embedding.

---

## 4. Bẫy đã gặp khi áp dụng

### 4a. Sửa `config.py` thôi thì KHÔNG có tác dụng

`stt_modal.py:217` **luôn truyền** `settings.diarization_cluster_threshold` xuống Modal, nên
default trong `modal_app.py` không bao giờ được dùng ở đường production.

Và `settings` lại bị **`.env` ghi đè** — `.env` có `DIARIZATION_CLUSTER_THRESHOLD=0.72`.
Phải sửa đủ **bốn** chỗ: `modal_app.py`, `config.py`, `.env`, `.env.example`.

Cùng họ với bẫy đã ghi ở tài liệu 13 §4 (chỉnh setting nhánh local khi đang chạy Modal).

### 4b. Container cũ phục vụ code cũ

`modal deploy` thành công không có nghĩa container đang chạy đã đổi — `scaledown_window=300`
giữ container cũ sống. Phải `modal container stop -y <id>` sau khi deploy.

---

## 5. Xác minh cuối (đường production)

Gọi `diarize_and_transcribe_modal()` — đúng hàm production dùng, không phải bench shim:

```
nguong tu settings: 0.8
bai giang 1 nguoi: 1 speaker (dung=1) [OK]  diarize=120.9s
hoi thoai 4 nguoi: 4 speaker (dung=4) [OK]  diarize=10.1s
```

Test khoá lại trong `tests/test_services/test_diarization_threshold.py` — ngưỡng phải nằm
trong 0,78–0,84, lần sau muốn đổi thì phải đo lại rồi mới sửa mốc.

184/184 test pass.

---

## 6. Việc còn lại (chưa làm)

| Việc | Vì sao chưa làm |
|---|---|
| Đổi model embedding `zh-cn` sang bản đa ngôn ngữ | Đã dò được 4 ứng viên **nhỏ hơn** bản hiện tại (37,8 MB): `campplus_sv_zh_en` 27,0 MB · `wespeaker_resnet34_LM` 25,3 MB · `campplus_sv_en_voxceleb` 28,2 MB · `wespeaker_CAM++_LM` 27,9 MB. Cần thêm tham số `emb_model` vào Modal class mới so được — chưa làm |
| Chỉ diarize vùng có tiếng nói (doc 13 bước 2) | Là tối ưu **tốc độ**; sau khi sửa ngưỡng thì độ chính xác mới là ưu tiên |
| Đo trên file họp thật nhiều người | **Thiếu dữ liệu** — chưa có file nào biết chắc số người. File tổng hợp chỉ là thay thế tạm |

### Giới hạn của kết luận này

Ngưỡng 0,80 được chốt trên **một file thật 1 người** + **một file tổng hợp 4 người**. Giọng
TTS tách nhau dễ hơn giọng người thật trong phòng có tiếng vọng (xem
[doc 16](16-chan-doan-audio-hop-that.md): reverb 0,795 trên file họp thật). Nên coi 0,80 là
**cải thiện đã kiểm chứng so với 0,72**, chưa phải giá trị tối ưu cuối cùng. Có file họp
thật nhiều người thì phải đo lại.
