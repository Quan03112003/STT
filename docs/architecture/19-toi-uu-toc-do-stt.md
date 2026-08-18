# 19 — Tối ưu tốc độ xử lý audio (STT + pipeline)

> **KẾT LUẬN LỚN NHẤT (đọc trước): nút cổ chai KHÔNG nằm ở GPU mà ở `db.commit()`.**
> Job thật file 28 phút: **17 phút 36 → 6 phút 59** chỉ nhờ giãn commit tiến độ
> (§8). Mọi tối ưu GPU trong §1–§7 cộng lại chưa tới 200 giây; riêng §8 được 637s.
>
> Bối cảnh: doc 13 §0 xác định STT là nút cổ chai *trong phần Modal*. Đúng, nhưng
> phần Modal chỉ chiếm 1/3 thời gian người dùng thật sự phải chờ — điều không ai
> nhìn tới cho đến khi đo cả job (§8.1).
>
> Tài liệu này ghi lại mọi hướng đã ĐO THẬT, gồm cả những hướng bị bác bỏ, để không
> ai thử lại.

## 0. Nguyên tắc đo — đọc trước khi tin bất kỳ con số nào

**Mọi so sánh phải đi qua đường production.** Bài học đắt nhất của đợt này: một
probe rút gọn (bỏ hậu xử lý, bỏ recovery pass, ép `language="vi"`) cho WER
**27,35%** trong khi production trên đúng file đó là **6,58%** — sai gấp 4 lần, và
quan trọng hơn, nó **đảo ngược thứ tự xếp hạng** giữa các cấu hình.

Ba bước bắt buộc, thiếu bước nào là số vô nghĩa:

1. Chạy `clean_transcript_text()` trước khi tính WER (ground truth viết số dạng
   chữ số; transcript thô sai toàn bộ số → WER phồng)
2. Dùng đúng hotwords production tự dò (`_detect_audio_hotwords`)
3. Giữ **recovery pass** — nó chạy lại đoạn khả nghi với `beam_size=max(beam, 8)`,
   và chính nó làm đảo kết luận về beam (xem §2)

**Biên dao động ~8%** giữa các lần chạy cùng cấu hình (T4 dùng chung). Chỉ tin
chênh lệch LỚN HƠN ngưỡng đó. Xem doc 13 §0.

Baseline sạch qua `transcribe_file_modal`, 9 file có ground truth:

```
WER gộp = 7,00%   |  WER trung bình theo file = 7,35%
tổng GPU = 256,9s trên 1709s audio = 0,1503x realtime
```

## 1. compute_type: giữ `int8_float16` — KHÔNG đổi sang float16

Giả thuyết ban đầu (của tôi): T4 có Tensor Core FP16 mạnh, còn int8 phải
quantize/dequantize mỗi lớp → `float16` chắc nhanh hơn. **Sai.**

| cấu hình (test8) | thời gian STT | WER |
|---|---|---|
| `int8_float16` (gốc) | **37,3s** | **13,01%** |
| `float16` | 35,6s | 15,91% |

Chênh 1,7s nằm trong nhiễu, mà WER lại tệ hơn. **Bác bỏ.**

## 2. beam_size: giữ 5 — giảm xuống 2 KHÔNG đáng

Đây là hướng duy nhất thực sự nhanh hơn, nên đã đo **qua đường production đầy đủ**
trên cả 9 file:

| | beam=5 | beam=2 |
|---|---|---|
| **WER gộp** | **7,00%** | 7,73% (+0,73đ, tệ hơn 10,4%) |
| WER trung bình | 7,35% | 8,04% |
| Tổng GPU | 256,9s | 218,3s (−15%) |

Theo từng file, beam=2 tệ hơn ở **6/9**, bằng ở 2, tốt hơn ở 1:

| file | beam5 | beam2 |
|---|---|---|
| test3 | 7,49% | 9,67% (+2,18) |
| test8 | 6,58% | 8,07% (+1,49) |
| test10 | 7,72% | 8,91% (+1,19) |
| test6 | 7,56% | 8,54% (+0,98) |

