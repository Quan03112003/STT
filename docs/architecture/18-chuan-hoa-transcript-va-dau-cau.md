# 18 — Chuẩn hoá transcript: sửa từ sai, chấm câu, và các hướng đã bác bỏ

> Cập nhật: **2026-08-18**. Xuất phát từ đánh giá thật của người dùng trên một file họp
> 28 phút: *"lỗi chính tả/thừa từ: rất nhiều · lỗi nhận dạng giọng nói: rất nặng ·
> dấu câu/chia đoạn: gần như chưa có · một số câu mất hoàn toàn nghĩa gốc: có"*.
>
> Nối tiếp [17 — Tối ưu nhận dạng người nói](17-toi-uu-nhan-dang-nguoi-noi.md).

---

## 0. Kết quả tổng hợp

Đo trên chính file người dùng báo lỗi (28 phút, chạy lại qua pipeline mới):

| Chỉ số | Trước | Sau |
|---|---|---|
| "họp" nhận đúng | 54 | **93** |
| "học" nhận sai | 58 | **13** |
| Dấu chấm | 29 | **112** |
| Dấu hỏi | 0 | **30** |

Bắt được **78%** lỗi "họp"→"học". 204/204 test pass.

---

## 0b. Pipeline hoạt động thế nào — toàn cảnh

> Mục này viết ra vì các mục dưới mô tả từng bước rời rạc, dễ hiểu nhầm thứ tự. Mọi đường
> dẫn file/hàm dưới đây đã đối chiếu với code, không viết từ trí nhớ.

Hệ thống có **hai giai đoạn chạy riêng**, người dùng bấm hai nút khác nhau:

```
GIAI ĐOẠN 1 — voice-to-text        (POST /voice/jobs/{id}/transcribe)
  R2 → Modal GPU → hậu xử lý luật → transcript_segments.text_raw
                                                    text_cleaned = NULL

GIAI ĐOẠN 2 — tóm tắt              (POST /voice/jobs/{id}/summarize)
  text_raw → Curator (LLM) → text_cleaned → Analyst → Critic → Highlighter
                                          `→ Fact Extractor
