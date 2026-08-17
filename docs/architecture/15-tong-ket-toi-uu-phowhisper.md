# 15 — Tổng kết đợt tối ưu PhoWhisper (2026-08-17)

> Ghi lại **những gì đã sửa, đã đo, và đã hoàn nguyên** trong một đợt làm việc.
> Chi tiết kỹ thuật: [13 — Nút cổ chai diarization](13-toi-uu-diarization-bottleneck.md) ·
> [14 — Tăng độ chính xác PhoWhisper](14-tang-do-chinh-xac-phowhisper.md)
>
> Nguyên tắc xuyên suốt: **không chốt gì nếu chưa đo qua đúng đường production.**

---

## 1. Kết quả tổng thể

| Chỉ số | Trước | Sau |
|---|---|---|
| **Độ chính xác (WER)** | 7,88% | **7,00%** (ít hơn 11% lỗi) |
| **Tốc độ diarization** | 0,69× realtime | **0,126×** (nhanh hơn ~5,5 lần) |
| **Thời gian xử lý file 1 giờ** | ~41 phút | **~8 phút** |

181/181 test pass (150 sẵn có + 31 test ngữ cảnh cuộc họp, xem §7).

---

## 2. Đã sửa (đang chạy production)

### 2.1. Tốc độ — `modal_app.py`

| Thay đổi | Lý do |
|---|---|
| `@app.cls(..., cpu=8.0, ...)` | Không khai báo thì Modal chỉ cấp ~0,125 core, trong khi code xin 8 luồng → tranh chấp |
| `num_threads` 4 → 8 (diarization) | Khớp số core được cấp |

Đo thật (4 file, 962s audio): 4 luồng → 0,171× · **8 → 0,130×** · 16 → **0,232×** (chậm hơn cả 4 do vượt số core).

Diarization là nút cổ chai thật (STT trên GPU chỉ 0,135×), nên đây là thay đổi quyết định wall-time. Kết quả diarization **không đổi** — cùng số segment, thread chỉ ảnh hưởng tốc độ tính.

### 2.2. Độ chính xác — `src/services/transcript_postprocess.py`

Ba bước chuẩn hoá mới, chạy sau vòng lặp dọn rác:

| Hàm | Giảm WER | Việc |
|---|---|---|
| `shorten_city_names()` | **−0,53đ** | `Thành phố Hồ Chí Minh` → `TP.HCM` |
| `normalize_spelled_abbreviations()` | −0,28đ | `ép đi ai` → `FDI`, `xi i âu` → `CEO` |
| `normalize_tone_marks()` | −0,07đ | `hoá` → `hóa` |

**Vì sao rút gọn tên thành phố là đúng**: transcript ở dự án này phục vụ **thư ký soạn biên bản**, nên ground truth chính là văn phong đích. Biên bản thật viết `TP.HCM`.

`shorten_city_names()` sinh quy tắc **tự động từ alias trong lexicon** (7 thành phố trực thuộc TW) — thêm tỉnh/thành mới vào lexicon là tự có hiệu lực, không phải sửa code.

**Cạm bẫy đã tránh**: `hoàn`, `hoạt`, `toàn`, `đoạn`, `khoảng` là chính tả **duy nhất đúng**, không phải biến thể quy ước. Quy tắc chỉ đổi khi âm tiết kết thúc ngay đó (không có phụ âm cuối n/m/c/p/t/g/h). Áp bừa `oà→òa` sẽ làm hỏng transcript.

Ghi chú: `hoá` và `hóa` **đều là NFC hợp lệ** — đây là hai quy ước đặt dấu thanh tiếng Việt, `unicodedata.normalize()` không chữa được, phải ánh xạ bằng bảng.

### 2.3. Sửa kèm — `scripts/_pyrun.sh`

Hook ghi log AI không chạy vì script chỉ kiểm tra `command -v python3` **resolve** được, không kiểm tra có **chạy** được. Trên Windows, `python3` trúng App-execution-alias giả (stub không hoạt động) → hook fail âm thầm. Nay mỗi ứng viên đều được thử `--version` thật trước khi chọn, có thêm fallback vào `.venv` của repo.

---

## 3. Đã đo và KHÔNG áp dụng (quan trọng không kém)

