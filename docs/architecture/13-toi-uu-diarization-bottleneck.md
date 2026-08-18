# 13 — Nút cổ chai diarization & lộ trình tối ưu

> ⚠️ **KẾT LUẬN CỦA TÀI LIỆU NÀY ĐÃ LỖI THỜI HAI LẦN (cập nhật 2026-08-18).**
>
> 1. Sau khi §2 Bước 1 được áp dụng, diarization nhanh lên ~5,5 lần và nút cổ chai
>    đổi sang **STT**. Đọc §0 mới bên dưới.
> 2. Nhưng cả §0 đó cũng chỉ đúng **trong phạm vi Modal**. Đo cả job RQ cho thấy
>    phần Modal chỉ chiếm ~35% thời gian người dùng thật sự chờ — 65% còn lại là
>    **`db.commit()` trong callback tiến độ**. Sửa chỗ đó đưa job 28 phút từ
>    **17:36 xuống 6:59**, nhiều hơn mọi tối ưu GPU cộng lại.
>    → Xem [19 — Tối ưu tốc độ xử lý audio](19-toi-uu-toc-do-stt.md) §8.
>
> Bài học: tài liệu này đo đúng nhưng **đo sai phạm vi**. Trước khi tối ưu tiếp, hãy
> đo toàn bộ đường người dùng đi, không chỉ đoạn đang quan tâm.
>
> Cập nhật gốc: 2026-08-17. Nối tiếp [12 — Tiến độ dự án](12-tien-do-du-an.md) §8.
>
> Nguyên tắc ràng buộc: **không đổi sang model to hơn**. Mọi hướng dưới đây giữ nguyên
> PhoWhisper-medium + sherpa-onnx, chỉ sửa cách *gọi* chúng.

---

## 0. Kết luận ngắn — BẢN CẬP NHẬT 2026-08-18

**Nút cổ chai giờ là STT, không phải diarization.** Đo thật trên file họp 28,3 phút và
file 14,6 phút, qua đúng đường production (`diarize_and_transcribe_modal`):

| Bước | Trước khi sửa CPU | Sau khi sửa CPU | Chạy ở đâu |
|---|---|---|---|
| Diarization sherpa-onnx | 0,69× realtime | **~0,10× realtime** | CPU (cùng container) |
| STT PhoWhisper | 0,05× realtime¹ | **~0,21× realtime** | GPU T4 |

¹ Con số 0,05× cũ đo STT chạy **một mình**. Trong pipeline thật, STT chạy song song với
diarization và bị GIL cản — xem §5.

Hai bước vẫn chạy song song, nên `wall ≈ max(diarize, stt)`. Nhưng vế lớn hơn **đã đổi**:
giờ là STT. Diarization xong trước rồi ngồi chờ STT, chứ không phải ngược lại.

**Thời gian thật người dùng phải chờ** — đo qua đường production, hai file:

| File | STT | Diarization | Wall | STT chậm hơn |
|---|---|---|---|---|
| IOT-NQU 14,6 phút | 233,0s (0,265×) | 121,7s (0,138×) | **233,2s** | 1,9 lần |
| Họp 28,3 phút | 434,5s (0,256×) | 274,3s (0,161×) | **434,8s** | 1,6 lần |

⚠️ **Dao động giữa các lần chạy ~8%**: cùng file 28 phút, cùng cấu hình, hai lần đo ra
402,6s và 434,8s. GPU T4 dùng chung nên mọi con số dưới đây là **một lần đo cụ thể**,
không phải hằng số. Dải thực tế cho file 28 phút: **6,7 – 7,2 phút**.

Mọi kết luận trong tài liệu này chỉ dựa vào chênh lệch **lớn hơn ngưỡng dao động đó**.

Chi tiết và bằng chứng GIL: §5d.

**Hệ quả cho lộ trình**: §2 Bước 2 (chỉ diarize vùng có tiếng nói) và Bước 4 (chia file
song song) **không còn giá trị** — chúng tối ưu vế đã không còn là nút cổ chai. Muốn giảm
wall-time nữa thì phải nhìn vào STT.

---

## 1. Ba nguyên nhân gốc (đọc code, không phải suy đoán)

### 1a. Container Modal không được cấp CPU — nhưng code xin 4 luồng

`modal_app.py:572`:

```python
@app.cls(gpu=GPU, image=image, scaledown_window=300, timeout=7200)
#         ^^^^^^^ có GPU, KHÔNG có cpu=
```

