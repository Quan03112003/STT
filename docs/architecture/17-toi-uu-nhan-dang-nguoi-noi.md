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

## 6. Đổi model embedding — ĐÃ ĐO, KẾT LUẬN GIỮ NGUYÊN

Tên model hiện tại có đuôi `zh-cn` nên doc 13 §1c xếp nó là nguyên nhân ảnh hưởng độ
chính xác. **Đo thật thì ngược lại: nó là bản tốt nhất trong các ứng viên.**

Thử 3 bản VoxCeleb (Anh / đa ngôn ngữ), đều **nhỏ hơn** bản hiện tại. Không xét bản
tiếng Trung nào khác — dự án chỉ phục vụ họp tiếng Việt có chêm tiếng Anh.

| Model | Cỡ | Ngưỡng đúng cả hai chiều |
|---|---|---|
| **eres2net `zh-cn` (hiện tại)** | 37,8 MB | **0,78 và 0,84** ✅ |
| `campplus_sv_en_voxceleb` | 28,2 MB | không có |
| `wespeaker_CAM++_LM` | 27,9 MB | không có |
| `wespeaker_resnet34_LM` | 25,3 MB | không có |

Cả 3 bản VoxCeleb **dồn hội thoại 4 người xuống 1–2 speaker ở mọi ngưỡng**.

⚠️ **Bẫy phải nhớ**: `wespeaker_resnet34_LM` cho kết quả đúng ở **cả 6 mức** trên file 1
người — trông như model tốt nhất bảng. Thực ra nó gộp mọi thứ làm một, và chính nó dồn 4
người xuống 2. Nhìn một chiều là chọn đúng bản tệ nhất.

Bài học chung: **đuôi tên file không nói lên chất lượng**. `zh-cn` là tập huấn luyện, còn
đặc trưng giọng nói phần lớn độc lập ngôn ngữ.

---

## 7. Lỗi CHƯA sửa được: người phát biểu ngắn bị gán nhầm

Phát hiện khi dựng file kiểm thử chiều thứ ba — họp 4 người, trong đó **người D là người
thật nhưng chỉ nói 2 câu ngắn** ("Tôi nhất trí ạ", "Tôi xin ghi nhận").

Kết quả ở ngưỡng production 0,80: **3 speaker thay vì 4**. Nặng hơn bỏ sót — câu của D bị
**dán vào lượt của người A**:

```
40.9s  12.0s SPEAKER_00 | tội nhất trí ạ vậy chúng ta thống nhất phương án nâng cấp...
                          ^^^^^^^^^^^^^^ câu của D, bị gán cho A
```

Thư ký soạn biên bản sẽ ghi **sai người phát biểu**.

### Đã loại trừ được ba giả thuyết

| Giả thuyết | Cách kiểm chứng | Kết quả |
|---|---|---|
| Do ngưỡng gộp cụm | Quét 0,30 → 0,90 | **3 speaker ở MỌI mức** → không phải ngưỡng |
| Do `_prune_short` gộp người nói ít | Ép `num_speakers=4` (nhánh này dùng `_renumber`, bỏ qua `_prune_short`) | **Vẫn 3 speaker** → không phải `_prune_short` |
| Sherpa không tách được đoạn của D | Đọc `diarization` thô | **Có tách đúng vị trí**, chỉ gán nhầm nhãn |

### Nguyên nhân gốc

Diarization thô có đoạn riêng đúng chỗ D nói:

```
41.0 - 42.0  SPEAKER_00   <- "Tôi nhất trí ạ", dài 1,0s
72.8 - 73.7  SPEAKER_00   <- "Tôi xin ghi nhận", dài 0,9s
```

Đoạn dài **~1 giây**. Embedding tính trên đoạn quá ngắn thì nhiễu, không đủ đặc trưng
giọng, nên bị hút về cụm gần nhất thay vì thành cụm riêng.

Đây là **giới hạn của phương pháp**, không phải lỗi chọn tham số — nên không có tham số
nào sửa được. Hướng xử lý phải khác hẳn (gợi ý, chưa thử):

- Hạ `min_duration_on` để sherpa tính embedding trên cửa sổ nhỏ hơn — nhưng dễ làm hỏng
  các ca đang đúng, phải đo lại cả ba chiều
- Đối chiếu embedding đoạn ngắn với **toàn bộ** các cụm đã có bằng ngưỡng riêng, lỏng hơn
- Chấp nhận và **cảnh báo trên UI**: lượt dưới ~1,5s có độ tin cậy speaker thấp

### Đã thử hai hướng sửa — cả hai KHÔNG dùng được

#### Hướng 1: hạ `min_duration_on` — không có tác dụng

Đưa `min_on`/`min_off` ra thành tham số (đồng thời sửa một lỗi liên quan: bộ lọc
`>= 0.4` hard-code sau khi sherpa trả về, để cứng thì hạ `min_on` cũng vô nghĩa vì đoạn
ngắn bị cắt bỏ ngay sau đó). Quét 0,40 → 0,10 trên cả ba file:

| `min_on` | 1 người | 4 người đều | 4 người có D ngắn |
|---|---|---|---|
| 0,40 → 0,10 | 1 ✓ | 4 ✓ | **3 ✗ ở MỌI mức** |

Tham số **có** tác dụng — nâng lên 1,20 thì đoạn ngắn biến mất (4 → 1 → 0 đoạn < 1,5s).
Nhưng hạ xuống thì output **giống hệt**, vì sherpa vốn không tạo ra đoạn nào ngắn hơn
0,4s trên file này. Hạ ngưỡng lọc không tạo thêm dữ liệu.