| Giả thuyết | Kết quả đo | Kết luận |
|---|---|---|
| Đổi `int8_float16` → `float16` | 7,88% → 7,82% | **Nhiễu** (hơn 4 file, kém 4 file, lệch 4/546 lỗi), lại chậm hơn 6% → giữ int8 |
| Nâng `beam_size` 5 → 8 | 7,88% → 8,08–8,25% | **Phản tác dụng**: tệ hơn VÀ chậm hơn 19% → giữ beam 5 |
| Đổi sang bản CT2 khác (`mad1999`) | 7,88% vs 9,28% | Bản đang dùng **tốt hơn**, thắng 7/9 file → không đổi model |
| Nâng trần hotwords (6→12→20) | 8,25% → 8,18% | Gần như không sinh thêm hotword (1,6→1,8) → không đáng |
| Chế độ song ngữ | 7,00% → **16,96%** | **Hoàn nguyên** — xem §4 |
| Thêm 17 thực thể vào lexicon | 7,00% → 7,09% | **Gỡ bỏ** — xem §5.2 |
| Bơm bộ hotword nền tự động (6→25 từ) | 7,00% → 7,29% | **Gỡ bỏ** — xem §8 |

Ghi lại các giả thuyết sai cũng có giá trị: nó ngăn người sau tốn công thử lại.

**Điểm chung của 3 lần thất bại cuối**: đều là nỗ lực *đoán trước* nội dung cuộc họp bằng
cách nhồi thêm từ vựng. Hệ thống không thể biết cuộc họp sắp bàn gì — chỉ người tạo cuộc
họp mới biết. Xem §8 phần "Hướng đúng".

---

## 4. Đã thử và HOÀN NGUYÊN: chế độ song ngữ

Nhu cầu có thật — **46% lỗi còn lại liên quan tiếng Anh chêm** (`Descon` → `bitcoin`,
`The Forest City` → `seattle`, `Vietnam Report` → `việt nam ri bót`).

Nhưng bật chế độ song ngữ làm WER **7,00% → 16,96%** (tệ hơn 2,4 lần), vì
`BILINGUAL_MEETING_INITIAL_PROMPT` thiếu hướng dẫn định dạng số:

| Ground truth | Chế độ song ngữ |
|---|---|
| `2026-2031` | `hai nghìn không trăm hai mươi sáu đến...` |
| `371 tỷ đồng` | `ba trăm bảy mươi mốt tỷ đồng` |

Với biên bản họp, con số là thông tin cốt lõi → bước lùi nghiêm trọng.

**Bài học đắt giá**: bench (`.tmp/bench_bilingual.py`) đo ra 6,59% — *tốt hơn* — vì nó gọi
thẳng `_chay_stt`, **bỏ qua chuẩn hoá số của production**. Chỉ khi chạy qua
`transcribe_file_modal` mới lộ ra sự thật. Từ nay dùng `.tmp/verify_production.py`.

### Thay đổi giữ lại từ lần thử này

- **`BILINGUAL_MEETING_INITIAL_PROMPT` đã được bổ sung ví dụ định dạng số** (ngày 14/8/2026,
  29.586 tỷ đồng...). Chưa đo lại nên production vẫn dùng `vi`; muốn bật lại thì đổi `"vi"`
  thành `"bilingual"` trong `stt_modal._detect_audio_hotwords` rồi chạy
  `.tmp/verify_production.py` xác nhận trước.
- `_model_for_language("multi")` nay dùng **PhoWhisper** thay Whisper gốc. Whisper gốc giữ
  tên riêng nước ngoài tốt hơn (5/9 so với 1/9) nhưng sai từ thuần Việt (test6:
  `nàng thơ`→`năng thơ`, `xuồng`→`xuống`, WER 18,8% vs 7,6%) — không đáng đánh đổi.
- Token `"bilingual"` phân biệt **"caller yêu cầu song ngữ"** với **"giá trị dự phòng"**.
  Trước đây `_detect_language_regions` coi `"multi"` là dự phòng, mà tiếng Việt luôn nhận
  diện chắc chắn → mọi khối thành `vi` → chế độ song ngữ **chưa bao giờ kích hoạt được**.

---

## 5. ⚠️ Việc còn treo

