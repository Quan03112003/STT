# 14 — Tăng độ chính xác PhoWhisper (giữ nguyên model medium)

> Cập nhật: **2026-08-17**. Mục tiêu: **tăng chất lượng transcript tiếng Việt**, KHÔNG tăng
> kích thước model. Song song với [13 — Nút cổ chai diarization](13-toi-uu-diarization-bottleneck.md)
> (tài liệu đó lo *tốc độ*; tài liệu này lo *độ chính xác*).
>
> Ràng buộc đã chốt: **giữ `diepho/PhoWhisper-medium-ct2`**, chỉ sửa tham số và cách gọi.

---

## 0. Tiền đề quan trọng: STT đang có sẵn "ngân sách thời gian"

Từ tài liệu 13: STT chạy **0,05× realtime** trên GPU T4, diarization chạy **0,69×**. Hai bước
chạy song song nên `wall ≈ max(diarize, stt) = diarize`.

→ **STT xong sớm rồi ngồi không chờ diarization.** Mọi thay đổi làm STT *chậm hơn* nhưng
*chính xác hơn* gần như **miễn phí về wall-time**, miễn là STT vẫn kết thúc trước diarization.

Đây là lý do nền tảng cho toàn bộ lộ trình dưới đây. Nói cách khác: hiện đang **trả giá bằng
độ chính xác để mua tốc độ mà không hề cần đến**.

---

## 1. Bước 1 — Bỏ lượng tử hoá int8 ❌ ĐÃ ĐO: KHÔNG đáng làm

> **Cập nhật 2026-08-17 — giả thuyết ban đầu SAI, giữ nguyên `int8_float16`.**
>
> Đo thật trên 9 file (~6.800 từ), cùng hotwords/hậu xử lý:
>
> | Cấu hình | WER | vs hiện tại | ×realtime |
> |---|---|---|---|
> | **`int8_float16`, beam 5 (hiện tại)** | **7,88%** | — | **0,135×** |
> | `float16`, beam 5 | 7,82% | −0,06đ | 0,143× |
> | `float16`, beam 8 | 8,08% | +0,20đ | 0,162× |
> | `int8_float16`, beam 8 | 8,25% | +0,38đ | 0,161× |
>
> **fp16 không cải thiện thật.** Chênh 0,06 điểm là **nhiễu**: xét từng file, fp16 tốt hơn 4
> file, tệ hơn 4 file, hoà 1 — tổng chỉ lệch 4 lỗi trên 546 (0,7%). Lượng tử hoá int8 của
> CTranslate2 gần như không mất mát trên model này, đổi lại **nhanh hơn 6%**.
>
> **Kết luận: giữ `int8_float16`.** Lập luận "int8 đánh đổi độ chính xác lấy tốc độ" bên dưới
> đúng về lý thuyết nhưng **không đúng với thực tế model này** — giữ lại phần văn bản gốc chỉ
> để ghi nhận lý do đã từng nghi ngờ.

### (Lập luận ban đầu — đã bị số đo bác bỏ)

`modal_app.py:581,584`:

```python
self.model_vi = WhisperModel(VI_MODEL, device="cuda", compute_type="int8_float16")
self.model_en = WhisperModel(EN_MODEL, device="cuda", compute_type="int8_float16")
```

`int8_float16` = lượng tử hoá trọng số xuống 8-bit. Đây là đánh đổi **kinh điển: nhanh hơn,
nhẹ VRAM hơn, nhưng kém chính xác hơn** so với FP16.

**Đề xuất**: đổi sang `compute_type="float16"`.

- T4 hỗ trợ FP16 native (tensor core) → vẫn rất nhanh.
- PhoWhisper-medium ở FP16 chiếm ~1,5GB VRAM; T4 có 16GB → thừa sức, kể cả nạp cả 2 model
  (vi + en) cùng lúc như hiện tại.
- **Không đổi model, không tăng size trên đĩa** — chỉ là nạp đúng độ chính xác vốn có.

Đây là thay đổi 1 dòng, rủi ro thấp nhất, lợi ích rõ nhất.

> Lưu ý: `_tai_whisper()` (`modal_app.py:93-94`) dùng `int8` là để **tải model về image lúc
> build** trên CPU — dòng đó không quyết định chất lượng lúc chạy, không cần đụng.

