# Tự động điền biên bản từ mẫu Word

> Cập nhật 2026-08-26. Đọc file này trước khi sửa `MinutesSectionScanner`,
> `MinutesFieldResolver`, `template_jinja_converter` hoặc màn HITL #2.
>
> Cần bản tóm tắt vấn đề/giải pháp (ngắn, có số đo) thì đọc
> [`docs/architecture/20-tu-dong-dien-bien-ban.md`](../architecture/20-tu-dong-dien-bien-ban.md).

Người dùng tải lên **mẫu biên bản `.docx` của chính họ** (mẫu tải trên mạng, mẫu phòng hành
chính phát), hệ thống nhận ra các mục rồi điền bằng dữ liệu cuộc họp đã trích xuất, người dùng
duyệt/sửa rồi xuất file.

---

## 1. Vấn đề gốc: mẫu đời thật không có biến Jinja nào

Luồng cũ chỉ hiểu mẫu có sẵn `{{ten_bien}}`. Mẫu đời thật thì chỉ có **nhãn tiếng Việt và một
hàng dấu chấm**:

```
II. NỘI DUNG THẢO LUẬN
    1. Mục đích, chương trình và nội dung họp
       ………………………………………
```

Với mẫu đó `TemplateFieldParser.phan_tich()` trả `[]`, người dùng upload xong thấy **"Đã nhận
diện 0 trường"** — không có gì để điền.

Nhánh heuristic cũ (`PlaceholderScanner` + LLM đặt tên) bị khoá sau cờ
`enable_heuristic_template_parse=False`, và khi bật thì đo được ba lớp lỗi: tên biến đổi giữa
hai lần parse (mất dữ liệu HITL đã sửa), `is_placeholder` loại nhầm mục dài, `vai_goi_y` gán
sai vai.

## 2. Cách giải: hỏi câu khác

```
luồng cũ hỏi   "chỗ nào có dấu chấm để điền?"   -> phải ĐOÁN chỗ đó tên là gì
luồng này hỏi  "mẫu này có những MỤC gì?"       -> nhãn mục CHÍNH LÀ tên
```

Nhãn mục tiếng Việt ("Nội dung cuộc họp", "Thành phần tham dự", "Kết luận cuộc họp") vốn đã nằm
sẵn trong `_VAI_THEO_KEY` của `minutes_field_resolver.py`, nên khớp được **tất định, 0 lần gọi
LLM**. Dấu `……` trở thành không bắt buộc: mục để trống hoàn toàn vẫn nhận ra được vì nhãn còn.

Vì tất định nên nhánh này **không khoá sau cờ cấu hình** — nó không có khả năng bịa, thứ mà
`enable_heuristic_template_parse` sinh ra để đề phòng.

### Thứ tự ba nhánh trong `TemplateFieldParser.phan_tich()`

| Thứ tự | Nhánh | Khi nào chạy |
|---|---|---|
| 1 | Jinja (`docxtpl`) | mẫu có sẵn `{{ten_bien}}` |
| 2 | **Quét mục theo nhãn** (`MinutesSectionScanner`) | mẫu biên bản đời thật — **mặc định bật** |
| 3 | Heuristic + LLM | chỉ khi `enable_heuristic_template_parse=True` |

---

## 3. `MinutesSectionScanner` — quét hai lượt

`src/services/minutes_section_scanner.py`

### Lượt 1 — dựng CÂY mục

Cấp đọc thẳng từ kiểu đánh số người soạn mẫu đã gõ, **không cấu hình gì**:

| Ký hiệu | Cấp |
|---|---|
| `I.` `II.` (La Mã) | 1 |
| `1.` `2.` (Ả Rập) | 2 |
| `Quyết định:` (nhãn trần) | 3 |

### Lượt 2 — mục cha CHIA PHẦN cho mục con

Biên bản hành chính VN lồng hai cấp, cấp ngoài thường là **cái hộp** chứ không phải chỗ điền:

```
II. NỘI DUNG THẢO LUẬN                          [NHƯỜNG CHO CON]
    1. Mục đích, chương trình và nội dung họp    -> muc_dich
    2. Các vấn đề được thảo luận                 -> noi_dung_thao_luan
    3. Ý kiến phát biểu của từng thành viên      -> y_kien_phat_bieu
    5. Các quyết định đã được thông qua         [NHƯỜNG CHO CON]
        Quyết định:                              -> quyet_dinh
```