Lý do sâu hơn: `min_on` điều khiển bước **cắt**, còn lỗi nằm ở bước **gán nhãn**. Đọc
diarization thô thấy rõ — sherpa cắt đúng hai đoạn của D, chỉ gán sai.

#### Hướng 2: gán lại đoạn ngắn bằng ngưỡng riêng — đúng nguyên nhân nhưng bất khả thi

Ý tưởng: đoạn dài dựng embedding đại diện mỗi cụm; với đoạn ngắn, tính lại khoảng cách
tới **tất cả** cụm thay vì nhận nhãn sherpa gán; xa mọi cụm thì tách thành cụm mới.

Đo khoảng cách thật (`probe_doan_ngan`) cho kết quả **rất sạch**:

| Đoạn ngắn | Khoảng cách tới cụm gần nhất |
|---|---|
| 13,2s (thuộc thật về A) | **0,354** |
| 63,0s (thuộc thật về C) | **0,318** |
| 41,0s (người D) | **0,624** |
| 72,8s (người D) | **0,630** |

Khoảng trống gấp đôi. Bước gán lại **hoạt động**: file D-ngắn ra đúng **4 speaker**, ổn
định ở mọi ngưỡng 0,50–0,62.

**Nhưng `_prune_short` phía sau xoá mất D** (nói tổng 1,8s, dưới `max(8s, 4%)`):

| File | Sau gán lại | Sau `_prune_short` |
|---|---|---|
| 1 người | 19 cụm | **1** ✓ |
| 4 người đều | 6 cụm | **4** ✓ |
| 4 người, D ngắn | **4** ✓ | **3** ✗ |

Thử hạ ngưỡng `_prune_short` để giữ D:

| `min_sec` / `min_ratio` | 1 người | 4 đều | 4 có D |
|---|---|---|---|
| 8,0 / 0,04 (hiện tại) | 1 ✓ | 4 ✓ | 3 ✗ |
| 2,0 / 0,01 | 2 ✗ | 4 ✓ | 3 ✗ |
| 1,5 / 0,005 | **5 ✗** | 4 ✓ | **4 ✓** |

Cứu được D thì file một người vọt lên 5 cụm. Không có mức nào đúng cả ba.

**Phương án cuối đã thử: miễn `_prune_short` cho cụm mới** (chúng đã có bằng chứng riêng
là người thật). Đo thì phương án này sụp đổ:

| File | Số cụm mới sinh ra | Khoảng cách của chúng |
|---|---|---|
| 1 người | **6** | 0,618 – 0,922 |
| 4 người đều | 1 | 0,670 |
| 4 người, D ngắn | 2 | 0,624 – 0,630 |

Khoảng cách của D (0,624–0,630) **nằm trọn trong** dải của file một người (0,618–0,922).
Cùng dải số, khác bản chất — **không có ngưỡng nào tách được** "người thật nói ngắn" khỏi
"đoạn nhiễu trong bài giảng một người".

Quét tiếp ngưỡng lên cao xác nhận, và theo chiều tệ hơn dự đoán:

| `nguong_khac_biet` | 1 người | 4 người đều | 4 người có D |
|---|---|---|---|
| 0,65 | 3 cụm thừa | 1 | **D mất** |
| 0,70 | 2 cụm thừa | 0 | **D mất** |
| 0,80 | 1 cụm thừa | 0 | **D mất** |

Nâng ngưỡng thì **mất D trước**, mà nhiễu ở file một người **vẫn còn**. Thứ tự ngược hẳn
với thứ cần: không có điểm tách nào theo bất kỳ chiều nào.

### Kết luận

Đây là **giới hạn thật của embedding trên đoạn ~1 giây**, không phải lỗi chọn tham số.
Một giây audio không mang đủ đặc trưng giọng để phân biệt tin cậy — cùng một khoảng cách
0,62 có thể là người mới thật, cũng có thể là chính người cũ đổi ngữ điệu.

Không sửa. Code `_tach_doan_ngan` + `probe_doan_ngan` giữ lại để **đo**, production KHÔNG
gọi — nếu sau này đổi model embedding hoặc có cách tăng độ tin cậy đoạn ngắn thì đo lại
bằng chính bộ này.

### Hướng còn lại (chưa thử)

**Cảnh báo trên UI** thay vì sửa: lượt dưới ~1,5s đánh dấu "độ tin cậy người nói thấp",
thư ký biết chỗ cần nghe lại. Không sửa được lỗi nhưng thành thật với giới hạn thật, và
rẻ hơn hẳn mọi hướng ở trên.

---

## 8. Việc còn lại

| Việc | Vì sao chưa làm |
|---|---|
| Người phát biểu ngắn bị gán nhầm (§7) | Đã tìm ra nguyên nhân gốc, cần hướng khác hẳn — không phải chỉnh tham số |
| Chỉ diarize vùng có tiếng nói (doc 13 bước 2) | Là tối ưu **tốc độ**; độ chính xác đang là ưu tiên |
| Đo trên file họp thật nhiều người | **Thiếu dữ liệu** — chưa có file nào biết chắc số người. File tổng hợp chỉ là thay thế tạm |

### Giới hạn của kết luận này

Ngưỡng 0,80 được chốt trên **một file thật 1 người** + **một file tổng hợp 4 người**. Giọng
TTS tách nhau dễ hơn giọng người thật trong phòng có tiếng vọng (xem
[doc 16](16-chan-doan-audio-hop-that.md): reverb 0,795 trên file họp thật). Nên coi 0,80 là
**cải thiện đã kiểm chứng so với 0,72**, chưa phải giá trị tối ưu cuối cùng. Có file họp
thật nhiều người thì phải đo lại.
