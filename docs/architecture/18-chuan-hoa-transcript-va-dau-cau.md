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

## 5. Việc còn lại

| Việc | Ghi chú |
|---|---|
| **Thu âm gần hơn** | Micro <1 m. Đây là thứ quyết định nhất — không code nào thay được |
| **Hotword nhập tay** | Endpoint đã hỗ trợ (`voice.py`, tối đa 6 từ). Cách duy nhất chạm được vào thuật ngữ tiếng Anh chêm vào |
| Cảnh báo chất lượng audio sau upload | SNR < 20 dB, crest factor > 25 → báo người dùng trước khi xử lý |
| Bổ sung từ điển nhóm công nghệ/khởi nghiệp | Từ điển hiện có 18.878 alias nhưng gần như không có `builder`, `startup`, `no-code`, `workflow`, `marketing` |