**Đổi 10% chất lượng lấy 15% tốc độ — không đáng**, nhất là khi dự án đang tập
trung giảm lỗi nhận dạng (doc 18).

> **CẢNH BÁO cho người đo sau**: probe rút gọn báo beam=2 **tốt hơn** ở test8
> (11,05% vs 13,01%). Production cho **ngược lại** (8,07% vs 6,58%). Nguyên nhân:
> recovery pass chạy lại với `beam_size=max(beam, 8)` — ở beam=5 recovery đã mạnh
> sẵn. Bỏ recovery khi đo → xếp hạng sai.

## 3. speech_pad_ms: giữ 500 — giảm xuống 200 không giúp

Ý tưởng: đệm 0,5s mỗi đầu mỗi cửa sổ VAD là audio thừa phải decode.

| test8 | thời gian | WER |
|---|---|---|
| pad=500 (gốc) | **37,3s** | **13,01%** |
| pad=200 | 36,5s | 13,95% |

Không nhanh hơn, WER tệ hơn. **Bác bỏ.** (Hợp lý: `speech_pad_ms` đã được chọn ở
doc 14 để giữ phụ âm đầu/cuối bị nuốt quanh chỗ ngắt.)

## 4. BatchedInferencePipeline — hiệu quả nhất trong nhóm GPU, nhưng ĐANG TẮT

`faster_whisper.BatchedInferencePipeline` (có sẵn từ 1.2.1, dự án CHƯA dùng) gom
nhiều cửa sổ VAD decode **cùng lúc** trên GPU thay vì lần lượt.

### 4.1 File 28 phút thật (`.tmp/hop_28p.mp3`)

| cấu hình | thời gian STT | realtime | so với gốc |
|---|---|---|---|
| tuần tự (gốc) | 130,4s | 0,0767x | — |
| batched b=8 | 88,3s | 0,0520x | **1,48×** |
| batched b=16 | 81,9s | 0,0482x | **1,59×** |
| batched b=24 | 81,2s | 0,0478x | 1,61× (bão hoà) |

b=16 là điểm hợp lý — b=24 gần như không thêm gì.

### 4.2 WER trên bộ benchmark có ground truth

| | tuần tự | batched b=16 |
|---|---|---|
| **WER gộp** | 11,99% | **12,38%** (+0,39đ) |
| Tổng STT | 191,5s | **114,3s** |
| realtime | 0,1120x | **0,0669x** |

Chênh WER **+0,39 điểm** — nhỏ hơn nhiều so với biến động giữa các file
(5,87%–25,94%), và **thắng/thua đan xen**: batched tệ hơn ở 5 file nhưng tốt hơn
rõ ở test10 (25,94% → 13,07%) và test6 (13,17% → 10,24%).

> Lưu ý: bảng này chạy qua probe (không có recovery pass) nên WER tuyệt đối cao
> hơn baseline 7,00%. Dùng để **so tương đối** giữa hai cột, không phải WER thật.

### 4.3 TRẠNG THÁI: đang TẮT trong production

`STT_BATCH_SIZE = 0` (mặc định). Bật bằng env `P034_STT_BATCH=16` lúc deploy —
biến được bơm xuống container qua `image.env()`.

> **Bẫy đã mắc**: `os.environ` đọc ở module top-level chạy cả ở máy deploy LẪN trong
> container Modal. Container không có biến đó, nên đặt env lúc deploy KHÔNG tự
> truyền sang — phải có `image.env({...})`. Trước khi sửa, công tắc này im lặng
> không hoạt động dù deploy có đặt biến.

Còn phải làm trước khi bật:

- [ ] **Làm rõ lỗi `speaker=0`** ở §7.3 — nghiêm trọng nhất, mất hẳn nhãn người nói
- [ ] Xác nhận qua **đường production đầy đủ** (có recovery pass) — vì đây chính là
      chỗ đã làm đảo kết luận về beam ở §2