Modal cấp mặc định **~0,125 core** (bảo đảm) khi không khai báo `cpu=`. Trong khi đó
`modal_app.py:594,598` lại xin:

```python
segmentation=...(num_threads=4),
embedding=...(num_threads=4),
```

→ 4 luồng ONNX giành nhau ~1 core, cộng thêm chi phí context-switch. **Đây là nguyên
nhân nghiêm trọng nhất, và cũng là thứ sửa rẻ nhất** (1 dòng).

Lưu ý phân biệt: `src/config.py:diarization_num_threads=8` chỉ áp dụng cho **nhánh local**
(`diarization.py`). Nhánh Modal hard-code `4` riêng, không đọc setting này —
khi `stt_backend=modal` thì chỉnh setting local **không có tác dụng gì**.

### 1b. Diarize chạy trên cả khoảng lặng

`modal_app.py:1042,1049`:

```python
diar_audio = prepare_audio_for_diarization(audio)   # giữ nguyên độ dài
raw = engine.process(diar_audio, callback=_cb)      # xử lý TOÀN BỘ file
```

Họp thật thường **30-50% thời lượng là im lặng / tiếng gõ bàn / nhiễu nền**. Sherpa vẫn
chạy segmentation + embedding trên toàn bộ phần đó.

**Điểm quan trọng**: hàm `_speech_windows(audio)` **đã có sẵn** trong chính file này
(`modal_app.py:318`, đang dùng cho `_detect_language_regions`) — dựa trên Silero VAD của
faster-whisper. Diarization chưa hề dùng tới. Đây là hạ tầng có sẵn, không phải viết mới.

### 1c. Model embedding là bản train cho tiếng Trung

`modal_app.py:79`:

```python
EMB_MODEL = ".../3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
#                                              ^^^^^ zh-cn
```

Ảnh hưởng **độ chính xác** tách người nói tiếng Việt (không phải tốc độ). Sherpa-onnx có
các bản `eres2net` đa ngôn ngữ / `wespeaker` cùng cỡ file — đổi model **không làm nặng hơn**.

---

## 2. Lộ trình sửa (theo thứ tự: rẻ → đắt)

### Bước 1 — Cấp CPU đúng cho container Modal ✅ ĐÃ LÀM & ĐÃ ĐO (2026-08-17)

> **Đã áp dụng vào `modal_app.py`**: thêm `cpu=8.0` vào `@app.cls` (dòng 572) và nâng
> `num_threads` 4 → 8 (dòng 594, 598). 16/16 test `test_modal_audio_preprocess.py` vẫn pass.
>
> **Kết quả đo thật trên T4** (test8, 310s audio):
>
> | Cấu hình | diarize | ×realtime |
> |---|---|---|
> | Trước (không có `cpu=`) | — | **0,69×** |
> | 4 threads (có `cpu=8.0`) | 53,0s | 0,171× |
> | **8 threads (đã chọn)** | **39,1s** | **0,126×** |
> | 16 threads | 72,1s | 0,232× |
>
> Quét thêm 4 file (962s audio): 6 threads = 0,139× · **8 = 0,130×** · 10 = 0,123×.
> Chọn 8 vì khớp số core được cấp và gần như tối ưu.
>
> **→ Diarization nhanh hơn ~5,5 lần** (0,69× → 0,126×). Vì đây là nút cổ chai, wall-time cả
> pipeline giảm tương ứng: file 1 giờ từ ~41 phút xuống **~8 phút**.
>
> **Chất lượng KHÔNG đổi**: cùng file cho ra **cùng số segment** (3) ở cả 4 và 8 threads —
> `num_threads` chỉ ảnh hưởng tốc độ tính, không ảnh hưởng thuật toán. Transcript gán speaker
> không bị lệch.
>
> **Phát hiện ngoài dự đoán**: 16 threads (**0,232×**) **chậm hơn cả 4 threads** (0,171×).
> Vượt quá số core được cấp thì tranh chấp luồng ăn hết lợi ích — đúng hiện tượng production
> đang gặp trước khi sửa (xin 4 luồng trên ~0,125 core).
>
> Cần chạy `modal deploy modal_app.py` để thay đổi có hiệu lực.

### (Nội dung đề xuất ban đầu — giữ lại để đối chiếu)

```python
@app.cls(gpu=GPU, cpu=8.0, image=image, scaledown_window=300, timeout=7200)
```