### 5.1. ✅ ĐÃ SỬA: mất nội dung câu kết thúc bằng cụm Latin

```python
# TRƯỚC (lỗi có sẵn, xác minh bằng git stash là có từ trước):
clean_transcript_text("doanh nghiệp FDI và CEO", language="vi")   # -> ""
clean_transcript_text("dự án The Forest City", language="vi")     # -> ""
```

**Hai nguyên nhân gốc:**

1. `_latin_word_ratio()` coi **âm tiết tiếng Việt viết không dấu** (`doanh`, `cong`, `va`)
   là từ nước ngoài → câu tiếng Việt bình thường vượt ngưỡng 0,4 và bị xoá cả câu. Đã thêm
   `_is_vietnamese_syllable()` mô tả cấu trúc âm tiết tiếng Việt để tách `doanh/nghiep/cong`
   khỏi `forest/subscribe`.
2. Regex cắt **mù** mọi cụm ≥3 từ Latin cuối câu, bất kể tên riêng thật hay rác. Nay chỉ cắt
   khi cụm **toàn từ chức năng tiếng Anh** (`_EN_FILLER`) — rác decoder gồm toàn từ vô nghĩa,
   còn câu thật luôn có ít nhất một từ mang thông tin.

**Nguyên tắc**: sót lại vài từ rác vô hại hơn hẳn mất nguyên câu nội dung.

**Điểm đáng chú ý nhất**: sửa xong, **WER không đổi chút nào** (7,00% trước và sau) — vì bộ
test không có ca này. Một lỗi xoá mất nguyên câu biên bản mà chỉ số chất lượng hoàn toàn không
thấy. Đây là lý do §7 tồn tại.

### 5.2. ĐÃ ĐO & GỠ BỎ: thêm thực thể vào lexicon làm WER tệ đi

Đã thử thêm **17 thực thể** rút từ lỗi thật (`Descon`, `Novaland`, `NovaWorld`,
`The Forest City`, `Vietnam Report`, `VEC`, `FDI`, `CEO`, `GDP`, `TNHH`...) vào
`data/pho_lexicon/processed/entities.jsonl`.

**Kết quả đo sạch** (đường production, cùng lexicon cho mọi lần chạy):

| Lexicon | WER | Lỗi |
|---|---|---|
| Gốc (14.077 thực thể) | **7,00%** | 485 |
| +17 thực thể | 7,09% | 491 |

→ **Tệ đi 6 lỗi. Đã gỡ bỏ.**

Hai điều đáng ghi nhớ từ lần này:

1. **Số đo lặp lại hoàn toàn ổn định** — hai lần chạy liên tiếp đều ra đúng 491 lỗi. STT
   không dao động giữa các lần chạy, nên chênh lệch ≥5 lỗi là tín hiệu thật.
2. **`data/` bị `.gitignore`** → `git stash` KHÔNG hoàn nguyên lexicon. Suýt nữa quy nhầm
   chênh lệch 6 lỗi này cho thay đổi code. Khi đo, phải kiểm tra cả dữ liệu ngoài git.

Nguyên nhân sâu hơn: hotword chỉ suy từ **30 giây đầu** (`AUTO_CONTEXT_SECONDS = 30`), mà
tên riêng thường xuất hiện giữa file → thêm vào lexicon cũng không được chọn. Thêm từ vào
lexicon **không phải** cách chữa; phải sửa chỗ *chọn* hotword.

### 5.3. Diarization còn 2 hướng chưa làm

Xem [13 §2](13-toi-uu-diarization-bottleneck.md): chỉ diarize vùng có tiếng nói (`_speech_windows`
đã có sẵn), và đổi model embedding `zh-cn` sang bản hợp tiếng Việt.

---

## 6. Công cụ đo để lại

| Script | Việc |
|---|---|
| `.tmp/verify_production.py` | **Đo WER qua đúng đường production** — dùng cái này để chốt |
| `.tmp/modal_bench_app.py` | App Modal riêng (`p034-stt-bench`), không đụng production |
| `.tmp/run_modal_bench.py` | Quét nhiều cấu hình model/compute/beam |
| `.tmp/bench_bilingual.py` | So chế độ ngôn ngữ |
| `.tmp/analyze_errors.py` | Phân loại lỗi thực tế (thay thế/thiếu/thừa) |
| `.tmp/extract_missing_entities.py` | Rút thực thể model nghe sai, chưa có trong lexicon |