---

## 2. Bước 2 — Nâng `beam_size` ❌ ĐÃ ĐO: PHẢN TÁC DỤNG, giữ beam 5

> **Cập nhật 2026-08-17 — giả thuyết ban đầu SAI ngược.** Beam 8 làm WER **tệ đi**:
> `int8` beam 8 = 8,25% (+0,38đ), `fp16` beam 8 = 8,08% (+0,20đ), so với beam 5 = 7,88%.
> Đồng thời chậm hơn 19%. **Mất cả hai đầu.**
>
> Sai ở đâu: lập luận bên dưới suy từ `RECOVERY_BEAM_SIZE = 8` rằng "tác giả đã biết beam rộng
> tốt hơn". Nhưng recovery pass chỉ chạy trên **các đoạn khó đã bị loại**, nơi beam rộng giúp
> tìm lại phương án khả dĩ. Áp beam rộng cho **toàn bộ file** lại cho decoder nhiều cơ hội đi
> chệch ở những đoạn vốn đã đúng. Beam lớn ≠ luôn tốt hơn.
>
> **Kết luận: giữ `whisper_beam_size = 5`.**

### (Lập luận ban đầu — đã bị số đo bác bỏ)

`src/config.py:60`: `whisper_beam_size: int = Field(default=5, ge=1, le=10)`

Beam search rộng hơn = xét nhiều giả thuyết giải mã hơn = ít chọn nhầm từ hơn. Đổi lại là
chậm hơn — nhưng theo §0, ta **có sẵn ngân sách**.

**Đề xuất**: nâng `5 → 8`.

Bằng chứng nội tại ủng hộ hướng này: chính code đã đặt `RECOVERY_BEAM_SIZE = 8`
(`modal_app.py:68`) và dùng `max(beam_size, RECOVERY_BEAM_SIZE)` cho pass phục hồi
(`modal_app.py:933`) — tức tác giả **đã biết beam rộng cho kết quả tốt hơn ở đoạn khó**.
Bước này chỉ là áp dụng cùng nguyên tắc cho pass chính.

⚠️ Trần hiện tại là `le=10`. Nếu muốn thử >10 phải nới validator.

---

## 2b. ĐÃ LÀM: chuẩn hoá hậu xử lý — WER 7,88% → 7,00% (2026-08-17)

> Ba bước chuẩn hoá đã áp vào `src/services/transcript_postprocess.py`, đo trên 9 file
> `data/testaudio`. **150/150 test pass.**
>
> | Bước | Giảm WER | Cơ chế |
> |---|---|---|
> | Rút gọn tên thành phố | **−0,53đ** | `Thành phố Hồ Chí Minh` → `TP.HCM` |
> | Ghép viết tắt đọc-chữ | −0,28đ | `ép đi ai` → `FDI`, `xi i âu` → `CEO` |
> | Chuẩn hoá dấu thanh | −0,07đ | `hoá` → `hóa` (quy ước cũ → mới) |
> | **Tổng** | **−0,88đ** | **546 → 485 lỗi (ít hơn 11%)** |
>
> ### Vì sao rút gọn tên thành phố là ĐÚNG, không phải "tối ưu cho bộ test"
>
> Transcript ở dự án này **phục vụ thư ký soạn biên bản**, nên ground truth chính là văn
> phong đích chứ không phải một cách viết tuỳ ý. Biên bản thật viết `TP.HCM`, PhoWhisper
> đọc ra `thành phố hồ chí minh` — chênh nhau là lỗi thật với người dùng cuối.
> `docs/PHOWHISPER_MEETING_DATASETS.md` §2.1 cũng đã chủ trương sinh sẵn biến thể
> `TPHCM`/`TP. Hồ Chí Minh`, nên bước này nằm đúng định hướng có sẵn.
>
> Quy tắc **sinh tự động từ alias trong lexicon** (7 thành phố trực thuộc trung ương),
> không hard-code từng địa danh — thêm tỉnh/thành mới vào lexicon là tự có hiệu lực.
>
> ### Cạm bẫy đã tránh khi chuẩn hoá dấu thanh
>
> `hoàn`, `hoạt`, `toàn`, `đoạn`, `khoảng` là **chính tả duy nhất đúng**, không phải biến
> thể quy ước. Quy tắc chỉ đổi khi âm tiết kết thúc ngay đó, có phụ âm cuối (n/m/c/p/t/g/h)
> thì giữ nguyên. Áp bừa toàn bộ `oà→òa` sẽ **làm hỏng** transcript.
>
> Cũng lưu ý: `hoá` và `hóa` **đều là NFC hợp lệ** — đây là hai quy ước đặt dấu thanh tiếng
> Việt, `unicodedata.normalize()` KHÔNG chữa được, phải ánh xạ bằng bảng.