**Quét phẳng (bản đầu) đo được hai lỗi** trên mẫu "biên bản họp hội đồng":
- `I. THÀNH PHẦN THAM DỰ:` chiếm mất vai, khiến `1. Các thành viên có mặt:` bị loại vì "trùng
  vai" — hàng chấm dưới nó trống trơn;
- `II. NỘI DUNG THẢO LUẬN` với qua đầu mục con để cướp hàng chấm của con, làm toàn bộ nội dung
  thảo luận đổ vào ô "Mục đích cuộc họp".

### Ba luật chặn — mỗi luật vá một hồi quy thật

1. **Cha chỉ nhường khi con thật sự nhận ra vai.** Mẫu "biên bản chung" có `I. Thành phần tham
   dự:` với ba con `Chủ trì`/`Thư ký`/`Thành phần khác` — không con nào có vai. Nhường ở đây là
   mất trắng danh sách người dự.
2. **Cha có hàng chấm NGAY DƯỚI nó thì nó LÀ chỗ điền**, không phải cái hộp. Người soạn mẫu
   chừa sẵn chỗ trống dưới nhãn tức là nhãn đó dùng để điền.
3. **Mỗi mục chỉ tìm hàng chấm trong PHẠM VI của chính nó** (`ket_thuc` = mục kế tiếp cùng cấp
   hoặc cao hơn), không phải trong một khoảng cách cố định. Nhờ vậy cha lấy được hàng chấm nằm
   dưới con của mình mà không bao giờ với sang mục khác.

### Bốn hình dạng chỗ điền

| Hình dạng trong mẫu | Kiểu | Ghi vào đâu |
|---|---|---|
| `II. Nội dung cuộc họp:` + dòng kế toàn dấu chấm | `duoi` | đè dòng kế |
| `Ngày họp: …………` | `sau_nhan` | thay phần sau `:` |
| `CÔNG TY …………` (không có dấu hai chấm) | `sau_nhan` | thay đúng cụm dấu chấm |
| `I. Thành phần tham dự:` không có chỗ chấm nào | `noi_tiep` | nối vào cuối dòng nhãn |

### Mốc thời gian nằm GIỮA CÂU

Câu mở đầu chuẩn của mọi biên bản hành chính VN không phải là "mục", nên bộ quét theo nhãn
không thấy. Xử lý riêng, và **vị trí con số khác nhau theo từng đơn vị**:

```
"8 giờ 30 phút"             -> số đứng TRƯỚC chữ    ("…… giờ")
"ngày 26 tháng 8 năm 2026"  -> số đứng SAU   chữ    ("ngày ……")
```

Áp một luật cho cả năm đơn vị thì **mọi giá trị lệch đúng một ô** — đo được:
`hồi 26 ngày 08 tháng 2026 năm ……`.

Bắt thêm ca mẫu **bỏ hẳn chữ "giờ"** (`vào hồi ……. ngày ……`) qua chữ `hồi`/`lúc` đứng trước.
**Chỉ điền mốc đầu tiên**: câu kết `Cuộc họp kết thúc vào lúc …… giờ ……` mang giờ khác, điền
giờ bắt đầu vào đó là sai sự thật.

---

## 4. Trường có vai vs trường nhập tay

`MucNhanDien.vai is None` nghĩa là **nhận ra chỗ điền nhưng hệ thống không có dữ liệu**.

| Nhãn | Trường | Vì sao |
|---|---|---|
| `Giữ chức vụ:` | `chuc_vu` | nhập tay — hồ sơ chưa có trường này |
| `Tại ……` | `dia_diem` | nhập tay |
| `CÔNG TY ……` | `ten_to_chuc` | nhập tay |
| `V/v:` | `ve_viec` | nhập tay |
| `2. Các thành viên vắng mặt` | `thanh_vien_vang_mat` | hệ thống chỉ biết ai **có** nói; suy ra người vắng là bịa |

Không nhận diện thì màn HITL **không hiện ô nào** để người dùng gõ — mục đó vĩnh viễn trống.

Tất cả nằm trong `KHONG_CO_NGUON` (`field_mapper.py`) nên **LLM không được phép đoán**. Để nó
đoán thì nó bịa ra tên với địa chỉ nghe rất thật.