- [ ] `condition_on_previous_text` không áp dụng ở chế độ batched — kiểm tra ảnh
      hưởng tới văn phong/ngữ cảnh dài
- [ ] Kiểm tra `word_timestamps` còn khớp để ghép với diarization

## 5. Tổng kết nhóm tham số decode

> Bảng này chỉ so các hướng **trong phần Modal**. Xem §9 để có bức tranh đầy đủ
> — phần Modal chỉ chiếm ~1/3 thời gian người dùng thật sự chờ (§8.1).

| Hướng | Tốc độ | WER | Kết luận |
|---|---|---|---|
| `float16` thay `int8_float16` | không nhanh hơn | tệ hơn | ✗ bác bỏ |
| `speech_pad_ms` 500→200 | không nhanh hơn | tệ hơn | ✗ bác bỏ |
| `beam_size` 5→3 | nhanh hơn | tệ hơn | ✗ bác bỏ |
| `beam_size` 5→2 | +15% | tệ hơn 10% | ✗ bác bỏ |
| **BatchedInferencePipeline b=16** | **+74%** | **+0,41đ** | ✓ **đáng làm** |
| Đổi GPU T4 → L4 | +25% (đắt hơn 8%) | +1,00đ | ✗ bác bỏ (§6.3) |
| L4 + batched | +166% | +0,74đ | ✗ bác bỏ (trả gấp đôi WER) |

Cấu hình decode hiện tại (`int8_float16`, beam=5, pad=500) đã ở điểm cân bằng tốt
— không còn dư địa ở tham số. Dư địa thật nằm ở **cách gọi**: batching (§4) và
tách tiến trình (§7). Phần cứng (§6) thì KHÔNG — L4 nhanh hơn nhưng WER tệ hơn.

Không đáng thử: `distil-whisper` (không có bản tiếng Việt), chia file chạy song
song nhiều container (phá `condition_on_previous_text` ở ranh giới, phức tạp hoá
việc ghép timestamp với diarization, chi phí nhân lên).

## 6. Đổi GPU T4 → L4 — nhanh hơn và rẻ hơn, NHƯNG WER tệ hơn → BÁC BỎ

Giá: T4 $0,000164/s, L4 $0,000222/s (**1,35×**). Nên L4 chỉ đáng đổi nếu nhanh hơn
**hơn 1,35×** — dưới ngưỡng đó là trả thêm tiền để nhanh hơn chút ít.

Cách đo: đặt env `P034_GPU=L4` khi deploy → app tách riêng `p034-stt-gpu-l4`,
KHÔNG đè lên app production `p034-stt-gpu` (T4). Không đặt env thì mọi thứ y như cũ.

### 6.1 File 28 phút thật — 4 tổ hợp

| cấu hình | STT | realtime | nhanh hơn | chi phí | so giá |
|---|---|---|---|---|---|
| T4 tuần tự (hiện tại) | 128,8s | 0,0757x | — | $0,0211 | — |
| T4 batched b=16 | 81,4s | 0,0479x | 1,58× | $0,0133 | 0,63× |
| L4 tuần tự | 93,1s | 0,0548x | 1,38× | $0,0207 | 0,98× |
| **L4 batched b=16** | **53,8s** | **0,0316x** | **2,39×** | **$0,0119** | **0,56×** |

**L4 tuần tự nhanh hơn đúng 1,38×** — chỉ nhỉnh hơn ngưỡng hoà vốn 1,35×, tức đổi
GPU KHÔNG kèm batching gần như không được gì (giá 0,98×).

Giá trị thật nằm ở **kết hợp cả hai**: L4 + batched **nhanh hơn 2,39× và rẻ hơn
44%**. Hai hướng cộng dồn được vì chúng độc lập (một là phần cứng, một là cách gọi).

### 6.2 CẢNH BÁO: transcript khác nhau đáng kể giữa các tổ hợp

So với T4 tuần tự (làm mốc), sau `clean_transcript_text`:

| | số từ | khác mốc |
|---|---|---|
| T4 tuần tự | 6470 | — |
| T4 b=16 | 6656 | 22,75% |
| L4 tuần tự | 6560 | **16,99%** |
| L4 b=16 | 6622 | 22,77% |

**L4 tuần tự khác T4 tuần tự 16,99% dù cùng model, cùng tham số, chỉ khác phần
cứng.** Con số này KHÔNG nói ai đúng — chỉ nói chúng khác nhau. Nguyên nhân có thể
là khác kernel/thứ tự cộng dồn số thực giữa hai kiến trúc GPU.

Vì vậy **không được chốt L4 dựa trên tốc độ và giá.** Phải đo WER trên bộ benchmark
có ground truth trước.

### 6.3 WER 4 tổ hợp — L4 LÀM TỆ CHẤT LƯỢNG, KHÔNG NÊN ĐỔI

Đo trên 9 file có ground truth. Đây là phép đo quyết định — tốc độ và giá ở §6.1
KHÔNG đủ để chốt.

| | WER gộp | STT | realtime | chi phí |
|---|---|---|---|---|
| **T4 tuần tự** (hiện tại) | **11,86%** | 190,0s | 0,1112x | $0,0312 |
| T4 batched b=16 | 12,27% (+0,41đ) | 109,0s | 0,0638x | $0,0179 |
| L4 tuần tự | **12,86% (+1,00đ)** | 152,3s | 0,0891x | $0,0338 |
| L4 batched b=16 | 12,60% (+0,74đ) | 71,3s | 0,0417x | $0,0158 |

Theo từng file, chỗ L4 thua rõ nhất:

| file | T4 tuần tự | L4 tuần tự |
|---|---|---|
| test10 | 25,94% | **29,31%** (+3,37) |
| test3 | 8,58% | **12,81%** (+4,23) |
| test4 | 10,34% | **12,03%** (+1,69) |
| test1 | 5,87% | **9,01%** (+3,14) |

**Kết luận: KHÔNG đổi sang L4.** Chênh +1,00đ WER trên cùng model, cùng tham số,
chỉ khác phần cứng — khớp với chênh lệch transcript 16,99% ở §6.2, và giờ đã biết
bên nào đúng: **T4**.

Nguyên nhân nhiều khả năng là khác kernel/thứ tự cộng dồn số thực giữa hai kiến
trúc GPU, làm lệch kết quả `int8_float16`.

### 6.4 So sánh hai đòn bẩy theo giá phải trả bằng chất lượng

| | WER trả thêm | được gì |
|---|---|---|
| **batched trên T4** | +0,41đ | nhanh 1,74×, rẻ 43% |
| L4 (tuần tự) | +1,00đ | nhanh 1,25×, ĐẮT hơn 8% |
| L4 + batched | +0,74đ | nhanh 2,66×, rẻ 49% |

**Batched là đòn bẩy đáng làm nhất**: rẻ nhất về chất lượng (+0,41đ) mà vẫn được
phần lớn tốc độ. L4 trả gấp đôi chất lượng để mua thêm tốc độ — không đáng khi dự
án đang tập trung giảm lỗi nhận dạng (doc 18).

> Lưu ý: các bảng §6.3–6.4 chạy qua probe (không có recovery pass) nên WER tuyệt
> đối cao hơn baseline production 7,00%. Dùng để **so tương đối giữa các cột**.

### 6.5 Việc còn phải làm

- [ ] Xác nhận batched qua **đường production đầy đủ** (có recovery pass) — bắt
      buộc, xem cảnh báo §2
- [ ] Kiểm tra `word_timestamps` batched còn khớp để ghép với diarization
- [x] ~~Đo WER 4 tổ hợp~~ → xong, L4 bị loại

## 7. Tách tiến trình: STT và diarization sang 2 container — CHỈ ĐƯỢC 18s