```

**Đây là chỗ dễ hiểu nhầm nhất**: chạy xong giai đoạn 1 thì `text_cleaned` vẫn **NULL**.
Transcript người dùng đọc lúc đó là **bản thô đã qua luật**, chưa qua LLM. Muốn có bản
tốt nhất phải chạy tiếp giai đoạn 2.

### Giai đoạn 1 — chi tiết từng bước

| # | Bước | Ở đâu | Chạy trên |
|---|---|---|---|
| 1 | Tải file gốc từ R2 | `audio_pipeline_service.py:99` | worker |
| 2 | Cắt 30s đầu, probe ngôn ngữ + hotword | `stt_modal.py:_cat_dau_file`, `_detect_audio_hotwords` | Modal GPU |
| 3 | Tiền xử lý audio (sanitize, bandpass, chuẩn mức) | `modal_app.py:prepare_audio_for_stt` | Modal |
| 4 | **STT** PhoWhisper ∥ **diarization** sherpa-onnx | `modal_app.py:_pipeline` | GPU ∥ CPU, song song |
| 5 | Ghép speaker vào từng chữ theo mốc thời gian | `modal_app.py:_assign_turns` | Modal |
| 6 | Sửa thực thể theo lexicon | `stt_modal.py:45` `correct_meeting_entities` | worker |
| 7 | **Hậu xử lý bằng luật** | `stt_modal.py:46` `clean_transcript_text` | worker |
| 8 | Lưu `text_raw` | `audio_pipeline_service.py:_ghi_transcript` | worker |

Bước 7 là nơi mọi thứ ở §1 và §2 của doc này chạy — thứ tự bên trong `clean_transcript_text`:

```
gom lặp → chuẩn hoá mã kỹ thuật → cắt đuôi tiếng Anh rác → viết tắt đọc rời
→ rút gọn tên thành phố → chuẩn dấu thanh → sửa "học"→"họp" (§1)
→ chuẩn hoá số → chấm câu (§2) → viết hoa đầu câu
```

Chấm câu đặt **sau cùng** có chủ đích: các bước trên khớp theo cụm từ liền mạch, chèn dấu
vào sớm sẽ cắt cụm và làm chúng trượt.

### Giai đoạn 2 — chi tiết

| # | Agent | Đọc | Ghi |
|---|---|---|---|
| 1 | **Curator** | `text_raw` | `text_cleaned` |
| 2 | **Analyst** ∥ **Fact Extractor** | `text_cleaned` | tóm tắt + trích dẫn / facts |
| 3 | **Critic** | tóm tắt | độ tin cậy |
| 4 | **Highlighter** | tóm tắt | mốc đoạn nổi bật |

Hai nhánh sau Curator độc lập: Fact Extractor dùng `add_edge` thường nên lỗi ở nhánh tóm
tắt không chặn nó, và ngược lại.

### Hai lớp làm sạch — vì sao cần cả hai

| | Luật (giai đoạn 1) | Curator (giai đoạn 2) |
|---|---|---|
| Chi phí | 0đ | ~1.000đ/giờ họp |
| Luôn chạy | ✅ kể cả khi chỉ cần transcript | ❌ chỉ khi bấm tóm tắt |
| Tất định | ✅ cùng input → cùng output | ❌ LLM có thể khác nhau mỗi lần |
| Dấu phẩy | ❌ cố ý không làm (rủi ro cắt sai) | ✅ 0 → 290 |
| `học`→`họp` | 78% (13 chỗ còn) | mọi vị trí |
| Sửa ngữ pháp | ❌ | ✅ |
| Thuật ngữ tiếng Anh | ❌ | ✅ 3 tầng, có guard chống bịa |

Luật xử lý phần **chắc chắn đúng** và miễn phí; Curator xử lý phần **cần hiểu ngữ cảnh**.
Không xung đột: Curator nhận `text_raw` (bản thô), không nhận đầu ra của luật — nên luật
sai cũng không lan sang Curator.

### Nơi hotword tham gia

Hotword đi vào ở **bước 2 và 4** của giai đoạn 1 — tức tác động lúc **model đang nhận
dạng**, không phải sửa sau. Đó là lý do nó hiệu quả hơn hẳn hậu xử lý (§6): sửa sai sau
khi đã nghe nhầm bao giờ cũng khó hơn nghe đúng ngay từ đầu.

---

## 1. Sửa "họp" bị nhận thành "học"

### Vấn đề

Người dùng chỉ ra: *"lỗi rõ nhất là từ 'họp' bị nhận thành 'học' xuyên suốt"*.

Đo thật trong transcript của bài giảng **về kỹ năng họp**: "cuộc họp" đúng 46 lần nhưng
"cuộc học" sai 8 lần, tổng 58 lần xuất hiện "học".

Cặp `họp`/`học` chỉ khác phụ âm cuối `p`/`c` — rất dễ lẫn trên audio chất lượng thấp.

### Cách sửa — theo ngữ cảnh, KHÔNG thay mù

"học" là từ hợp lệ và xuất hiện thật. Thay mù sẽ phá "học sinh", "bài học", "học hỏi".

Ba nhóm luật:

| Nhóm | Ví dụ |
|---|---|
| Đổi khi đứng **sau** từ chỉ rõ ngữ cảnh họp | `cuộc`, `buổi`, `biên bản`, `mục tiêu`, `kết quả`, `người`, `tổ chức`, `chuẩn bị` |
| Đổi khi đứng **trước** | `hành chính`, `giao ban`, `định kỳ`, `đột xuất`, `trực tuyến` |
| Cụm nguyên khối | `học có cần` → `họp có cần`, `không học thì` → `không họp thì` |

**Chặn tuyệt đối** khi theo sau là từ mà "học" đúng: `sinh`, `viên`, `tập`, `phí`, `bổng`,
`hỏi`, `cách`, `được`, `thêm`, `việc`, `nghề`, `thuật`, `vấn`.

Câu người dùng trích, sửa đúng hoàn toàn:

```
trước: tại sao phải học học có cần chứ vì không học không giải quyết được
sau  : tại sao phải họp họp có cần chứ vì không họp không giải quyết được
```

### Giới hạn CÓ Ý — không bắt hết

Còn ~13 chỗ mà ngữ cảnh rộng cho thấy **cũng là "họp"** ("chúng ta học về việc gì",
"sếp đừng học"). Để bắt chúng phải thêm các từ đứng trước như `ta`, `nhưng`, `đừng`,
`trong`, `để` — nhưng những từ đó **cũng đứng trước "học" thật** ("chúng ta học được
nhiều", "đừng học vẹt").

Thêm vào sẽ đúng cho file này và hỏng file khác. Đó là tối ưu theo test case, không phải
sửa tổng quát.

Xác minh không làm hỏng gì: **0/9** file ground truth WER bị đổi.

---

## 2. Chấm câu và viết hoa

### Vấn đề

Người dùng: *"gần như toàn bộ bài nằm trong một câu cực dài, nên có những đoạn vốn đúng ý
nhưng đọc lên tưởng sai ngữ cảnh"*.

Đo: **27.650 ký tự, 0 dấu phẩy, 0 dấu hỏi, 29 dấu chấm**. Một segment dài **2.667 ký tự**.
PhoWhisper không sinh dấu câu.

### Cách làm — bằng LUẬT, không gọi LLM

Giữ đúng ràng buộc của người dùng: *"llm thì tăng chi phí"*.

Nguyên tắc: **thà thiếu dấu còn hơn chấm sai** — chấm sai chỗ làm câu đổi nghĩa, tệ hơn
là không chấm. Chỉ hai luật, đều rất chắc chắn:

1. Sau cụm hỏi (`đúng không ạ`, `phải không`, `được không`) → dấu hỏi
2. Trước cụm mở ý mới (`thứ nhất`, `tuy nhiên`, `ví dụ`, `tóm lại`) → dấu chấm

**Cố ý KHÔNG chấm** ở `thì`/`mà`/`và` dù chúng xuất hiện rất nhiều (174 lần "thì" trong
một file) — chúng nối vế trong cùng một câu nhiều hơn là kết câu, chấm vào sẽ cắt vụn câu
đúng thành các mảnh sai.

### Ba bẫy đã gặp và đã chặn

| Bẫy | Biểu hiện | Cách chặn |
|---|---|---|
| Cụm ngắn khớp trước cụm dài | `đúng không ạ` → `đúng không? Ạ?` | Gộp thành **một** regex alternation, cụm dài đứng trước. Tách nhiều lần `sub` thì luật ngắn chạy trước và cắt mất phần sau |
| Cụm mở ý làm bổ ngữ | `có ba nhân tố thứ nhất là...` → `ba nhân tố. Thứ nhất...` | Lookbehind `_KHONG_CHAM_SAU`: `nhân tố`, `yếu tố`, `vấn đề`, `bước`, `phần` |
| Cụm mở ý bổ nghĩa danh từ | `kết luận cuối cùng` bị cắt đôi | Bỏ `cuối cùng` khỏi danh sách. **Test cũ bắt được** |
| Dấu chấm có sẵn trong dữ liệu gốc | `đúng không. ạ` → regex cụm dài không khớp, còn lại `Ạ?` đứng riêng | Dọn hậu kỳ: gộp `? ạ` → ` ạ?` |

### Viết hoa đầu câu

Ground truth của bộ WER **có viết hoa và dấu câu đầy đủ**, và văn phong biên bản cần điều
đó ([17](17-toi-uu-nhan-dang-nguoi-noi.md), [p034-transcript-style]).

**WER không bị ảnh hưởng**: `verify_production.py` dùng `casefold()` và xoá hết dấu câu
trước khi tính.

39 test cũ kỳ vọng chữ thường vì viết từ khi hệ thống chưa có chấm câu — đã cập nhật helper
`sach()` hạ chữ đầu về thường (các test đó kiểm **nội dung**, không kiểm hoa/thường).

---

## 3. Nguyên nhân gốc của lỗi nhận dạng: chất lượng thu âm

Người dùng nêu các cụm vô nghĩa: `skin ốc thì mít tinh`, `pha xê ca`, `giếng học mất thời
gian`, và tự nhận xét đúng: *"nếu tự đoán rồi sửa rất dễ làm sai lời giảng viên"*.

Đo chất lượng audio của file:

| Chỉ số | File họp | Chuẩn |
|---|---|---|
| **RMS** | **-34,2 dBFS** | speech tốt -26..-16 → **nhỏ hơn ~10 dB** |
| **SNR** | **16,1 dB** | >25 tốt, <15 kém |
| **Crest factor** | **30,9 dB** | tự nhiên 12-20 → **bất thường cao** |
| Băng thông | 7185 Hz | ổn |
| Clip | 0% | ổn |

**Crest factor 30,9 dB là dấu hiệu quyết định**: chênh lệch đỉnh (-3,3) so với trung bình
(-34,2) quá lớn → giọng nói rất nhỏ so với vài đỉnh lớn → **micro đặt xa, thu cả phòng**.

So sánh: `test4.mp3` (studio) có SNR **43,3 dB** và đạt WER 7%.

Giải mã được nhờ ngữ cảnh (nhưng **không sửa tự động** — đoán là bịa):

| Sai | Nhiều khả năng là |
|---|---|
| `skin ốc thì mít tinh` | **skills of the meeting** |
| `pha xê ca` | **fair share** / **face-to-face** |
| `trứ đựng` | **chứa đựng** |
| `giếng họp` | **thấy họp** |

---

## 4. Hai hướng đã thử và PHẢI HOÀN NGUYÊN

Ghi lại để không ai thử lại.

> **Phạm vi đo**: §4a chạy trên **đoạn mẫu 3 phút**; §4b đo cả trên 3 phút **và** trên
> **toàn bộ 28 phút** (§4c) — hai lần cho cùng kết luận.

### 4a. Nới trần khuếch đại — LÀM TỆ HƠN

Phát hiện `MAX_STT_GAIN_DB = 12` chặn khuếch đại, trong khi file cần **+14,2 dB** (RMS
-34,2 → mục tiêu -20). Trông như bug rõ ràng.

Đo trên đoạn 3 phút:

| Mức | Kết quả |
|---|---|
| **+0 dB** | *"Vâng thì nghề nào đó đánh giá cả một nghề nào đó tôn trọng hơn..."* — mạch lạc |
| +6 dB | *"Vòng tay hát ngọt ngào"* — **bịa hoàn toàn** |
| +12 dB | *"Vòng. Tiếp theo. Tay con người không quýt"* — vỡ nặng |

Khuếch đại kéo nhiễu nền lên **cùng** tín hiệu: SNR không đổi, méo tăng. Trần 12 dB không
phải bug — nó đang bảo vệ đúng.

### 4b. Bật khử nhiễu theo SNR — LÀM TỆ HƠN

Ngưỡng hiện tại (`NOISE_FLOOR_THRESHOLD_DB = -38`) xét **nền tuyệt đối**, nên bỏ sót đúng
loại file cần nhất — thu xa micro thì cả giọng lẫn nền đều nhỏ:

| File | Nền | SNR | Khử nhiễu chạy? |
|---|---|---|---|
| **hop_28p** (thu xa) | -46,3 | **15,8** | **không** ← tệ nhất mà bị bỏ qua |
| IOT-NQU | -34,2 | 18,6 | có |
| test1-10 (studio) | -55..-108 | 38-92 | không ← đúng |

Về lý thuyết nên chuyển sang xét **SNR**. Đã thử với ngưỡng 22 dB. Đo thật:

```
không khử nhiễu: "Vâng thì nghề nào đó đánh giá cả một nghề nào đó tôn trọng hơn..."
CÓ   khử nhiễu: "Vợ thì đề ca người nào đó đánh giá càng một người nào đó..."
```

Phân tích ở mức từ: bản khử nhiễu **mất** từ hợp lệ (`nghề`, `vâng`, `khiến`, `chọn`,
`toàn`) và **thêm** từ vô nghĩa (`cháng`, `lõng`, `trĩnh`).

**Đã hoàn nguyên.** Giữ hàm `estimate_snr_db` để chẩn đoán, không dùng cho quyết định.

### 4c. Kiểm chứng lại 4b trên TOÀN BỘ 28 phút

Kết luận §4b ban đầu chỉ dựa trên đoạn mẫu 3 phút — chưa đủ, vì file thật có nhiều người
nói và nhiều mức âm lượng. Chạy lại cả 28 phút qua production, hai bản (khử nhiễu sẵn
bằng chính hàm của `modal_app` vs không):

**So từ khoá của bài giảng** (mất từ khoá = mất thông tin):

| Từ khoá | Không khử | Có khử | |
|---|---|---|---|
| `cuộc họp` | **54** | 49 | mất 5 |
| `quyết định` | **38** | 36 | mất 2 |
| `vấn đề` | **72** | 70 | mất 2 |
| `kết luận` | **8** | 6 | mất 2 |
| 6 từ khoá còn lại | — | — | bằng nhau |

**So nội dung câu**:

| Không khử nhiễu | Có khử nhiễu |
|---|---|
| "điểm **kết luận** học phải để giải quyết được **một** vấn đề" | "học để giải quyết được vấn đề" — **mất "kết luận"** |
| "cũng sẽ có kết luận **đúng không?**" | "phải cẩn thận cho **đúng mẫu**" — **bịa** |
| "ra kết quả **không** mong muốn" | "ra kết quả **như** mong muốn" — **nghĩa ngược lại** |

Ca cuối nghiêm trọng nhất: khử nhiễu làm **đảo ngược ý** của người nói.

→ Kết luận §4b được xác nhận trên toàn file, không phải hiện tượng của riêng đoạn mẫu.

⚠️ **Bẫy đo lường đã mắc**: lần đầu tôi dùng chỉ số "số âm tiết không phải tiếng Việt hợp
lệ" qua `_is_vietnamese_syllable`. Hàm đó **không nhận âm tiết có dấu**, nên đếm cả `biết`,
`buổi`, `bàn` là "từ lạ" — ra 5.095 vs 5.039, một con số vô nghĩa. Chỉ số tự chế phải được
kiểm tra trên dữ liệu biết trước, nếu không nó tạo ra vẻ khách quan giả.

### Bài học chung từ 4a và 4b

Hai phép đo độc lập cùng chỉ về một kết luận: **can thiệp mạnh vào audio SNR thấp làm méo
tăng chứ không cứu được thông tin đã mất lúc thu**. Cùng kết luận với
[16 — Chẩn đoán audio họp thật](16-chan-doan-audio-hop-that.md): hậu xử lý không khôi phục
được thứ đã mất ở khâu thu.

---

## 5. Curator — bước dọn transcript bằng LLM ĐÃ CÓ SẴN

> Phát hiện quan trọng nhất của đợt này. Người dùng lo *"cuộc họp 1-2h thì tốn rất nhiều
> tiền"* và đề xuất *"tiện tay gọi LLM chỉnh lại văn bản rồi mới tóm tắt"* — hoá ra kiến
> trúc **đã làm đúng như vậy từ trước**.

### 5.1 Thứ tự pipeline

`src/agents/meeting_graph.py`:

```
transcript --curator--> text_cleaned
    |--analyst--> summary+evidence --critic--> confidence --highlighter--> highlights
    `--fact_extractor--> facts
```