> **Lưu ý:** bảng `organizations` **chưa tồn tại** — `src/db/models/organization.py` có model
> nhưng chưa được export ở `__init__.py` và không migration nào tạo bảng. Vì thế `ten_to_chuc`
> là nhập tay chứ không lấy từ hồ sơ. Muốn lưu vĩnh viễn (gõ một lần dùng cho mọi biên bản) thì
> cần thêm cột vào `users`/`user_profiles` — một migration riêng.

---

## 5. Vai `y_kien_phat_bieu` — gom theo NGƯỜI

Đường nối duy nhất từ một ý tóm tắt về lại người nói ra nó:

```
SummaryItem --Citation(claim_type=summary_item)--> TranscriptSegment.speaker_*
```

`SummaryItem` và `Fact` đều **không có cột người nói**. Thiếu `trich_dan` là không suy ra được
-> trả `None`, để trống cho thư ký, **tuyệt đối không đoán**.

Khác `noi_dung_thao_luan` ở **trục gom**: mục kia gom theo *chủ đề* ("đã bàn những gì"), mục
này gom theo *người* ("ai nói gì").

- Người sắp theo **lượt nói đầu tiên** (biên bản đọc theo diễn biến, không theo bảng chữ cái).
- Một ý có trích dẫn từ nhiều người -> tính cho **người nói sớm nhất**. Chia đều sẽ nhân bản
  cùng một câu dưới nhiều tên, đọc như thể mọi người phát biểu y hệt nhau.

> `y_kien_phat_bieu` **vẫn nằm trong `KHONG_CO_NGUON`** dù đã có nguồn. Không mâu thuẫn: đường
> biên bản đi qua alias `_VAI_THEO_KEY`, mà `vai_cua_template_field` khớp alias **trước** khi
> ngó tới tập đó. Đường còn lại (hợp đồng, hoặc biên bản không nạp được trích dẫn) rơi xuống
> `FieldMapper`, và ở đó LLM sẽ nhét một câu tóm tắt CHUNG vào ô "ý kiến của từng người" — ca
> hồi quy `test_tom_tat_chung_khong_duoc_dien_y_kien_ca_nhan`. Gỡ khỏi đó là mở lại lỗ.

---

## 6. Ghi ngược vào file `.docx`

`src/services/template_jinja_converter.py`

Nhận ra mục mà không ghi được biến vào file thì **giá trị điền xong bị vứt im lặng**.
`chuyen_sang_jinja_theo_vi_tri()` thay đúng cụm dấu chấm bằng `{{field_key}}` rồi lưu ra một
object key RIÊNG trên R2 (`.jinja.docx`), giữ nguyên bản gốc.

### Hai lỗi định dạng đã vá (2026-08-26)

**Font sai.** Giá trị điền vào thừa hưởng định dạng của run nó tình cờ ghi đè lên — hên xui:

| Chỗ | Run gốc | Hậu quả |
|---|---|---|
| hàng chấm trần | không khai báo `rPr` | rơi về font theme (**Calibri**) giữa văn bản Times |
| dòng tiêu đề | `rStyle=Strong` | cả danh sách người dự **in đậm như tiêu đề** |

Sửa: biến luôn được đặt vào **một run RIÊNG**, giữ `rFonts`/`sz` (bù từ style của paragraph nếu
run gốc không khai báo), bỏ `rStyle`/`b`/`i`/`color` khi chỗ điền nằm chung run với nhãn.

**Chữ bị kéo giãn.** Word **kéo giãn mọi dòng kết thúc bằng `<w:br/>`** khi đoạn căn đều
(`w:jc="both"`) — khác hẳn dòng cuối đoạn. `DocumentExporter` bọc trường `list` bằng
`docxtpl.Listing`, tức mỗi dòng đều kết thúc bằng `<w:br/>`, nên `- SPEAKER_00` 12 ký tự bị dàn
kín 16cm. Sửa: đoạn nào nhận giá trị nhiều dòng thì bỏ căn đều, các đoạn khác giữ nguyên.

---

## 7. Màn duyệt (HITL #2) — hai cột

`frontend/components/contracts/FilledDocumentReview.tsx`

```
┌── cột trái ────────────┬── cột phải ──────────────────┐
│ danh sách trường        │ [Sửa trực tiếp] [Bản Word]  │
│ (label + ô nhập)        │  bản nháp sống / .docx thật │
└─────────────────────────┴──────────────────────────────┘
```