- Chi phí Modal: CPU rẻ hơn GPU rất nhiều; T4 vẫn là phần đắt nhất và **thời gian thuê
  GPU giảm đi** vì cả job kết thúc sớm hơn → **có thể còn rẻ hơn tổng thể**.
- Đồng thời nâng `num_threads` 4 → 8 cho khớp số core (`modal_app.py:594,598`).
- Không đụng model, không đụng logic.

**Kỳ vọng**: đây là hướng có tỉ lệ *lợi ích / công sức* cao nhất. Cần **đo lại** trước khi
tin con số — xem §3.

### Bước 2 — Chỉ diarize trên vùng có tiếng nói

Dùng `_speech_windows()` sẵn có để cắt audio thành các vùng speech, chạy `engine.process()`
trên phần ghép lại, rồi **ánh xạ mốc thời gian ngược về trục gốc**.

⚠️ **Điểm chết người phải cẩn thận**: `_assign_words_to_turns` (bản local) và `_assign_turns`
(bản Modal) ghép speaker vào chữ **theo mốc thời gian tuyệt đối**. Nếu cắt audio mà không
ánh xạ ngược chính xác, speaker sẽ gán lệch toàn bộ transcript. Phải có test đối chứng
trước/sau trên cùng một file thật.

**Kỳ vọng**: tiết kiệm tỉ lệ thuận với tỉ lệ im lặng của file.

### Bước 3 — Đổi model embedding sang bản hợp tiếng Việt

Chọn bản cùng cỡ (~vài chục MB) trong kho sherpa-onnx, ưu tiên đa ngôn ngữ thay vì `zh-cn`.
Mục tiêu là **độ chính xác**, không phải tốc độ. Cần đánh giá bằng tai trên file thật có
nhiều người nói trước khi chốt.

### Bước 4 (chỉ khi 1-3 chưa đủ) — Chia file & diarize song song

Chia theo khối lớn (10-15 phút) rồi diarize song song. **Chi phí ẩn**: speaker ở khối A và
khối B là hai hệ nhãn khác nhau → phải khâu lại bằng so khớp embedding giữa các khối.
Phức tạp hơn hẳn 3 bước trên. Chỉ làm nếu đo thấy vẫn chưa đạt.

---

## 3. Bắt buộc: đo trước — đo sau

Mọi con số "kỳ vọng" ở trên **chưa được kiểm chứng trên hạ tầng thật**. Dự án này có
truyền thống đo thật (tài liệu 12 ghi rõ "đã đo thật, không phải ước lượng") — giữ đúng
tinh thần đó:

1. Chọn **1 file họp thật** làm chuẩn (nên có nhiều người nói + có khoảng lặng).
2. Ghi lại `diarize_s`, `stt_s`, `wall_s` — `DiarizeSTTResult` **đã có sẵn** 3 trường này.
3. Sau mỗi bước, chạy lại đúng file đó, so 3 con số.
4. Với bước 2 và 3, kiểm tra thêm **độ chính xác** (speaker có bị gán lệch không), không
   chỉ nhìn tốc độ.

---

## 4. Việc KHÔNG nên làm

| Ý tưởng | Vì sao không |
|---|---|
| Đổi PhoWhisper-medium sang bản lớn hơn | Làm nặng thêm và **chậm thêm** — STT nay là nút cổ chai (§0) |
| ~~Tối ưu thêm phần STT~~ | ⚠️ **ĐÃ ĐẢO NGƯỢC**: dòng này viết khi diarization còn là nút cổ chai. Nay STT mới là bên chậm hơn — tối ưu STT là hướng ĐÚNG |
| Bỏ diarization cho nhanh | Mất tính năng tách người nói — vốn là giá trị cốt lõi của biên bản họp |
| Chỉnh `diarization_num_threads` trong `src/config.py` khi đang chạy `stt_backend=modal` | Nhánh Modal hard-code riêng, không đọc setting này (§1a) |
| Giảm `num_threads` để "nhường CPU cho STT" | Đo thật: giảm luồng làm **chậm cả hai** (§5) |

---

## 5. Vì sao nút cổ chai đổi — đo thật 2026-08-18

### 5a. Bước 1 hiệu quả hơn dự kiến, và còn nới được nữa

Bảng đo trong §2 Bước 1 chọn `num_threads=8` — nhưng phép đo đó chạy diarization **một
mình**, rồi áp kết quả vào pipeline nơi nó chạy **song song với STT**. Đo lại đúng bối
cảnh (file 14,6 phút, trong pipeline thật):