### Ba bẫy khi đo WER (bỏ bước nào cũng làm WER sai gấp đôi)

1. Thiếu `prepare_audio_for_stt()` → 21,3% thay vì 7,6%
2. Thiếu **hotwords động** → 18,8% thay vì 7,75%
3. Thiếu `clean_transcript_text()` → 17,5% thay vì 7,88%

### Bẫy vận hành Modal

- `modal deploy` báo **"no changes detected"** và im lặng bỏ qua nếu image hash không đổi —
  phải mount chính file app vào image.
- **Container cũ vẫn phục vụ code cũ** sau deploy (`scaledown_window`) → phải
  `modal container stop -y <id>` thủ công.
- Console Windows cp1252 làm crash cả Modal CLI lẫn script khi in tiếng Việt → luôn chạy
  `PYTHONUTF8=1`.

---

## 7. Chuyển hướng: tối ưu cho CUỘC HỌP, không cho bộ test

### Vấn đề của cách làm cũ

`data/testaudio` chỉ có **9 file bản tin thời sự**. Bám theo chúng để tối ưu có hai rủi ro:

1. **Overfit** — sinh ra quy tắc chỉ đúng với bản tin, làm hỏng cuộc họp thật.
2. **Mù trước lỗi nghiêm trọng** — lỗi xoá trắng câu (§5.1) khiến WER **không đổi chút nào**,
   dù nó xoá mất nguyên câu nội dung biên bản.

Cuộc họp thật khác bản tin ở những điểm bộ test không có:

| Đặc điểm | Bản tin (bộ test) | Cuộc họp thật |
|---|---|---|
| Tên riêng | Địa danh, quan chức công khai | **Tên dự án/sản phẩm nội bộ** — lexicon không thể biết trước |
| Tiếng Anh | Rải rác | **Dày đặc**: `sprint`, `deploy`, `KPI`, `authentication` |
| Cách nói | Đọc trôi chảy, một giọng | **Ngắt quãng, chồng lời, nhiều người** |
| Chất lượng âm | Studio | Micro phòng họp, tiếng ồn, vọng |

### Đã làm: bộ test theo hành vi, không theo file audio

`tests/test_services/test_transcript_postprocess_meeting.py` — **31 test** mô tả *hành vi
đúng*, độc lập với mọi file audio:

- `TestKhongMatNoiDung` — câu kết thúc bằng tên riêng/thuật ngữ tiếng Anh; câu tiếng Việt
  viết không dấu; không bao giờ trả rỗng khi đầu vào có nội dung.
- `TestVanCatDuocRac` — vẫn dọn được rác decoder (bản vá không được làm mất tác dụng dọn rác).
- `TestChuanHoaKhongLamHong` — `hoàn/hoạt/toàn/đoạn/khoảng` giữ nguyên.
- `TestNguCanhHopThat` — đoạn họp kỹ thuật/kinh doanh nhiều thuật ngữ.

**Kiểm chứng bộ test có giá trị thật**: chạy trên code trước khi sửa → **16 test thất bại**;
trên code hiện tại → 31/31 pass. Test không bắt được lỗi là test vô dụng.

### Nguyên tắc từ nay

> **WER là chỉ số phụ, không phải mục tiêu.** Trước khi áp bất kỳ quy tắc nào, hỏi: *"cuộc
> họp thật có như thế không?"* — chứ không phải *"WER trên 9 file có giảm không?"*.

Cụ thể:
- Quy tắc nào chỉ đúng vì ground truth viết thế → cần lý do nghiệp vụ độc lập mới giữ
  (ví dụ `TP.HCM`: đúng vì **biên bản thật viết vậy**, không phải vì nó giảm WER).
- Mọi bản vá phải kèm test hành vi, đủ sức thất bại trên code cũ.
- Việc mất nội dung luôn nghiêm trọng hơn sai chính tả, dù WER không phản ánh.

### Còn cần làm cho cuộc họp thật