---

## 2c. ĐÃ ĐO: nâng trần hotwords ❌ không đáng làm

> | Cấu hình (MAX_HOTWORDS/PHRASES/ENGLISH) | Hotwords TB | WER |
> |---|---|---|
> | Hiện tại (6/2/2) | 1,6 | 8,25% |
> | Rộng (12/6/4) | 1,8 | 8,18% |
> | Rất rộng (20/10/6) | 1,8 | 8,18% |
>
> Nâng trần gần như không sinh thêm hotword (1,6 → 1,8), WER chỉ nhích 0,07đ. **Không áp dụng.**
>
> Quan trọng: nâng riêng `MAX_HOTWORDS` **không có tác dụng gì** — trần thật nằm ở
> `MAX_CONTEXT_PHRASES=2` và `MAX_ENGLISH_CONTEXT_TERMS=2`. Nhưng nút thắt sâu hơn là
> `AUTO_CONTEXT_SECONDS=30`: probe chỉ nghe 30 giây đầu nên không thấy đủ thực thể để chọn.
> Muốn hotwords mạnh hơn thì phải sửa chỗ đó, không phải nới trần.

---

## 3. Bước 3 — Mở rộng hotwords / lexicon họp (bối cảnh; xem 2c cho số đo)

> **Cập nhật 2026-08-17 sau khi đo thật**: bước này ban đầu bị xếp thứ 3, nhưng số đo cho thấy
> nó có đòn bẩy **lớn hơn hẳn** `compute_type` và `beam_size`. Bỏ hotwords làm WER tổng vọt từ
> 7,75% lên **18,8%**; riêng file nhiều tên riêng (test10) từ 8,1% lên **35,8%**. Nên coi đây là
> ưu tiên hàng đầu cùng với §1.

Đã có hạ tầng sẵn, chỉ là chưa khai thác hết:

- `src/services/meeting_lexicon.py` — từ điển thuật ngữ họp tiếng Việt
- `hotwords` được truyền xuyên suốt tới `model.transcribe(hotwords=...)` (`modal_app.py:891`)
- `MEETING_INITIAL_PROMPT` (`modal_app.py:48`) — mồi ngữ cảnh cho decoder

Đây là cách **rẻ nhất để sửa lỗi tên riêng** — thứ Whisper hay sai nhất và cũng là thứ LLM
hậu xử lý khó đoán ngược nhất (LLM không biết công ty bạn tên gì).

**Đề xuất**: thu thập từ transcript thật những từ bị sai lặp lại (tên người, tên dự án, viết
tắt nội bộ, tên khách hàng) → bổ sung vào lexicon. Đây là việc **tích luỹ dần theo dữ liệu
thật**, không phải sửa một lần.

---

## 4. Bước 4 — Rà lại tiền xử lý audio (cẩn trọng)

`prepare_audio_for_stt()` (`modal_app.py:227`) có khử nhiễu **có điều kiện**:

```python
if noise_floor_db > NOISE_FLOOR_THRESHOLD_DB or has_music:
    pcm = _bandpass_speech(pcm)          # lọc băng 80-7600 Hz
    pcm = nr.reduce_noise(...)           # prop_decrease 0.55-0.65
```

Khử nhiễu là **con dao hai lưỡi**: sạch nhiễu nhưng cũng bào mòn phụ âm — đặc biệt hại với
tiếng Việt (thanh điệu + phụ âm cuối nhẹ như *-c, -t, -ch, -nh* rất dễ mất).