| Luồng | stt_s | diarize_s | wall_s |
|---|---|---|---|
| 2 | 303,4 | 213,5 | 303,4 |
| 4 | 221,2 | 130,8 | 221,3 |
| **8** ← mức cũ | 204,4 | 114,2 | 204,5 |
| 12 | 194,0 | 104,6 | 194,2 |
| **16** ← chọn | **187,5** | **98,7** | **187,8** |

Nâng thêm `cpu` 8.0 → 16.0: wall **181,2s**. Mức 24 luồng không giúp thêm (183,1s).

**Ngược hẳn với ghi chú cũ** ("vượt quá số core thì tranh chấp làm chậm hơn"): càng nhiều
luồng thì **cả hai** càng nhanh. Diễn giải: diarization xong sớm thì thôi giữ GIL, STT
được chạy tự do phần còn lại — luồng ít khiến diarization kéo dài và cản STT lâu hơn.

Tổng cộng so mốc gốc (`cpu=8`, 8 luồng): **204,5s → 181,2s**, nhanh hơn ~11%.

### 5b. STT bị GIL cản — chưa xử lý được

| | Thời gian |
|---|---|
| STT chạy **một mình** (`transcribe_stream`) | **112,7s** |
| STT trong pipeline (song song diarization) | **187,5s** |

Chênh **~75 giây**. Song song vẫn hơn tuần tự (181,2s vs ~212s) nên giữ kiến trúc, nhưng
hiệu suất song song còn thấp — lý tưởng phải bằng `max(113, 91) = 113s`.

Phần chênh do GIL của Python: sherpa-onnx giữ GIL khi tính, faster-whisper cần GIL để
giải mã. Hướng khả dĩ là tách diarization sang **tiến trình riêng** thay vì luồng — thay
đổi kiến trúc, chưa làm.

### 5d. Đo trên file họp thật 28,3 phút — bằng chứng GIL rõ nhất

Theo dõi mốc tiến độ theo thời gian trong **một lần chạy duy nhất**
(`.tmp/do_sau_diarize.py`), tách thành hai pha:

```
wall_s  = 402,6s   (≈ 6 phút 43 giây cho file 28,3 phút → 0,24× realtime)
stt_s   = 402,2s
diar_s  = 238,9s

diarization xong ở giây 299 — lúc đó STT mới 54%
  pha 1 (cả hai chạy) : 299s
  pha 2 (chỉ còn STT) : 168s   ← 36% tổng thời gian chờ
```

**Tốc độ STT trong hai pha:**

| Pha | Tốc độ | |
|---|---|---|
| Pha 1 — song song diarization | **0,18 %/giây** | |
| Pha 2 — chạy một mình | **0,27 %/giây** | **nhanh hơn 1,5 lần** |

Đây là bằng chứng trực tiếp nhất: cùng một lần chạy, cùng file, cùng container — chỉ khác
ở chỗ diarization đã xong hay chưa. STT nhanh hơn 50% khi được chạy tự do.

**Hệ quả thực tế cho người dùng**: sau khi thanh "tách người nói" đã đầy 100%, vẫn phải
chờ thêm **~2 phút 48** nữa cho một file 28 phút.

**Ước tính nếu tách được diarization sang tiến trình riêng** (bỏ tranh chấp GIL): STT chạy
ở tốc độ pha 2 suốt cả file → `100 / 0,27 ≈ 370s`, và diarization chạy song song thật sự
→ wall ≈ **370s** thay vì 402,6s.

Tiết kiệm ~8% — **đúng bằng biên dao động giữa các lần chạy** (§0). Nghĩa là lợi ích của
việc đổi kiến trúc nằm trong nhiễu đo, không đáng làm. Nút cổ chai thật vẫn là bản thân
tốc độ STT, không phải tranh chấp GIL.

### 5c. Bốn giả thuyết đã bị đo bác bỏ

Ghi lại để không thử lại:

| Giả thuyết | Thực tế đo được |
|---|---|
| Bước dò ngôn ngữ tốn ~7 phút | **14,7 giây** cho file 14,6 phút |
| Recovery pass làm chậm | Chỉ 1 khoảng, giới hạn cứng 60s |
| `beam_size` là đòn bẩy | 5→1 chỉ giảm 16%, không đáng đổi độ chính xác |
| Hai luồng tranh chấp CPU | Giảm luồng làm **chậm hơn** cả hai (§5a) |