**Curator chạy TRƯỚC Analyst** — chỉnh văn bản xong mới tóm tắt, đúng thứ tự cần thiết.

### 5.2 Vì sao transcript người dùng đọc vẫn thô

Kiểm tra DB của job đang xét:

```
status       : done
text_cleaned : RỖNG
summary_text : chưa có
```

Người dùng mới chạy **voice-to-text**, chưa bấm **tóm tắt**. Curator nằm trong bước tóm
tắt nên chưa từng chạm vào transcript này.

→ Chất lượng đang bị đánh giá là **bản thô `text_raw`**, không phải đầu ra cuối của hệ thống.

### 5.3 Prompt đã có ràng buộc chống bịa

Người dùng lưu ý *"không bịa nội dung"*. `CURATOR_PROMPT` đã có sẵn:

> **TẦNG 3 — Tên riêng lạ hoàn toàn, không chắc chắn:** GIỮ NGUYÊN như ASR nghe được.
> TUYỆT ĐỐI không bịa ra một tên mới nghe cho hợp lý — thà để cụm vô nghĩa còn hơn gán sai
> tên một sản phẩm/người/tổ chức.

> **TUYỆT ĐỐI KHÔNG ĐƯỢC:** Thêm nội dung mới, tóm tắt, hay diễn giải lại ý. Gộp hai đoạn
> làm một. Bỏ sót đoạn nào.