**Đề xuất**: KHÔNG sửa mù. Lấy 1 file nhiễu thật, chạy 3 biến thể (giữ nguyên / giảm
`prop_decrease` / tắt hẳn khử nhiễu) rồi **so bằng tai** trên đúng những chỗ hay sai.
Ngưỡng `NOISE_FLOOR_THRESHOLD_DB = -38.0` cũng nên soi lại xem có đang kích hoạt khử nhiễu
với file vốn đã sạch không.

---

## 4b. ĐÃ ĐO: so bản CT2 khác (2026-08-17) — kết luận GIỮ NGUYÊN model hiện tại

Đã benchmark thật trên Modal T4, 9 file tiếng Việt của `data/testaudio` (~6.800 từ tham chiếu),
cùng hotwords, cùng pipeline, cùng hậu xử lý:

| Model | Weighted WER | Thắng |
|---|---|---|
| **`diepho/PhoWhisper-medium-ct2`** (đang dùng) | **7,88%** | **7/9 file** |
| `mad1999/pho-whisper-medium-ct2` | 9,28% | 2/9 file |

→ **Không đổi model.** Bản đang dùng tốt hơn rõ rệt (1,4 điểm phần trăm, tức kém hơn ~18%
tương đối nếu đổi). Nghi ngờ ở §5 ("bản convert cá nhân 70 lượt tải") **đã được giải toả bằng
số đo**, không cần thay.

Kiểm chứng độ tin cậy của phép đo: cột `diepho` trùng khít baseline production
(`weighted_wer = 0.077502`) trên 7/9 file, lệch ≤0,001 ở 2 file còn lại (do bench không chạy
recovery pass). Nghĩa là bench tái hiện đúng pipeline thật.

Script: `.tmp/modal_bench_app.py` (app Modal riêng `p034-stt-bench`, KHÔNG đụng production) +
`.tmp/run_modal_bench.py`. Kết quả: `.tmp/modal-model-benchmark.json`.

### Ba cái bẫy đã vấp khi đo (ghi lại để khỏi mất công lần sau)

Bỏ bất kỳ bước nào dưới đây, WER bị thổi lên **hơn 2 lần** — dễ kết luận nhầm là "model kém":

| Thiếu bước | WER đo được | Thực tế |
|---|---|---|
| Thiếu `prepare_audio_for_stt()` | 21,3% (test4) | 7,6% |
| Thiếu hotwords động | 18,8% (tổng) | 7,75% |
| Thiếu `clean_transcript_text()` | 17,5% (tổng) | 7,88% |

- **`prepare_audio_for_stt()`** — chuẩn hoá âm lượng + khử nhiễu có điều kiện.
- **Hotwords động** — baseline probe context sinh hotwords riêng mỗi file
  (`_detect_audio_hotwords` trong `stt_modal.py`). File nhiều tên riêng chịu ảnh hưởng nặng
  nhất: test10 từ 8,1% vọt lên 35,8% khi thiếu.
- **`clean_transcript_text()`** (`stt_modal.py:46`) — đổi số đọc thành chữ số
  ("hai nghìn không trăm hai mươi sáu" → "2026") và viết hoa tên riêng. Thiếu nó thì lệch
  **cách viết** chứ model nghe vẫn đúng, nhưng WER vẫn bị phạt.

**Bài học**: mọi phép đo WER phải đi qua **đúng toàn bộ đường của production**. Đo tắt là đo sai.

### Ghi chú vận hành Modal (mất khá nhiều thời gian mới phát hiện)

- `modal deploy` có thể báo **"no changes detected"** và **im lặng không deploy** nếu image hash
  không đổi — sửa file app mà chỉ mount `modal_app.py` thì Modal không thấy thay đổi. Cách chữa:
  mount chính file app vào image.
- **Container cũ vẫn phục vụ code cũ** sau khi deploy (do `scaledown_window`), khiến deploy mới
  trông như không có tác dụng. Phải `modal container stop -y <id>` thủ công.
- Console Windows (cp1252) làm crash cả Modal CLI lẫn script khi in tiếng Việt / ký tự ✓ —
  luôn chạy với `PYTHONUTF8=1`.

---

## 5. Ghi chú: model đang dùng là bản convert của cá nhân

