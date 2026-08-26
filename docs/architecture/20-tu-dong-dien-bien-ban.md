# 20 — Tự động điền biên bản từ mẫu Word đời thật

> **KẾT LUẬN LỚN NHẤT: mẫu đời thật không có biến Jinja nào, nên phải nhận diện
> mục bằng NHÃN TIẾNG VIỆT chứ không bằng biến.** Trên mẫu thật
> `bienban.docx`: **0 → 13 trường**, quét hết **19 ms**, **0 lần gọi LLM**.
>
> Tài liệu này ghi ngắn gọn 6 vấn đề đã gặp và cách xử lý. Cần hướng dẫn dùng /
> sửa code chi tiết thì đọc [`docs/guide/tu-dong-dien-bien-ban.md`](../guide/tu-dong-dien-bien-ban.md).

---

## 1. Mẫu đời thật trả về 0 trường

**Vấn đề.** Luồng cũ chỉ hiểu mẫu đã có sẵn `{{ten_bien}}`. Mẫu phòng hành chính
phát chỉ có nhãn tiếng Việt và một hàng dấu chấm:

```
II. NỘI DUNG THẢO LUẬN
    1. Mục đích, chương trình và nội dung họp
       ………………………………………
```

`TemplateFieldParser.phan_tich()` trả `[]` → người dùng thấy "Đã nhận diện 0
trường", không có gì để điền.

**Giải pháp.** Thêm `MinutesSectionScanner` — quét nhãn + hàng chấm, hoàn toàn
tất định (regex, không LLM), rồi `template_jinja_converter` chèn biến Jinja vào
đúng vị trí đó để `docxtpl` render được như mẫu có biến sẵn.

**Vì sao không dùng LLM để dò mục.** Nhãn hành chính Việt Nam có cấu trúc cố
định; LLM đắt hơn, chậm hơn, và không tất định — cùng một mẫu có thể ra kết quả
khác nhau giữa hai lần upload. Nhánh LLM heuristic cũ vẫn giữ làm phương án dự
phòng cho mẫu lạ.

---

## 2. Mục lớn "nuốt" mục con

**Vấn đề.** Quét phẳng từ trên xuống thì `I. THÀNH PHẦN THAM DỰ:` chiếm luôn vai
trò, khiến `1. Các thành viên có mặt:` bị loại vì trùng; còn
`II. NỘI DUNG THẢO LUẬN` với tay qua đầu con nó để lấy hàng chấm của con.

**Giải pháp.** Đổi sang **quét hai lượt**: lượt 1 dựng cây theo cấp (số La Mã =
cấp 1, số Ả Rập = cấp 2, nhãn trần = cấp 3), lượt 2 mới gán vai. Kèm quy tắc:
cha chỉ nhường vai cho con khi **con có vai** *và* **cha không có ô điền riêng**;
tìm hàng chấm bị chặn trong phạm vi `nut.ket_thuc` nên không với qua được con.

---

## 3. Sai font và chữ bị giãn trong file xuất ra

Hai lỗi khác nhau, cùng nằm ở tầng OOXML.

| Triệu chứng | Nguyên nhân | Cách sửa |
|---|---|---|
| Chữ điền vào ra Calibri giữa văn bản Times New Roman | Run mới không có `w:rPr` → Word lấy font theme | Luôn tạo run RIÊNG cho placeholder, sao chép `rFonts`/`sz` từ run mẫu |
| Chữ điền vào bị in đậm ngoài ý muốn | Run mẫu mang `w:rStyle="Strong"` | Tách thẻ nhãn (`rStyle`, `b`, `i`…) khỏi thẻ font (`rFonts`, `sz`) |
| Danh sách người dự bị kéo giãn hết chiều ngang trang | Word **kéo giãn** dòng kết thúc bằng `<w:br/>` trong đoạn canh đều | `_bo_can_deu()` bỏ `w:jc="both"` cho các trường nhiều dòng |

---

## 4. Giá trị thời gian lệch một ô

**Vấn đề.** Ra `hồi 26 ngày 08 tháng 2026 năm ……` — sai hết.

**Nguyên nhân.** Tôi áp một quy tắc chung cho cả 5 đơn vị, trong khi tiếng Việt
đặt số **hai kiểu ngược nhau**:

- số **TRƯỚC** đơn vị: `8 giờ`, `30 phút`
- số **SAU** đơn vị: `ngày 26`, `tháng 8`, `năm 2026`

**Giải pháp.** Tách thành hai regex riêng (`_CHO_TRONG_TRUOC_DON_VI` /
`_CHO_TRONG_SAU_DON_VI`). Lần sửa đầu còn ăn mất dấu cách (`08tháng`) vì bắt cả
khoảng trắng — sửa lại thành chỉ bắt đúng cụm dấu chấm.