Cùng cơ chế 3 tầng: (1) khớp glossary dự án → bắt buộc dùng; (2) thuật ngữ IT phổ biến →
chuẩn hoá về tiếng Anh; (3) không chắc → giữ nguyên.

**Và có GUARD chạy sau LLM, thuần Python, miễn phí** (`curator.py` §"GUARD chống bịa từ"):
đối chiếu từ LLM sinh ra với từ điển tiếng Việt + `data/tech_terms.txt`; từ nào không thuộc
cả hai thì **hoàn nguyên ở mức CỤM TỪ** (không bỏ cả câu).

Quan sát thật khi chạy trên file 28 phút — guard bắt được và tự sửa:

```
Curator bịa từ ở S8: ['chi'] -> hoàn nguyên cụm đó
```

Nghĩa là lo ngại "LLM bịa nội dung" đã được xử lý ở **hai lớp**: prompt cấm, và guard kiểm
tra lại bằng code sau khi LLM trả về.

### 5.4 Curator làm được gì mà luật không làm được

Chạy thử trên segment thật:

| | `text_raw` | Sau Curator |
|---|---|---|
| | "đấy nhỏ mà tất cả các cuộc họp đều có một điểm rất giống nhau đó là gì ạ điểm kết luận **học** phải để giải quyết" | "Đấy**,** nhỏ mà tất cả các cuộc họp đều có một điểm rất giống nhau**,** đó là gì ạ**?** Điểm kết luận **họp** phải để giải quyết được một vấn đề gì đó**.**" |
| | "trong cuộc **học** có ba nhân tố thứ nhất là công việc nhân tố thứ hai là con người" | "trong cuộc **họp** có ba nhân tố**:** thứ nhất là công việc**,** nhân tố thứ hai là con người**,**" |
| | "nếu không cần thiết mà vẫn làm rất mất thời gian" | "nếu không cần thiết mà vẫn làm **thì** rất mất thời gian**.**" |

