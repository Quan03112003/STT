# 13 — Nút cổ chai diarization & lộ trình tối ưu

> Cập nhật: **2026-08-17**. Tài liệu này chẩn đoán **nút cổ chai thật** của pipeline 5.1 và
> đề ra lộ trình sửa theo thứ tự ưu tiên. Nối tiếp [12 — Tiến độ dự án](12-tien-do-du-an.md) §8
> (dòng "Diarization là nút cổ chai — chưa tối ưu").
>
> Nguyên tắc ràng buộc: **không đổi sang model to hơn**. Mọi hướng dưới đây giữ nguyên
> PhoWhisper-medium + sherpa-onnx, chỉ sửa cách *gọi* chúng.

---

## 0. Kết luận ngắn

**PhoWhisper KHÔNG phải nút cổ chai.** Đo thật (tài liệu 12 §2-3):

| Bước | Tốc độ | Chạy ở đâu |
|---|---|---|
| STT PhoWhisper | **0,05× realtime** | GPU T4 (Modal) |
| Diarization sherpa-onnx | **0,69× realtime** | CPU (cùng container Modal) |

Hai bước chạy **song song** (`ThreadPoolExecutor`, `modal_app.py:_pipeline`), nên:

```
wall_time ≈ max(diarize, stt) = diarize
```

File 1 giờ → chờ ~41 phút, trong đó STT xong ở phút thứ 3 rồi **ngồi không 38 phút**.
Tối ưu STT thêm nữa = 0 giá trị. Toàn bộ đòn bẩy nằm ở diarization.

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
| Đổi PhoWhisper-medium sang bản lớn hơn | STT đã nhanh 14× so với nút cổ chai; làm nặng thêm mà không giải quyết vấn đề |
| Tối ưu thêm phần STT | Chạy song song, `wall = max(...)` — STT đã xong sớm và ngồi chờ |
| Bỏ diarization cho nhanh | Mất tính năng tách người nói — vốn là giá trị cốt lõi của biên bản họp |
| Chỉnh `diarization_num_threads` trong `src/config.py` khi đang chạy `stt_backend=modal` | Nhánh Modal hard-code riêng, không đọc setting này (§1a) |