| Tab | Component | Đặc điểm |
|---|---|---|
| **Sửa trực tiếp** | `MinutesPreview` | dựng lại từ bố cục mẫu, ô vàng gõ được, cập nhật tức thì |
| **Bản Word thật** | `WordPreview` | `docx-preview` render OOXML thật, **chỉ đọc** |

**Bố cục do backend đọc thẳng từ file mẫu** (`GET /contracts/fill/{id}/preview`), FE chỉ render
lại. Không tự dựng bố cục ở FE: mẫu là file của người dùng, mỗi mẫu một kiểu, bản dựng lại nào
cũng sẽ lệch với file xuất ra — mà lệch ở màn duyệt nghĩa là người dùng ký một đằng, sếp nhận
một nẻo.

**Nguồn giá trị**: `blocks` chỉ dùng cho BỐ CỤC, giá trị từng ô luôn đọc từ `filled.fields`.
Nhờ vậy sửa ở cột trái hay sửa trên văn bản đều hiện ngay ở cả hai chỗ, không phải tải lại.

### Vì sao không dùng trình xem của Microsoft

`view.officeapps.live.com` phải **tải file lên máy chủ Microsoft** mới xem được — mỗi lần liếc
bản nháp là gửi trọn biên bản nội bộ ra ngoài. Với văn bản có hiệu lực pháp lý thì cái giá đó
không đáng, trong khi `docx-preview` chạy hoàn toàn trong máy người dùng.

### Hai lỗi "không tắt được bản nháp" đã vá

1. **Trường trống không xác nhận được.** Nút "Xác nhận" chỉ hiện khi `value !== null`, backend
   lại chặn `min_length=1`. Trường hệ thống không tìm ra dữ liệu thì **không có đường nào** để
   hết `needs_review` -> nút "Xuất .docx" vĩnh viễn xám -> chỉ còn "Xuất bản nháp".
   Cuộc họp không ra quyết định nào thì mục "Các quyết định" **trống là đúng** — đó là một xác
   nhận hợp lệ. Giờ có nút **"Xác nhận để trống"**.
   Phân biệt rõ: `null` = hệ thống không tìm thấy · `""` = người dùng đã xem và chốt để trống.
2. **Xuất một lần là mất nút xuất.** Footer thay hẳn nút xuất bằng link tải. Giờ giữ cả hai.

---

## 8. Xem bản in PDF (tuỳ chọn)

`src/services/docx_to_pdf.py` — ba nhánh, ưu tiên theo thứ tự:

| Nhánh | Dùng ở đâu |
|---|---|
| Modal (`p034-libreoffice`) | production — Render không phải gánh RAM |
| LibreOffice cục bộ (`soffice`) | máy Linux/dev có cài |
| Word COM (`win32com`) | **chỉ máy dev Windows** — Microsoft không hỗ trợ tự động hoá Office phía máy chủ |

Không nhánh nào chạy được -> trả `None`, giao diện tự lùi về tab "Bản Word".

### Số đo LibreOffice trong `python:3.11-slim` (2026-08-26)

```
image      134 MB -> 561 MB   (+427 MB)
RAM đỉnh   225 MB / lần chuyển
thời gian  0,91 giây / file
Java       KHÔNG cần
```

**`fonts-liberation` là bắt buộc**, không phải tuỳ chọn: mẫu dùng Times New Roman (font
Microsoft, Linux không có), Liberation Serif khớp **metric** với nó nên bố cục không xê dịch.
Thiếu gói này LibreOffice thay bằng font bất kỳ và trang vỡ dòng. Đã kiểm:
`fc-match "Times New Roman"` -> `Liberation Serif`, tiếng Việt ra đủ dấu.

**Đừng nhét vào image Render free tier**: 512 MB RAM, web + RQ worker chạy chung một tiến trình
(`RUN_WORKER_IN_PROCESS=true`). Cộng 225 MB là sát trần — dự án đã dính OOM ở đó.

Deploy Modal: `modal deploy src/modal/modal_libreoffice.py` rồi đặt `PDF_BACKEND=modal`.

---

## 9. Bẫy khi phát triển — ĐỌC KỸ

### Sửa `src/` xong PHẢI khởi động lại backend VÀ worker

Hai lần mất thời gian nhất trong quá trình làm đều là chuyện này, không phải lỗi code:

1. **RQ worker không bao giờ tự nạp lại code.** `parse_template_job` chạy trong worker — tiến
   trình riêng. Sửa parser xong mà không restart worker thì upload mẫu vẫn ra kết quả cũ.
   Máy dev còn có thể có **nhiều worker cùng chạy** (tồn từ phiên trước) — kiểm bằng:
   ```powershell
   Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Select ProcessId,CommandLine
   ```
2. **`uvicorn --reload` hỏng lặng lẽ trên Windows.** Đã gặp: log ghi `Reloading...` nhưng
   **không có** `Application startup complete` theo sau, trong khi request vẫn được phục vụ
   200 OK — tiến trình **cũ** giữ cổng và trả lời bằng code cũ. Tiến trình cha chết để lại con
   mồ côi, `taskkill` vào PID mà `netstat` báo thì "not found" vì đó là PID của cha.
   ```powershell
   Get-NetTCPConnection -LocalPort 8000 -State Listen | Select OwningProcess
   ```
   **Khuyến nghị: không dùng `--reload`, restart tay.**

### Kiểm bằng hàng đợi thật, không phải gọi hàm trực tiếp

Gọi `TemplateFieldParser().phan_tich()` trong script chỉ chứng minh code đúng, **không** chứng
minh worker đang chạy code đó. Đẩy một job thật qua RQ rồi đọc `template_fields` trong DB mới
là bằng chứng.

### Parse chỉ chạy MỘT LẦN lúc upload

Sửa parser xong, mẫu cũ trong DB **vẫn giữ bản parse hỏng** và bản `.jinja.docx` cũ trên R2.
Phải **upload lại mẫu** mới thấy kết quả mới.

### Đừng nuốt lỗi im lặng ở FE

Chỗ bắt lỗi tải bản xem trước từng `catch {}` rồi set `null` — API hỏng thì khung bên phải chỉ
đơn giản biến mất, không manh mối gì. Giờ hiện một dòng cảnh báo kèm lý do, vẫn không chặn việc
duyệt/xuất.

---

## 10. Chạy tại máy

```bash
docker compose up -d redis                 # Redis là thứ DUY NHẤT cần Docker
.venv/Scripts/python.exe -m uvicorn src.main:app --host 0.0.0.0 --port 8000
.venv/Scripts/python.exe scripts/rq_worker.py
cd frontend && npm run dev
```

Đường đi demo:

1. Dashboard -> **Tóm tắt file** -> tải MP3 lên
2. Bật công tắc **"Xuất biên bản/hợp đồng từ mẫu"** (không bật thì khối ở bước 5 không hiện)
3. **Chuyển thành văn bản** -> chờ STT
4. **Tóm tắt bằng AI** -> chờ xong (chưa tóm tắt thì chưa có fact nào để điền)
5. Khối **"Tạo tài liệu từ mẫu"** -> chọn file `.docx`
6. Chờ "Đang phân tích mẫu..." -> hiện **"Đã nhận diện N trường"**
7. **Điền tự động bằng AI** -> màn duyệt hai cột -> sửa -> **Xuất .docx**

---

## 11. File liên quan

| File | Vai trò |
|---|---|
| `src/services/minutes_section_scanner.py` | quét mục theo nhãn (2 lượt, cây mục) |
| `src/services/minutes_field_resolver.py` | `_VAI_THEO_KEY`, `FieldRole`, điền từng vai |
| `src/agents/nodes/template_parser.py` | ba nhánh nhận diện trường |
| `src/services/template_jinja_converter.py` | ghi `{{key}}` ngược vào `.docx`, giữ định dạng |
| `src/services/contract_fill_service.py` | điền, HITL, xem trước, xuất file |
| `src/services/docx_to_pdf.py` | `.docx` -> PDF (3 nhánh) |
| `src/modal/modal_libreoffice.py` | LibreOffice trên Modal |
| `frontend/components/contracts/FilledDocumentReview.tsx` | màn duyệt 2 cột |
| `frontend/components/contracts/MinutesPreview.tsx` | bản nháp sống, sửa trực tiếp |
| `frontend/components/contracts/WordPreview.tsx` | render `.docx` thật |
| `tests/test_services/test_minutes_section_scanner.py` | 31 test cho bộ quét |
| `tests/test_services/test_minutes_field_resolver.py` | 32 test cho resolver |