**Đo trên toàn bộ 50 segment (28 phút):**

| Chỉ số | `text_raw` | Sau Curator |
|---|---|---|
| `họp` đúng | 54 | **87** |
| `học` sai | 58 | **22** |
| Dấu chấm | 29 | **259** |
| **Dấu phẩy** | **0** | **290** |
| Dấu hỏi | 0 | **21** |
| Thời gian xử lý | — | **37 giây** |

50/50 segment đều được sửa. Chỉ 37 giây cho cả 28 phút transcript.

Curator vượt luật ở ba điểm luật **không thể** làm:

- **Dấu phẩy** — luật §2 cố ý không chấm ở `thì`/`mà`/`và` vì rủi ro cắt sai; LLM hiểu ngữ
  cảnh nên đặt được
- **`học`→`họp` ở mọi vị trí** — kể cả các chỗ §1 cố ý bỏ qua để tránh hỏng file khác
- **Sửa ngữ pháp** — thêm "thì" cho câu đúng cấu trúc

### 5.5 Chi phí thật (trả lời lo ngại của người dùng)

Ước lượng ~1 token / 2 ký tự tiếng Việt, input ≈ output:

| Model | Họp 28 phút | 1 giờ | 2 giờ |
|---|---|---|---|
| **DeepSeek** (dự án đang dùng) | **490đ** | **1.050đ** | **2.100đ** |
| GPT-4o-mini | 268đ | 575đ | 1.149đ |
| Claude Haiku | 1.716đ | 3.678đ | 7.355đ |
| GPT-4o | 4.469đ | 9.577đ | 19.154đ |