---

## 5. LLM bịa nội dung cho trường không có nguồn

**Vấn đề.** "Giữ chức vụ …", "tại trụ sở Công ty …" là thông tin **không nằm
trong cuộc họp**. Không chặn thì LLM tự bịa ra một chức vụ nghe hợp lý — nguy
hiểm vì biên bản là văn bản có hiệu lực pháp lý.

**Giải pháp.** Danh sách `KHONG_CO_NGUON` chặn cứng: các trường này **luôn để
người dùng nhập tay**, LLM không được đụng vào. Trên mẫu thật là 4/13 trường
(`ve_viec`, `thanh_vien_vang_mat`, `chuc_vu`, `ten_to_chuc`).

Riêng `y_kien_phat_bieu` (mục "Ý kiến phát biểu của từng thành viên") thì lấy
được, nhưng **chỉ qua `Citation`** — gom ý tóm tắt theo người nói dựa trên trích
dẫn về `transcript_segment`; không có trích dẫn thì trả `None` chứ không đoán.

> Đã có test giữ ranh giới này: bỏ `y_kien_phat_bieu` khỏi `KHONG_CO_NGUON` là
> `test_tom_tat_chung_khong_duoc_dien_y_kien_ca_nhan` đỏ ngay.

---

## 6. Xem trước và xuất file

**Vấn đề.** Người dùng không tin được kết quả nếu chưa nhìn thấy file thật; mà
bấm xuất hai lần liên tiếp thì hệ thống tải mẫu từ R2 + render + upload lại đúng
file cũ.

**Giải pháp.** Ba tab xem trước bù nhau, cộng một lớp đệm:

| Tab | Dựng bằng | Sửa được? |
|---|---|---|
| Sửa | Khối HTML từ backend | Có, sửa trực tiếp |
| Word | `docx-preview` render OOXML **trong trình duyệt** | Không, nhưng giống hệt file tải về |
| Bản in (PDF) | LibreOffice headless trên Modal | Không |

- **`docx-preview` chạy trong máy người dùng**, không dùng trình xem của
  Microsoft — trình đó phải TẢI FILE LÊN mới xem được, tức gửi trọn biên bản nội
  bộ ra ngoài.
- **Đệm theo vân tay nội dung**: băm `template_id` + chế độ nháp + giá trị từng
  trường; trùng dấu thì trả thẳng URL cũ. Chặn **trước** khi tải mẫu, vì phần đắt
  nhất là tải mẫu + render.
- **Tab đã mở thì giữ sống trong DOM** (ẩn bằng `hidden`) chứ không unmount —
  unmount xong quay lại là render lại từ đầu, riêng PDF còn đi một vòng Modal.

---

## 7. Số đo

| Việc | CPU thuần |
|---|---|
| Quét mẫu `bienban.docx` (13 trường) | **19 ms** |
| Render `.docx` bằng `docxtpl` | **76 ms** (~13 lần/giây/nhân) |
| Dựng bản xem trước | **13 ms** |
| Đổi sang PDF (LibreOffice, Modal) | 0,91 s, +225 MB RAM tạm |

Lưu ý: đo lần đầu ra 819 ms/lần nhưng **gồm cả tải mẫu từ R2 qua mạng**. Tách ra
thì CPU thật chỉ 76 ms — 91% thời gian là chờ mạng.

**Test:** 107 test ở 5 suite liên quan.

| Suite | Số test |
|---|---|
| `test_minutes_section_scanner` | 31 |
| `test_minutes_field_resolver` | 32 |
| `test_contract_fill_service` | 28 |
| `test_template_jinja_converter` | 11 |
| `test_document_exporter` | 5 |

---

## 8. Bẫy khi phát triển (đã mất thời gian vì nó)

1. **RQ worker KHÔNG tự nạp lại code.** Sửa xong phải khởi động lại worker, nếu
   không nó chạy code cũ mà không báo gì.
2. **`uvicorn --reload` hỏng ngầm trên Windows.** Có lần log ghi `Reloading...`
   rồi im, tiến trình con mồ côi vẫn giữ cổng 8000 và trả 200 bằng code cũ.
   Không dùng `--reload`.
3. **Quét mẫu chỉ chạy MỘT LẦN lúc upload.** Sửa scanner xong phải upload lại
   mẫu mới thấy tác dụng.
4. **Kiểm chứng qua hàng đợi thật**, đừng gọi thẳng hàm — gọi thẳng thì bỏ qua
   đúng chỗ hay hỏng.
5. **Đừng chạy `npm run build` khi dev server đang chạy.** Cả hai ghi vào
   `.next/`; bản build đè lên cache dev → `Cannot find module './778.js'`. Xoá
   `.next` rồi chạy lại là xong.