Cơ sở ban đầu: doc 13 §5b đo được STT chạy **0,18 %/giây** khi song song
diarization nhưng **0,27 %/giây** khi chạy một mình — nhanh hơn 1,5× chỉ nhờ hết
tranh GIL. sherpa-onnx giữ GIL trong lúc tính, faster-whisper cần GIL để decode.

**Điểm quan trọng: diarization KHÔNG dùng GPU.** sherpa-onnx chạy ONNX Runtime với
`num_threads=16`, không khai báo provider CUDA nào. Nên container thứ hai để
**CPU-only**, không phải GPU thứ hai — cùng lợi ích tách GIL, không trả tiền GPU
cho việc chạy hoàn toàn trên CPU. (Class `DiarizeCPU` trong `modal_app.py`.)

### 7.1 Kết quả đo trên file 28 phút thật

| | wall | nhanh hơn | chi phí | speaker |
|---|---|---|---|---|
| A. gộp, tuần tự (mốc) | 434,8s | — | $0,0713 | 2 |
| B. gộp, batched b=16 | 268,6s | 1,62× | $0,0440 | **0 ⚠️** |
| C. tách 2 container | 250,6s | 1,74× | $0,0859 (**1,20×**) | 2 |

**Giá của GIL (B → C) chỉ 18,0 giây** — nằm trong biên nhiễu ~8%.

### 7.2 Vì sao ít vậy: nút cổ chai đã dịch chỗ

Ở kiến trúc C, số đo tách bạch cho thấy:

```
STT xong ở giây 208 (146,1s)
diarization xong ở giây 251 (213,7s)   <- bên chậm hơn
```

Giải phóng STT khỏi GIL không giúp gì, vì giờ **phải chờ diarization**. Đây là lần
đảo nút cổ chai thứ ba trong dự án: diarization (doc 13 cũ) → STT (doc 13 mới) →
diarization (ở kiến trúc tách) → và cuối cùng là **database** (§8).

**Kết luận: KHÔNG đáng làm.** Được 18s nhưng đắt hơn 1,2× vì trả tiền hai container
song song. Ước tính "~8%" ở doc 13 §5d hoá ra đúng.

### 7.3 CẢNH BÁO: batched cho speaker=0

Dòng B cho **speaker=0** trong khi A và C đều cho 2 người. Chưa rõ nguyên nhân —
nghi do `condition_on_previous_text` bị bỏ ở chế độ batched, hoặc `word_timestamps`
lệch khiến bước ghép nhãn người nói không khớp.

**Vì vậy batched đang TẮT trong production** (`STT_BATCH_SIZE=0`). Phải làm rõ lỗi
này trước khi bật — xem §4.3.

## 8. `db.commit()` — NÚT CỔ CHAI THẬT, lớn hơn mọi thứ khác cộng lại

### 8.1 Phát hiện: 2/3 thời gian chờ nằm NGOÀI Modal

Chỉ lộ ra khi đo **cả job RQ** thay vì chỉ đo phần Modal. Job thật, file 28,3 phút:

```
STT xong | audio 1699,9s · stt 366,9s (Modal) · diarize 210,8s (Modal) · tổng 367,1s
Successfully completed ... job in 0:17:36
```

| | |
|---|---|
| Modal xử lý thật | 367,1s (6,1 phút) |
| Toàn bộ job | 1056s (17,6 phút) |
| **Nằm ngoài Modal** | **689s (11,5 phút) = 65%** |

Suốt cả buổi tối ưu §1–§7, tôi chỉ nhìn vào phần 6,1 phút và bỏ qua phần 11,5 phút
lớn gấp đôi.

### 8.2 Nguyên nhân

`audio_pipeline_service._chay_stt` gọi `db.commit()` **mỗi lần** Modal yield tiến độ:

| | |
|---|---|
| Độ trễ 1 commit lên Neon (đo thật) | **936 ms** |
| Modal yield tiến độ | mỗi **0,4 giây** |
| File 28 phút → số lần yield | **918 lần** |
| **Thời gian chờ DB** | **859s = 14,3 phút** |

Chờ database (14,3 phút) **lâu hơn gấp đôi** chính công việc STT (6,1 phút).