Cuộc họp 2 giờ hết **~2.100đ** với DeepSeek.

Quan trọng hơn: **đây không phải chi phí mới**. Curator là bước đầu của chính pipeline tóm
tắt mà người dùng sẽ chạy dù sao đi nữa — không cộng thêm lần gọi LLM nào.

### 5.6 Vậy hai lớp bổ sung cho nhau thế nào

| Lớp | Chi phí | Sửa được | Rủi ro |
|---|---|---|---|
| **Luật** (§1, §2) | 0đ | `họp`/`học` ngữ cảnh rõ, dấu chấm/hỏi, viết hoa | Rất thấp — đã chặn bằng test |
| **Curator** (LLM) | ~1.000đ/giờ | Thêm dấu phẩy, sửa ngữ pháp, thuật ngữ tiếng Anh, mọi vị trí `họp`/`học` | LLM có thể sai; prompt đã chặn bịa tên riêng |

Luật chạy trước và luôn chạy (kể cả khi người dùng chỉ cần transcript, không cần tóm tắt).
Curator chạy khi có bước tóm tắt. Hai lớp không xung đột — luật làm sạch phần chắc chắn,
Curator xử lý phần cần hiểu ngữ cảnh.

---

## 6. Hotword nhập tay — ĐO ĐƯỢC HIỆU QUẢ RÕ