`VI_MODEL = "diepho/PhoWhisper-medium-ct2"` — bản convert CT2, **70 lượt tải** trên HuggingFace,
không phải bản chính thức từ VinAI (`vinai/PhoWhisper-*` có ~7.700 lượt).

> **Đã kiểm chứng (§4b)**: benchmark cho thấy bản này **tốt hơn** bản convert thay thế
> (`mad1999`, 7,88% vs 9,28%). Lượt tải thấp không phản ánh chất lượng. Nghi ngờ ban đầu ở mục
> này **đã được bác bỏ bằng số đo** — không cần thay, và cũng không nên coi đây là biến số
> đáng ngờ nữa.

Nâng lên PhoWhisper-**large** sẽ chính xác hơn đáng kể, nhưng **vi phạm ràng buộc không tăng
model** đã chốt — để ngỏ cho tương lai nếu đổi ý (T4 16GB vẫn đủ VRAM, và theo §0 thì wall-time
nhiều khả năng không đổi vì diarization vẫn là bên chậm hơn).

---

## 4c. ĐÃ THỬ & HOÀN NGUYÊN: chế độ song ngữ cho họp chêm tiếng Anh (2026-08-17)

Nhu cầu có thật: **46% lỗi còn lại liên quan tới tiếng Anh chêm** (225/485). Bộ test có
đúng loại nội dung này — `Descon`, `The Forest City`, `Vietnam Report`, `CEO Forum` — và
model nghe sai thành `bitcoin`, `seattle`, `việt nam ri bót`.

Đã thử bật chế độ song ngữ. **Kết quả: PHẢI HOÀN NGUYÊN.**

| Chế độ | WER (bench) | WER (production thật) |
|---|---|---|
| `vi` thuần | 7,00% | **7,00%** |
| song ngữ | 6,59% ✅ | **16,96%** ❌ |

Bench nói tốt hơn, đường thật tệ hơn **2,4 lần**.

**Nguyên nhân**: chế độ song ngữ dùng `language=None` + `BILINGUAL_MEETING_INITIAL_PROMPT`,
mà prompt đó **thiếu hướng dẫn định dạng số** (bản tiếng Việt `MEETING_INITIAL_PROMPT` có nêu
rõ *"Cách ghi số: ngày 14/8/2026, 29.586 tỷ đồng"*). Hậu quả:

| Ground truth | Chế độ song ngữ |
|---|---|
| `2026-2031` | `hai nghìn không trăm hai mươi sáu đến...` |
| `371 tỷ đồng` | `ba trăm bảy mươi mốt tỷ đồng` |

Với biên bản họp, con số là thông tin cốt lõi → bước lùi nghiêm trọng.

**Vì sao bench đo sai**: `.tmp/modal_bench_app.py` gọi thẳng `_chay_stt`, **bỏ qua
`normalize_vietnamese_numbers`** của production. Đây đúng là cái bẫy §6 đã cảnh báo. Từ nay
dùng `.tmp/verify_production.py` (gọi `transcribe_file_modal`) để xác nhận trước khi kết luận.

### Phát hiện kỹ thuật giữ lại (nếu làm lại sau này)

- `_detect_language_regions` coi `"multi"` là **giá trị dự phòng**, chỉ dùng khi KHÔNG nhận
  diện được ngôn ngữ. Tiếng Việt luôn detect chắc chắn → mọi khối thành `vi` → chế độ song
  ngữ **không bao giờ kích hoạt**. Đã thêm token riêng `"bilingual"` phân biệt "caller yêu
  cầu" với "dự phòng" — vẫn giữ trong code.
- `_model_for_language("multi")` trước đây dùng `model_en` (Whisper gốc). **Đã đổi sang
  `model_vi` (PhoWhisper) và giữ lại** — Whisper gốc giữ tên riêng nước ngoài tốt hơn (5/9 so
  với 1/9) nhưng sai từ thuần Việt (test6: `nàng thơ`→`năng thơ`, WER 18,8% vs 7,6%).
- Khối phát hiện ngôn ngữ rộng **15 giây** (`LANGUAGE_ROUTE_WINDOW_S`), trong khi chêm tiếng
  Anh chỉ vài từ giữa câu → về bản chất cơ chế này giải bài toán "đoạn dài tiếng Anh xen đoạn
  dài tiếng Việt", KHÔNG phải "từ tiếng Anh lẻ trong câu tiếng Việt".