Tệ hơn: commit (0,936s) **chậm hơn cả chu kỳ yield** (0,4s), nên callback tự nó
chặn vòng lặp đọc kết quả từ Modal. File càng dài càng nhiều yield → càng dồn ứ.
Đây chính là hiện tượng "STT càng ngày càng lâu" mà người dùng báo.

### 8.3 Cách sửa

Chỉ ghi DB khi tiến độ **thật sự đổi**, và giãn tối thiểu `GIAN_CACH_TIEN_DO_S = 2.0`.
Áp cho cả hai nhánh (Modal và chạy máy local).

```python
GIAN_CACH_TIEN_DO_S = 2.0
moc_ghi = {"t": 0.0, "stt": -1, "diarize": -1}

def ghi_tien_do_modal(pt):
    stt, diar = pt.get("stt", 0), pt.get("diarize", 0)
    xong = stt >= 100 and diar >= 100
    if stt == moc_ghi["stt"] and diar == moc_ghi["diarize"]:
        return                      # giá trị không đổi -> khỏi ghi
    gio = time.monotonic()
    if not xong and gio - moc_ghi["t"] < GIAN_CACH_TIEN_DO_S:
        return                      # chưa tới hạn -> khỏi ghi
    job.progress_stt, job.progress_diarize = stt, diar
    moc_ghi.update(t=gio, stt=stt, diarize=diar)
    db.commit()
```

Mốc 100% luôn được ghi ngay (`xong` bỏ qua kiểm tra giãn cách), nên thanh tiến độ
không bao giờ kẹt ở 99%.

**Vì sao chọn 2,0s**: quét thử cho thấy 1,3s và 1,5s cho kết quả *hệt nhau* (169
commit) — vì tiến độ chỉ đổi khi phần trăm nhảy số, không phải mỗi lần yield. 2,0s
còn 143 commit mà thanh vẫn nhích mỗi ~2,6s. Không hạ dưới ~1,2s: commit mất 0,936s
nên dưới ngưỡng đó là gần như commit liên tục trở lại.

### 8.4 Kết quả đo trên job THẬT — 17:36 → 7:34

Cùng file (`61c85a52`, 1699,9s), cùng máy, cùng Modal.

| | Trước | Postgres giãn 2s | **Redis** |
|---|---|---|---|
| Modal — tổng | 367,1s | 324,5s | 355,6s* |
| **Ngoài Modal** | **689s** | 95,5s | **~99s** |
| **TỔNG JOB** | **1056s (17:36)** | 420s (6:59) | **454s (7:34)** |

*Lần Redis chạy container **lạnh** (`lạnh=True`, probe 38,1s) nên Modal chậm hơn ~30s
— không liên quan tới thay đổi DB. Với container ấm, tổng xuống khoảng 6:30.

Chi phí ghi tiến độ, cùng chuỗi tiến độ thật:

| Cách | Số lần ghi | Tổng chờ | Thanh nhích mỗi |
|---|---|---|---|
| Postgres, không giãn | 918 | **859s** | 0,4s |
| Postgres, giãn 2s | 143 | 134s | 2,6s |
| **Redis, không giãn** | 188 | **0,096s** | 1,7s |
| Redis, giãn 2s | 130 | 0,066s | 2,5s |

**Redis nhanh hơn Postgres 1383 lần** (0,42ms vs 958ms) vì nó nằm trong RAM ngay trên
máy chạy worker, còn Neon là Postgres ở xa — mỗi commit đi qua mạng, chờ ghi đĩa và
xác nhận.

Với Redis thì **giãn cách vô nghĩa**: tiết kiệm thêm 0,03s mà thanh tiến độ giật hơn.
Nên production ghi **mọi lần**. `GIAN_CACH_TIEN_DO_S` chỉ còn tác dụng ở nhánh dự
phòng khi Redis chết và phải quay về Postgres.