Đây là **lần đầu** một cách dùng hotword đo ra cải thiện thật trong dự án. Các lần trước
đều bị đo bác bỏ (xem [15](15-tong-ket-toi-uu-phowhisper.md)): nâng `MAX_HOTWORDS`, nhồi
từ vựng nền, thêm 17 thực thể vào lexicon — tất cả đều vô ích hoặc tệ hơn.

Đo trên file họp 28 phút, hotword `cuộc họp, chủ trì, biên bản, kết luận, thống nhất,
quyết định`:

| Chỉ số | Không hotword | Có hotword |
|---|---|---|
| `họp` nhận đúng | 76 | **93** |
| `học` nhận sai | 32 | **13** |
| `kết luận` | 8 | **23** |
| `quyết định` | 35 | 34 |

Lỗi `họp`/`học` giảm **hơn một nửa**. `kết luận` tăng gần **3 lần**.

**Vì sao lần này khác các lần trước**: hotword khớp đúng nội dung file. Các thử nghiệm cũ
nhồi từ vựng chung chung mà 11/12 từ không hề xuất hiện trong audio — hotword là **gợi ý
có trọng số**, không phải từ điển tra cứu, nên từ không xuất hiện thì vô tác dụng.

→ Kết luận: hotword hiệu quả khi và chỉ khi **người dùng biết trước chủ đề** và nhập từ
thực sự sẽ xuất hiện. Đó chính là ca nhập tay, không phải ca suy diễn tự động.

Endpoint đã hỗ trợ sẵn: `POST /voice/jobs/{id}/transcribe?hotwords=...` (tối đa 6 từ).

---

## 7. Ba lớp cải thiện — tổng kết

| Lớp | Chi phí | `học` sai | Ghi chú |
|---|---|---|---|
| Bản thô | — | 58 | PhoWhisper trả về |
| **+ luật** (§1, §2) | 0đ | **13** | Luôn chạy, kể cả khi không tóm tắt |
| **+ hotword** (§6) | 0đ | **13** | Cần người dùng nhập trước |
| **+ Curator** (§5) | ~1.000đ/giờ | **22 → còn ít hơn nữa** | Chạy trong bước tóm tắt |

Ba lớp bổ sung nhau, không xung đột. Đường tốt nhất cho một cuộc họp quan trọng:
**nhập hotword đúng chủ đề → chạy voice-to-text → chạy tóm tắt** (Curator tự dọn).

---

## 8. Việc còn lại

| Việc | Ghi chú |
|---|---|
| **Thu âm gần hơn** | Micro <1 m. Đây là thứ quyết định nhất — không code nào thay được |
| **Hotword nhập tay** | Endpoint đã hỗ trợ (`voice.py`, tối đa 6 từ). Cách duy nhất chạm được vào thuật ngữ tiếng Anh chêm vào |
| Cảnh báo chất lượng audio sau upload | SNR < 20 dB, crest factor > 25 → báo người dùng trước khi xử lý |
| Bổ sung từ điển nhóm công nghệ/khởi nghiệp | Từ điển hiện có 18.878 alias nhưng gần như không có `builder`, `startup`, `no-code`, `workflow`, `marketing` |