**Muốn thử lại**: sửa `BILINGUAL_MEETING_INITIAL_PROMPT` thêm hướng dẫn định dạng số trước,
rồi đo qua `.tmp/verify_production.py`. Cách an toàn hơn cho tên riêng: thêm vào lexicon
hotwords, không đụng chế độ ngôn ngữ.

---

## 5b. ⚠️ LỖI CÓ SẴN CHƯA SỬA: `clean_transcript_text` xoá trắng câu kết thúc bằng cụm Latin

Phát hiện 2026-08-17 khi đo. **Không phải lỗi mới — đã kiểm chứng bằng `git stash` là có từ trước.**

```python
clean_transcript_text("doanh nghiệp FDI và CEO", language="vi")  -> ""
clean_transcript_text("công ty vietnam report", language="vi")   -> ""
clean_transcript_text("tăng trưởng gi đi pi năm nay", language="vi") -> ""
```

Nguyên nhân: `_strip_english_junk()` cắt mọi cụm ≥3 từ Latin ở cuối chuỗi (nhắm vào rác
decoder), nhưng câu tiếng Việt kết thúc bằng tên riêng/viết tắt nước ngoài cũng khớp và bị
nuốt sạch.

**Mức nghiêm trọng: cao hơn mọi vấn đề WER ở trên** — đây là **mất nội dung thật** trong biên
bản họp, không phải sai chính tả. Câu càng nhiều thuật ngữ tiếng Anh (họp kỹ thuật, tài
chính) càng dễ mất.

Cũng vì lỗi này mà quy tắc `gi đi pi → GDP` **đã bị bỏ** khỏi `_SPELLED_OUT_ABBREV`: chuỗi
`GDP` sinh ra ở cuối câu lại kích hoạt đúng bộ lọc đó. Sửa được gốc thì thêm lại được.

Hướng sửa gợi ý (chưa làm): chỉ cắt khi cụm Latin **không khớp** danh sách viết tắt/tên riêng
đã biết trong lexicon, hoặc yêu cầu thêm dấu hiệu rác thật (lặp từ, `avg_logprob` thấp).

---

## 6. Bắt buộc: cách đo (không đo thì đừng chốt)

Khác với tối ưu tốc độ (có sẵn `diarize_s`/`stt_s`/`wall_s` để so), **độ chính xác không tự
đo được** — phải có bộ đối chứng:

1. Chọn **2-3 file họp thật**, đa dạng: 1 file sạch, 1 file nhiễu/nhiều người, 1 file có giọng
   địa phương.
2. Với mỗi file, làm **bản transcript chuẩn (ground truth)** — sửa tay cho đúng hoàn toàn.
   Tốn công một lần, dùng lại mãi.
3. Sau mỗi bước, chạy lại và so với ground truth. Chỉ số nên dùng: **WER** (Word Error Rate),
   và đếm riêng **lỗi tên riêng** (thứ hotwords nhắm tới).
4. Ghi lại số đo vào bảng để thấy từng bước đóng góp bao nhiêu — tránh sửa 4 thứ cùng lúc rồi
   không biết cái nào có tác dụng.

**Nguyên tắc**: sửa **một bước một**, đo, rồi mới sang bước tiếp.

---

## 7. Việc KHÔNG nên làm

| Ý tưởng | Vì sao không |
|---|---|
| Tối ưu STT cho *nhanh* hơn | Đang thừa tốc độ, thiếu độ chính xác — đi ngược mục tiêu (§0) |
| Sửa cả 4 bước rồi mới đo | Không biết bước nào có tác dụng, bước nào phản tác dụng |
| Tăng khử nhiễu để "sạch hơn" | Dễ bào mất phụ âm cuối tiếng Việt — phải nghe thử, không suy đoán (§4) |
| Dựa hoàn toàn vào LLM hậu xử lý để sửa tên riêng | LLM không biết tên nội bộ công ty; hotwords mới là chỗ sửa đúng (§3) |
| Hạ `beam_size` để bù thời gian bước 1 | Cả hai bước đều đổi tốc độ lấy chính xác — hạ cái này để nâng cái kia là tự triệt tiêu |