Đánh đổi: Redis không bền vững, mất khi restart. Chấp nhận được vì tiến độ chỉ có ý
nghĩa lúc job đang chạy; mốc 100% vẫn ghi vào Postgres để sống cùng job.

### 8.5 Tác dụng phụ: kết nối Postgres chết trong lúc chờ Modal

Chuyển tiến độ sang Redis khiến kết nối DB **không hoạt động gì suốt 6–8 phút** chờ
Modal. Trước đây commit mỗi 0,4s vô tình làm keep-alive. Hậu quả:

```
psycopg2.OperationalError: SSL connection has been closed unexpectedly
```

Nổ đúng ở commit đầu tiên sau khi Modal xong — **vứt bỏ toàn bộ 7 phút xử lý đã hoàn tất**.

Hai cách sai đã thử và hoàn nguyên:

1. **Thả kết nối tay** (`db.close()` trước khi chờ, nạp lại sau): làm mọi object ORM
   detached → `DetachedInstanceError` ở các hàm gọi phía trên. Vá được hai chỗ nhưng
   phải vá liên tiếp — dấu hiệu sai hướng.
2. **Đoán ngưỡng an toàn**: thử "kết nối nhàn rỗi 400 giây" thấy vẫn sống nên kết luận
   không cần sửa. Sai — job thật đứt ở **453 giây**. Thử THIẾU ngưỡng, và lần sau nữa
   lại đứt ở **391 giây**. Ngưỡng KHÔNG cố định, đừng đoán.

**Cách đúng — `commit_hoi_phuc()`**: cứ commit; gặp `OperationalError` thì `rollback()`
(trả kết nối hỏng về pool), nạp lại job, đặt lại giá trị, commit tiếp. Không phụ thuộc
ngưỡng nào.

Xác nhận trên job thật:

```
20:03:52 WARNING Kết nối DB đứt trong lúc chờ — mở lại và commit lần nữa
20:03:55 INFO    STT xong | stt 355,5s · diarize 207,6s · 50 lượt nói
```

Hồi phục **3,4 giây**, không mất dữ liệu, job `status=done` với đủ 50 segment / 2 người nói.

`pool_pre_ping` không cứu được vì nó chỉ kiểm tra lúc LẤY kết nối khỏi pool, không
kiểm tra kết nối mà session đang giữ sẵn.

### 8.6 Bước tải R2 — đo lần đầu

Trước đây hoàn toàn không có log. Ba lần đo cùng file 19,7 MB:

| lần | thời gian | tốc độ |
|---|---|---|
| 1 | 21,7s | 0,91 MB/s |
| 2 | 24,2s | 0,82 MB/s |
| 3 | 36,4s | 0,54 MB/s |

Dao động lớn (mạng không ổn định) nhưng vẫn nhỏ so với ~6 phút của Modal — **chưa đáng
tối ưu**. Tôi từng phỏng đoán bước này tốn ~2 phút dựa trên khoảng cách giữa hai lần
kiểm tra thủ công; con số đó **sai**, và đó là lý do phải thêm log thay vì suy đoán.

### 8.7 Bài học

**Đo cả đường người dùng đi, không chỉ đoạn mình đang tối ưu.** Doc 13 kết luận "STT là
nút cổ chai" — đúng *trong phạm vi Modal*, nhưng phạm vi đó chỉ là 35% thời gian chờ
thật. Câu hỏi "sao STT càng ngày càng lâu" mới dẫn đúng hướng, vì nó mô tả một triệu
chứng (tệ dần theo độ dài file) mà giả thuyết GPU không giải thích được.

**Cẩn thận với I/O trong callback tiến độ.** Một `db.commit()` trông vô hại, nhưng nhân
với tần suất gọi và độ trễ mạng thì vượt cả công việc chính.

**Gỡ một thứ đi có thể mất luôn tác dụng phụ mà nó đang gánh.** Commit tiến độ vừa là
gánh nặng vừa là keep-alive. Bỏ gánh nặng thì mất keep-alive.