| Việc | Vì sao |
|---|---|
| Cho phép **nhập hotword thủ công** trước cuộc họp | Tên dự án nội bộ không có trong lexicon công khai, model không thể đoán |
| Nới `AUTO_CONTEXT_SECONDS` (30s) hoặc probe nhiều đoạn | Thực thể xuất hiện giữa file hiện không được chọn làm hotword (§5.2) |
| Thu **audio họp thật** làm bộ test thứ hai | 9 file bản tin không đại diện cho phòng họp có tiếng ồn, chồng lời |
| Bật lại chế độ song ngữ (prompt đã sửa) | Họp chêm tiếng Anh dày hơn bản tin nhiều |

---

## 8. Đã thử & bác bỏ: bộ hotword nền tự động (2026-08-17)

Ý tưởng: trần hotword thật của Whisper là **223 token** (đo từ mã nguồn
`WhisperModel.get_prompt`: cắt ở `max_length // 2 - 1`, `max_length = 448`), trong khi
cấu hình hiện tại chỉ dùng **~39 token** — tưởng như đang phí 83% ngân sách. Đã xây
`src/services/meeting_hotword_core.py`: 6 nhóm từ vựng công sở theo ngữ cảnh (điều hành,
doanh nghiệp, kỹ thuật, dự án, hành chính, viết tắt), tự nhận diện mảng họp rồi lấp đầy
ngân sách còn thừa (6 → 25 hotword).

**Kết quả: WER 7,00% → 7,29%, tệ đi ở 6/9 file. Đã gỡ khỏi production.**

**Nguyên nhân — kiểm chứng bằng cách đối chiếu hotword được bơm với ground truth:**

| File | Hotword nền CÓ trong nội dung | KHÔNG có |
|---|---|---|
| test7 | `CEO` (1/12) | `CFO`, `CTO`, `FDI`, `GDP`, `KPI`, `OKR`, `sprint`, `deadline`… |
| test2 | **0/12** | tất cả |

**11/12 từ vựng nền không hề xuất hiện trong cuộc họp.** Hotword là *gợi ý có trọng số*,
không phải từ điển tra cứu — bơm từ không liên quan chỉ làm loãng tín hiệu của vài hotword
thật sự đúng. **Nhiều hơn ≠ tốt hơn.**

Cũng đã kiểm tra giả thuyết thay thế ("hotword nền giúp file nhiều tiếng Anh"): không có
tương quan nào giữa mức cải thiện và mật độ từ Latin — `test8` mật độ cao nhất (16%) vẫn
tệ đi.

### Giữ lại gì từ lần này

Module `meeting_hotword_core.py` được giữ, ghi rõ trạng thái "không dùng tự động", vì:

1. **Trần token thật + hệ số quy đổi** — đo bằng tokenizer Whisper trên nhiều kiểu chuỗi:
   từ tiếng Anh 0,312 token/ký tự · cụm tiếng Việt 0,519 · **viết tắt 0,606 (đắt nhất)**.
   Lấy 0,62 làm hệ số để ước lượng luôn *đoán thừa* — đoán thiếu nghĩa là hotword bị cắt
   cụt âm thầm, không có cảnh báo.
2. **Bộ từ vựng theo ngữ cảnh** — dùng cho luồng *người dùng tự chọn trước cuộc họp*, nơi
   từ vựng được chọn vì thật sự liên quan chứ không bơm tự động.

### Hướng đúng cho cuộc họp thật

Cả hai hướng tự động đều đã thất bại có kiểm chứng: thêm thực thể vào lexicon (§5.2) và
bơm từ vựng nền (§8). Điểm chung: **hệ thống không thể đoán được cuộc họp sắp bàn về gì.**

Việc đáng làm tiếp, theo thứ tự:

| Việc | Vì sao |
|---|---|
| **Cho người dùng nhập hotword trước cuộc họp** | Tên dự án/khách hàng nội bộ không có trong lexicon công khai. Người tạo cuộc họp biết, hệ thống không. |
| Nới `AUTO_CONTEXT_SECONDS` hoặc probe nhiều đoạn rải rác | 30 giây đầu thường là chào hỏi/điểm danh — không chứa thuật ngữ chuyên môn |
| Thu audio họp thật làm bộ test thứ hai | 9 file bản tin studio không có tiếng ồn phòng họp, chồng lời, ngắt quãng |