**Đừng đoán ngưỡng — hãy xử lý lỗi.** Phép thử 400s cho kết luận sai vì thực tế cần
453s, rồi lần sau lại là 391s. Bắt lỗi và hồi phục đúng trong mọi trường hợp.

## 9. Curator ĐÃ sửa transcript nhưng kết quả bị vứt

Phát hiện khi kiểm tra `text_cleaned` sau một job thành công: **cả 50/50 đoạn đều trống**,
trong khi log cho thấy Curator có chạy và lớp chống bịa còn bắt được lỗi:

```
WARNING | src.agents.nodes.curator | Curator bịa từ ở S8: ['chi'] -> hoàn nguyên cụm đó
```

**Nguyên nhân**: `curate_segments()` sửa `tr.segments` TẠI CHỖ. Bản sạch sống trong RAM,
được Analyst dùng để sinh tóm tắt, rồi bị vứt khi job kết thúc — `_ghi_ket_qua()` chỉ ghi
summary/facts/citations, không ghi `text_cleaned`.

Hệ quả: người dùng đọc transcript **thô** trên UI dù đã trả tiền LLM cho việc làm sạch.

**Cách sửa**: thêm `_ghi_text_cleaned()` gọi ngay sau `run_meeting_pipeline`, ghi vào
`transcript_segments.text_cleaned` (giữ nguyên `text_raw` để đối chiếu). API đã sẵn ưu
tiên `text_cleaned or text_raw` nên UI tự hiển thị bản sạch, không phải sửa frontend.

Xác nhận trên job thật — `Ghi text_cleaned | 50/50 đoạn được Curator sửa`:

| Thô | Sạch |
|---|---|
| "điểm kết luận **học** phải để giải quyết" | "Điểm kết luận **họp** phải để giải quyết" |
| "Bởi vì **học** ấy... bao gồm **nó nó** chia sẻ" | "Bởi vì **họp** ấy... bao gồm, **nó** chia sẻ" |
| "ba nhân tố thứ nhất là công việc nhân tố thứ hai" | "ba nhân tố**:** thứ nhất là công việc**,** nhân tố thứ hai" |
| "đó là gì ạ điểm kết luận" | "đó là gì **ạ?** Điểm kết luận" |

Sửa được cả bốn loại: `học`→`họp`, dấu câu, viết hoa, lặp từ — không tốn thêm tiền LLM
vì Curator vốn đã chạy.

## 10. Tổng kết cuối — xếp theo lợi ích THẬT

| Hướng | Tiết kiệm | Trạng thái |
|---|---|---|
| **§8 Tiến độ sang Redis** | **~602s** | ✅ đã áp dụng, đo trên job thật |
| §4 Batched b=16 | ~166s | ⚠️ TẮT — nghi lỗi speaker=0 (§7.3) |
| §7 Tách tiến trình | 18s | ❌ không đáng, đắt hơn 1,2× |
| §6 Đổi L4 | — | ❌ WER +1,00đ |
| §1–§3 Tham số decode | — | ❌ đều tệ hơn |
| §9 Lưu `text_cleaned` | (không đổi tốc độ) | ✅ sửa lỗi mất dữ liệu |

Việc ghi tiến độ đáng giá gấp **3,6 lần** mọi tối ưu GPU cộng lại — và không đánh đổi
chất lượng gì.

Kết quả cuối trên file 28,3 phút, từ lúc bấm nút đến khi có bản tóm tắt:

| Giai đoạn | Thời gian |
|---|---|
| STT + diarization | 7:34 |
| Tóm tắt (4 agent LLM) | 2:13 |
| **Tổng** | **9:47** |

Trước đây riêng STT đã mất 17:36.

### Việc còn lại

- [ ] Làm rõ lỗi `speaker=0` của batched (§7.3) — nếu sửa được, thêm ~166s
- [ ] Bước tóm tắt 2:13 là LLM qua OpenRouter, tính tiền theo token. Cắt xuống sẽ đánh
      đổi chất lượng — không nên tối ưu bằng mẹo kỹ thuật.
