# CODEX_PLAN_FILL_V2.md — Kiến trúc điền tài liệu: Precision + Recall

> Architecture Review 2026-08-19. Mọi khẳng định dưới đây **đọc từ code thật**, đã đối chiếu
> từng dòng. Chỗ nào tôi đo được thì ghi số; chỗ nào chưa đo thì nói rõ là chưa đo.

---

## A. Hiện trạng — luồng thật, tên file/hàm chính xác

```
POST /contracts/templates  (contracts.py:45)
  └─ file_data = await file.read()                       # bytes, không phải stream
  └─ ContractTemplateService.tao_moi                     # contract_template_service.py:55
       └─ _kiem_tra_file                                 # :192  CHỈ kiểm đuôi + size
       └─ storage.upload_file(BytesIO(file_data))
       └─ enqueue parse_template_job

parse_template_job                                       # contract_template_service.py:~230
  └─ storage.download_file() -> bytes
  └─ TemplateFieldParser.phan_tich                       # template_parser.py
       ├─ _lay_bien_jinja (docxtpl)  -> detected_by='jinja'
       └─ PlaceholderScanner.quet    -> detected_by='heuristic'  (sau cờ config)
            └─ _suy_ten_tu_hit -> LLM đặt tên + vai_goi_y
       └─ ghi template_fields(field_key, label, field_type, detected_by, vai_goi_y)

POST /contracts/fill -> fill_document_job                # contract_fill_service.py:510
  ├─ nạp facts (needs_review=False), segments, summary_items
  ├─ NẾU document_type == MINUTES:
  │    _dien_bang_minutes_resolver                       # :~500
  │      └─ MinutesFieldResolver.giai_quyet              # minutes_field_resolver.py:~200
  │           ├─ vai_cua_template_field(field)           # :161
  │           │    ├─ vai_cua_field_key   (dict tất định, THẮNG)
  │           │    └─ vai_goi_y_hop_le    (LLM, tập đóng VAI_HOP_LE)
  │           ├─ có vai -> _dien_theo_vai (if/elif 9 nhánh)
  │           └─ không vai -> con_lai
  └─ con_lai -> FieldMapper.dien_cac_truong              # field_mapper.py:~185
  └─ _ghi_ket_qua_dien -> filled_document_fields
```

**Model liên quan (cột thật):**
- `template_fields`: `id, template_id, field_key, label, field_type, detected_by, vai_goi_y, order_index`
- `filled_document_fields`: `id, filled_document_id, template_field_id, value, confidence, needs_review, edited_by_user, source_fact_id`
- `facts`: `id, type, content, owner_user_id, due_date, confidence, needs_review, review_fields, source_type, source_id, conversation_id, embedding, tsv, created_at`

**Tập vai hiện có (`VAI_HOP_LE`, minutes_field_resolver.py:110) — 9 vai:**
`tieu_de, ngay_hop, thoi_luong, nguoi_tham_du, quyet_dinh, viec_can_lam, van_de_ton_dong, noi_dung_thao_luan, muc_dich`

### A.1 Ba giả định của Tech Lead — **xác nhận cả ba ĐÚNG**

| Giả định | Kết quả | Bằng chứng |
|---|---|---|
| 1 lần gọi LLM, toàn bộ fields + toàn bộ facts | ✅ đúng | `field_mapper.py:203-209` — một `ainvoke_ket_qua` duy nhất |
| Transcript **không** vào prompt | ✅ đúng | `_MAP_PROMPT` chỉ có `{danh_sach_truong}` + `{danh_sach_fact}` |
| `confidence` = LLM tự chấm | ✅ đúng | `:265` `confidence=tot_nhat.plausibility` |

---

## B. Nguyên nhân gốc — cụ thể, không nói chung chung

### B0 — ĐO TRÊN DỮ LIỆU THẬT 2026-08-19: Problem A **đang xảy ra**, và qua đường KHÁC với dự đoán

Truy vấn `filled_document_fields` thật (loại bỏ dòng người dùng đã sửa tay):

```
Trường MÁY điền, không có fact_ref — giá trị thật:
  [AUTO_FILL] conf=1.0  ngay_hop            = '17/08/2026'      <- đúng
  [AUTO_FILL] conf=1.0  noi_dung_cuoc_hop   = '- Nâng cấp máy chủ: ...'  <- đúng
  [REVIEW   ] conf=1.0  gio                 = '16/08/2026'      <- 🔴 NGÀY trong ô GIỜ
  [REVIEW   ] conf=1.0  ngay                = '16/08/2026'
  [REVIEW   ] conf=1.0  thang               = '16/08/2026'      <- 🔴 cả ngày vào ô THÁNG
  [REVIEW   ] conf=1.0  nam                 = '16/08/2026'      <- 🔴 cả ngày vào ô NĂM
  [REVIEW   ] conf=1.0  ngay_cap            = '16/08/2026'      <- 🔴 NGÀY CẤP = ngày họp
  [REVIEW   ] conf=1.0  thang_cap           = '16/08/2026'      <- 🔴
  [REVIEW   ] conf=1.0  thanh_vien_co_mat   = '- SPEAKER_00\n- SPEAKER_01'
  [REVIEW   ] conf=1.0  thanh_vien_vang_mat = '- SPEAKER_00\n- SPEAKER_01'  <- 🔴 CÓ MẶT == VẮNG MẶT
  [REVIEW   ] conf=1.0  van_de_thao_luan    = '- Hệ thống agent team: ...'
  [REVIEW   ] conf=1.0  y_kien_phat_bieu    = '- Hệ thống agent team: ...'  <- 🔴 trùng hệt ô trên
```

**Đây không phải giả định — đây là dữ liệu production.** Ba lớp lỗi cùng lúc: ngày họp đổ
vào giờ/tháng/năm/ngày cấp; danh sách có mặt **y hệt** danh sách vắng mặt; tóm tắt chung sao
chép vào ô ý kiến cá nhân.

🔴 **PHÁT HIỆN LẬT NGƯỢC GIẢ ĐỊNH CỦA CHÍNH KẾ HOẠCH NÀY:** tra vai của các key đó:

```
gio, ngay, thang, nam, ngay_cap, thang_cap, thanh_vien_vang_mat  ->  vai = None
```

Chúng **không có vai** ⇒ **không** đi qua `MinutesFieldResolver`, mà đi qua **`FieldMapper`**.

⇒ Giả thuyết B1 bên dưới (LLM gán sai `vai_goi_y` rồi resolver điền bừa) **không phải** nguyên
nhân của lỗi đang quan sát được. Nguyên nhân thật:

> **Cổng verbatim về bản chất KHÔNG THỂ chặn lớp lỗi này.** Nó xác minh *"giá trị này có tồn
> tại trong bằng chứng không?"* — nó **không** xác minh *"giá trị này có thuộc về ĐÚNG trường
> này không?"*. Ngày `16/08/2026` được nói thật trong cuộc họp, nên nó qua verbatim **và** qua
> hàng rào số cho **mọi** ô có hình dạng ngày: `gio`, `thang`, `nam`, `ngay_cap`.

**Hệ quả bắt buộc cho H5:** rào chắn phải đặt ở **`FieldMapper`**, không phải ở tầng phân loại
vai. Thiết kế `CHI_TU_BANG_CHUNG` như bản trước (một tập vai *nằm ngoài* `VAI_HOP_LE`) **không
làm được gì cả** — các key đó vốn đã không có vai. Xem H5 đã viết lại.

### B1 — False Positive (thứ cấp): **`vai_goi_y` chỉ kiểm TẬP HỢP, không kiểm NGHĨA**

`vai_goi_y_hop_le` (`:154`) chỉ làm `vai in VAI_HOP_LE`. Nghĩa là nếu LLM phân loại
**"Ngày cấp" → `ngay_hop`**, Python **nhận**, vì `ngay_hop` đúng là vai hợp lệ.

⇒ `_dien_theo_vai` sẽ điền `meeting.started_at` vào ô "Ngày cấp". Đây **chính xác** là ca
Problem A của Tech Lead, và nó là lỗ hổng **mới**, do TASK-010 mở ra. Trước TASK-010 thì
"Ngày cấp" rơi xuống FieldMapper (an toàn hơn vì có cổng verbatim).

🔴 Đây là rủi ro nghiêm trọng nhất trong toàn bộ review này: một cổng an toàn trông như đang
kiểm tra, nhưng chỉ kiểm cú pháp chứ không kiểm ngữ nghĩa.

### B2 — False Positive: `fact_ref` **không hề được dùng để xác minh**

`field_mapper.py:219`:
```python
kho_chuan = self._chuan_hoa_kho(self._gom_van_ban_doi_chieu(segments, facts))
```
Kho đối chiếu là **một rổ chung** gồm *toàn bộ* segments + *toàn bộ* facts. Sau đó
`_khop_kho_chuan(bang_chung, kho_chuan)` (`:246`) tìm trong rổ đó.

`c.fact_ref` chỉ được dùng ở `:252` để tra `source_fact_id` **hiển thị**, **không** để xác
minh. ⇒ Giả thuyết §12 của Tech Lead **đúng nguyên văn**: LLM khai `FACT_3`, câu trích thật ra
nằm ở `FACT_17`, hệ thống vẫn **PASS** và ghi `source_fact_id = FACT_3` — tức **citation sai**
được lưu vào DB như thật.

### B3 — False Positive: `confidence` là điểm LLM tự chấm

`:265-266`: `confidence=tot_nhat.plausibility`, `needs_review=plausibility < nguong`.
LLM tự cho 0.97 ⇒ qua ngưỡng ⇒ `needs_review=False` ⇒ **auto-fill**. Không có tín hiệu độc
lập nào tham gia quyết định.

### B4 — False Negative: **phần lớn ĐÃ ĐƯỢC SỬA ở TASK-010** — đừng làm lại

Ca "Mục đích, chương trình và nội dung họp" mà Tech Lead nêu: `_VAI_THEO_KEY` **đã có**
`muc_dich_chuong_trinh → muc_dich` (`:104`), và `_dien_theo_vai` **đã có** nhánh
`muc_dich → overview` (`:247`). Tương tự `noi_dung_thao_luan → summary_items`.

⇒ **Problem B về cơ bản đã xong.** Phần còn lại của B chỉ là các vai chưa tồn tại
(`vote_count`, `absentees`) — và những vai đó thiếu **nguồn dữ liệu**, không thiếu kiến trúc.

**Kết luận B:** trọng tâm V1 phải là **PRECISION** (B1, B2, B3), **không** phải recall.

---

## C. Phê bình kiến trúc đề xuất

### C1 — `FieldRole`: **GIỮ, nhưng nó đã tồn tại. Nâng cấp, đừng dựng song song.**

`VAI_HOP_LE` + `vai_goi_y_hop_le` + `vai_cua_template_field` **chính là** thang ưu tiên §6:
(1) map Python tất định → (2) gợi ý LLM đã kiểm tập đóng → (3) `None`.

🔴 **Dựng một `FieldRole` enum mới song song với `vai` strings sẽ tạo hai nguồn sự thật.**
`template_fields.vai_goi_y` đang lưu **chuỗi**; đổi sang enum phải giữ **nguyên giá trị chuỗi**
để không cần migration và không hỏng dữ liệu cũ.

**Đề xuất:** `class FieldRole(str, Enum)` với `value` **trùng y hệt** chuỗi hiện có
(`MEETING_DATE = "ngay_hop"`…). Đổi kiểu, không đổi dữ liệu.

### C2 — `SourcePolicy`: **GIỮ Ý TƯỞNG, nhưng phần lớn đã ngầm có**

`_dien_theo_vai` **đã là** một source policy: mỗi vai đọc đúng một nguồn, không tìm lung tung.
Thứ **thiếu** không phải bảng policy, mà là **danh sách vai bị CẤM suy diễn**.

⇒ V1 cần đúng **một** cấu trúc mới: tập vai `CHI_TU_BANG_CHUNG` (explicit-evidence-only).
Không cần class `SourcePolicy`, không cần registry.

### C3 — Resolver ABC + registry 6 lớp: **BỎ ở V1 — đây là over-engineering**

Tech Lead tự đặt tiêu chí "không tạo abstraction cho đẹp pattern". Áp tiêu chí đó vào chính
đề xuất này: `_dien_theo_vai` hiện có **9 nhánh if/elif**, mỗi nhánh 1-2 dòng, đọc hết trong
30 giây. Tách thành 6 class + ABC + registry **không giải quyết B1/B2/B3** — ba lỗi thật đều
nằm ở *xác minh* và *quyết định*, không nằm ở *điều phối*.

**Thoả hiệp đủ Open/Closed ở quy mô này:** đổi if/elif thành `dict[FieldRole, Callable]`.
Thêm vai mới = thêm 1 dòng dict + 1 method. Đạt mục tiêu "không sửa hàm 300 dòng" mà không
thêm tầng trừu tượng nào.

> Xem lại quyết định này khi số vai > 20 **hoặc** khi một vai cần > 1 nguồn có thứ tự ưu tiên.

### C4 — `FillCandidate` 8 trường: **THU GỌN**

`FilledFieldResult` đã có `field_key, value, confidence, needs_review, source_fact_id,
candidates`. V1 chỉ cần thêm **2 trường runtime**: `evidence_strength`, `reason_code`.
Không cần value object mới, không cần cột DB mới.

### C5 — 3 trạng thái `AUTO_FILL / REVIEW / EMPTY`: **GIỮ — và KHÔNG CẦN MIGRATION**

Hệ thống **đã biểu diễn được** 3 trạng thái bằng dữ liệu đang có:

| Trạng thái | Biểu diễn hiện tại |
|---|---|
| `AUTO_FILL` | `value is not None` + `needs_review=False` |
| `REVIEW` | `value is not None` + `needs_review=True` |
| `EMPTY` | `value is None` (+ `needs_review=True`) |

⇒ **Không thêm cột `fill_decision`.** Thêm enum trạng thái mới sẽ tạo trạng thái trùng với
`needs_review` — đúng thứ §16 dặn tránh. Enum `FillDecision` chỉ nên tồn tại **trong RAM** như
một cách đọc, và có hàm thuần chuyển đổi hai chiều.

### C6 — `EvidenceStrength`: **GIỮ, runtime thuần, 4 mức đúng như đề xuất**

Đây là mảnh còn thiếu thật sự và nó chữa trực tiếp B2.

---

## D. V1 tối thiểu

### V1 LÀM

1. **`FieldRole(str, Enum)`** — giá trị chuỗi trùng hệt `vai` hiện có. Không migration.
2. **`CHI_TU_BANG_CHUNG` — VIẾT LẠI sau phép đo B0. Đây là rào chắn Python thật, đặt trong
   `FieldMapper`, không phải ở tầng phân loại vai.**

   ```python
   # minutes_field_resolver.py — cùng chỗ với VAI_HOP_LE, một nguồn sự thật
   CHI_TU_BANG_CHUNG: frozenset[str] = frozenset({
       "ngay_cap", "thang_cap", "nam_cap", "ngay_ky", "ngay_hieu_luc",
       "ma_so_thue", "so_giay_phep", "so_cmnd", "so_can_cuoc", "so_tai_khoan",
       "dia_chi", "so_phieu_tan_thanh", "so_phieu_khong_tan_thanh",
       "so_phieu_trang", "thanh_vien_vang_mat",
   })

   def can_bang_chung_chat(field_key: str) -> bool:
       return chuan_hoa_field_key(field_key) in CHI_TU_BANG_CHUNG
   ```

   **Luồng chặn tường minh trong `FieldMapper._xu_ly_mot_truong`** — chèn NGAY SAU khi ứng
   viên qua `_khop_kho_chuan`, TRƯỚC khi được nhận:

   ```python
   if can_bang_chung_chat(field_key) and do_manh is not EvidenceStrength.EXACT_SOURCE:
       return self._truong_rong(field_key, reason="ROLE_REQUIRES_EXPLICIT_EVIDENCE")
   ```

   🔴 **Vì sao rào này chặn được ca thật** (chứng minh bằng số đo B0): cả 7 trường sai
   (`gio`, `ngay`, `thang`, `nam`, `ngay_cap`, `thang_cap`, `thanh_vien_vang_mat`) đều có
   `fact_ref` **rỗng** ⇒ không thể đạt `EXACT_SOURCE` ⇒ **bị chặn hết**. Trong khi 6 trường
   đúng (`ngan_sach`, `du_an_luu_tru`) đều **có** `fact_ref` ⇒ không bị ảnh hưởng.

   ⚠️ `gio`/`ngay`/`thang`/`nam` **không** nằm trong `CHI_TU_BANG_CHUNG` (chúng là ô ngày họp
   tách phần, hợp lệ). Chúng được xử lý bằng **guard hình dạng** ở mục 2b.

2b. **NEO TỪ VỰNG — bịt lỗ hổng "EXACT_SOURCE vẫn sai ngữ nghĩa"**

   🔴 `EXACT_SOURCE` **KHÔNG** chứng minh tính đúng ngữ nghĩa. Ca phản chứng thật:
   ```
   field   = ngay_cap
   fact    = "Hôm nay cuộc họp diễn ra ngày 16/08/2026."
   LLM trích ĐÚNG fact đó -> EXACT_SOURCE ĐẠT -> ngay_cap = '16/08/2026'  ❌ VẪN SAI
   ```
   `EXACT_SOURCE` chỉ chứng minh *"LLM khai đúng cái fact nó đã dùng"*, **không** chứng minh
   *"fact đó trả lời đúng câu hỏi của trường này"*.

   **Guard bổ sung, Python thuần, tất định:** với trường nhạy cảm, **nội dung fact được trích**
   phải chứa ít nhất một từ neo của khái niệm trường đó (so sau khi bỏ dấu):

   ```python
   NEO_TU_VUNG: dict[str, tuple[str, ...]] = {
       "ngay_cap": ("cap", "ban hanh"), "thang_cap": ("cap", "ban hanh"),
       "nam_cap": ("cap", "ban hanh"),
       "ngay_ky": ("ky", "ky ket"), "ngay_hieu_luc": ("hieu luc",),
       "ma_so_thue": ("ma so thue", "mst"),
       "so_giay_phep": ("giay phep", "so giay phep"),
       "so_cmnd": ("cmnd", "chung minh"), "so_can_cuoc": ("can cuoc", "cccd"),
       "so_tai_khoan": ("tai khoan", "stk"),
       "dia_chi": ("dia chi", "tru so"),
       "so_phieu_tan_thanh": ("phieu", "tan thanh", "bieu quyet"),
       "so_phieu_khong_tan_thanh": ("phieu", "khong tan thanh"),
       "so_phieu_trang": ("phieu trang",),
   }
   ```

   **Đã kiểm chứng:** trên fact "cuộc họp diễn ra ngày 16/08/2026" ⇒ `ngay_cap`, `ngay_ky`,
   `ma_so_thue`, `dia_chi` **đều bị CHẶN**. Trên bằng chứng đúng ("Giấy phép được **cấp** ngày
   02/03/2025", "**Mã số thuế** là 0101234567", "**Trụ sở** tại 15 Lê Duẩn") ⇒ **đều CHO QUA**.

   ⚠️ **Guard này bảo đảm chính xác điều gì** (không được tuyên bố mạnh hơn):
   > *"Bằng chứng được trích có nhắc tới khái niệm của trường."*
   > Nó **KHÔNG** bảo đảm giá trị đúng. Một fact nhắc "cấp" vẫn có thể cho ra ngày sai.
   > Đó là lý do các trường này **luôn `needs_review=True`**, kể cả khi qua cả hai guard.

   ⇒ **Đổi tên `CHI_TU_BANG_CHUNG` → `TRUONG_NHAY_CAM`**, với **hai** điều kiện cộng dồn:
   `EXACT_SOURCE` **VÀ** neo từ vựng. Thiếu một trong hai ⇒ `EMPTY`.

2c. **Guard hình dạng — luật chính xác theo từng ô, không dùng "nhiều hơn một cụm số"**

   ```python
   thang -> đúng 1 số, 1..12          ngay -> đúng 1 số, 1..31
   nam   -> đúng 1 số, 4 chữ số, 1900..2200
   gio   -> khớp HH:MM / HHhMM, hoặc đúng 1 số 0..23
   phut  -> đúng 1 số, 0..59
   ```
   **Đã kiểm chứng:** chặn 4/4 ca sai đo được (`'16/08/2026'` vào `gio`/`ngay`/`thang`/`nam`);
   cho qua `'8'`, `'08'`, `'16'`, `'2026'`, `'14'`, `'14:30'`, `'14h30'`, `'30'`;
   chặn biên `'13'`, `'32'`, `'26'`, `'25'`, `'60'`. Reason: `VALUE_SHAPE_MISMATCH`.

2d. **BỎ guard "trùng lặp đối lập" — thay bằng NGỮ NGHĨA NGUỒN** *(theo phản biện của Tech Lead,
   và tôi đồng ý: sửa hậu kỳ là chữa triệu chứng)*

   `thanh_vien_vang_mat` sai **không phải** vì trùng `thanh_vien_co_mat`, mà vì **không có
   nguồn nào cho nó**: hệ thống biết ai *có mặt*, không biết danh sách *kỳ vọng*, nên không
   thể suy ra ai *vắng*.

   ```python
   KHONG_CO_NGUON: frozenset[str] = frozenset({
       "thanh_vien_vang_mat", "danh_sach_vang_mat", "thanh_vien_khong_du",
       "y_kien_phat_bieu", "y_kien_tung_thanh_vien", "phat_bieu_cua",
   })
   ```
   ⇒ **luôn `EMPTY`**, reason `NO_SOURCE_AVAILABLE`. Chặn tại `FieldMapper` **trước** khi gọi
   LLM cho trường đó. Không cần so trùng, không cần thứ tự "giữ cái đầu" tuỳ tiện.

   ⚠️ `y_kien_phat_bieu` **về lý thuyết** có nguồn (`TranscriptSegment.speaker_label`), nhưng
   pipeline gom ý kiến theo người nói **chưa được xây**. Tuyên bố `EMPTY` vì *chưa có*, không
   phải vì *không thể* — ghi ở §Deferred.
3. **Siết evidence binding (chữa B2)** — `_xu_ly_mot_truong` xác minh theo 2 nấc:
   - `raw_quote` khớp **đúng fact mà LLM khai** (`fact_ref`) → `EXACT_SOURCE`
   - không khớp fact đó nhưng có trong rổ chung → `TRANSCRIPT_MATCH`
   - không đâu có → loại (như hiện tại)
4. **`EvidenceStrength`** runtime — **4 mức, tách rõ nguồn** (sửa theo phản biện: không được
   gọi là `TRANSCRIPT_MATCH` nếu chưa chứng minh nó nằm trong transcript):

   | Mức | Nghĩa | Cách xác định |
   |---|---|---|
   | `EXACT_SOURCE` | quote khớp **đúng fact mà LLM khai** ở `fact_ref` | đối chiếu riêng với `fact_theo_ma[c.fact_ref].content` |
   | `TRANSCRIPT_MATCH` | quote khớp một `TranscriptSegment` **thật** | đối chiếu riêng với kho chỉ-segments |
   | `OTHER_FACT_MATCH` | chỉ khớp một fact **khác** fact đã khai | đối chiếu riêng với kho chỉ-facts |
   | `NONE` | không khớp đâu cả | — |

   Rẻ để cài: kho đối chiếu hiện gộp `segments + facts` ở một chỗ (`:219`). Tách thành **hai
   kho** (`kho_segments`, `kho_facts`) rồi thử theo thứ tự trên. Không thêm vòng lặp nào —
   cùng khối lượng tính toán, chỉ khác cách gom.

   `SYNTHESIZED` **không** nằm trong enum này: nó không phải "độ mạnh bằng chứng" mà là
   "loại nguồn". Nó thuộc nhánh resolver (`muc_dich`/`noi_dung_thao_luan`), nơi không có
   `raw_quote` nào để chấm. Trộn hai khái niệm vào một enum là lỗi mô hình hoá.
   ⇒ Nhánh resolver dùng `reason_code = SYNTHESIZED_VALUE`, không dùng `EvidenceStrength`.
5. **Chính sách confidence (chữa B3)** — hàm thuần, thay `confidence = plausibility`:

   | evidence | quyết định |
   |---|---|
   | `EXACT_SOURCE` | `confidence = plausibility`; `needs_review = plausibility < ngưỡng` |
   | `TRANSCRIPT_MATCH` | `confidence = min(plausibility, 0.6)`; **`needs_review = True` luôn** |
   | `SYNTHESIZED` | `confidence = 0.5`; **`needs_review = True` luôn** |
   | `NONE` | `value = None`; `needs_review = True` |

   🔴 `TRANSCRIPT_MATCH` **không bao giờ** auto-fill: LLM khai sai nguồn là dấu hiệu nó không
   chắc, dù nó tự chấm 0.97.
6. **`reason_code`** trên `FilledFieldResult` (runtime + log): `EXACT_SOURCE_MATCH`,
   `TRANSCRIPT_MATCH`, `SYNTHESIZED_VALUE`, `NO_EVIDENCE`, `NO_ALLOWED_SOURCE`,
   `ROLE_REQUIRES_EXPLICIT_EVIDENCE`, `LLM_FAILED`.
7. **`_dien_theo_vai` → dict dispatch** (C3).
8. **Vai tổng hợp đánh dấu `SYNTHESIZED`**: `muc_dich`, `noi_dung_thao_luan` → luôn
   `needs_review=True`. (Hiện `_ket_qua` đặt `needs_review = (giá_trị is None)` ⇒ điền được
   thì **không** cần duyệt — sai với trường tổng hợp.)

### V1 KHÔNG LÀM

- ❌ Resolver ABC / registry / `FieldValueResolver` (C3)
- ❌ Class `SourcePolicy` (C2)
- ❌ Cột DB mới, enum DB mới, `fill_decision` persisted (C5)
- ❌ Vai `absentees`, `vote_count` **có nguồn** — chưa có dữ liệu (xem G)
- ❌ Đưa transcript vào prompt FieldMapper
- ❌ Đụng embedding / retrieval
- ❌ Hạ `_NGUONG_GIONG_NHAU`, đụng `_so_deu_co_mat`

---

## E. Data model

**Chỉ runtime, KHÔNG migration:**
```python
class FieldRole(str, Enum):          # value == chuỗi vai hiện có
    TIEU_DE = "tieu_de"; NGAY_HOP = "ngay_hop"; THOI_LUONG = "thoi_luong"
    NGUOI_THAM_DU = "nguoi_tham_du"; QUYET_DINH = "quyet_dinh"
    VIEC_CAN_LAM = "viec_can_lam"; VAN_DE_TON_DONG = "van_de_ton_dong"
    NOI_DUNG_THAO_LUAN = "noi_dung_thao_luan"; MUC_DICH = "muc_dich"

class EvidenceStrength(str, Enum):
    EXACT_SOURCE = "exact_source"; TRANSCRIPT_MATCH = "transcript_match"
    SYNTHESIZED = "synthesized"; NONE = "none"
```
`FilledFieldResult.__slots__` thêm `evidence_strength`, `reason_code` (mặc định có giá trị để
không vỡ call site cũ).

**Migration: KHÔNG CÓ.** Nếu Codex thấy cần migration ⇒ dừng và báo, đừng tự tạo.

---

## F. Bảng vai → nguồn → xác minh → quyết định

| FieldRole | Nguồn cho phép | Xác minh | Quyết định |
|---|---|---|---|
| `tieu_de` | `job.title` / `meeting.title` | tất định | `AUTO_FILL` |
| `ngay_hop` | `meeting.started_at` / `job.created_at` | tất định | `AUTO_FILL` |
| `thoi_luong` | `duration_sec` | tất định | `AUTO_FILL` |
| `nguoi_tham_du` | `meeting_participants` + `users`/`persons`; audio: `speaker_label` | tất định nếu có danh tính thật | `AUTO_FILL` nếu có tên thật; `REVIEW` nếu còn `SPEAKER_00` |
| `quyet_dinh` | `facts WHERE type=decision` | tất định (lọc type) nhưng **nội dung do LLM sinh** | **`REVIEW`** — xem §F.1 |
| `viec_can_lam` | `facts WHERE type=commitment` | như trên | **`REVIEW`** |
| `van_de_ton_dong` | `facts WHERE type IN (risk, open_question)` | như trên | **`REVIEW`** |
| `noi_dung_thao_luan` | `summary_items` | `SYNTHESIZED` | **`REVIEW`** |
| `muc_dich` | `overview` | `SYNTHESIZED` | **`REVIEW`** |
| *(không vai)* | FieldMapper: `facts` + `segments` | `EXACT_SOURCE` / `TRANSCRIPT_MATCH` | `AUTO_FILL` / `REVIEW` |
| *(key trong `CHI_TU_BANG_CHUNG`)* | chỉ FieldMapper, **bắt buộc `EXACT_SOURCE`** | — | `EMPTY` nếu không đạt |

### F.1 — `facts.needs_review=False` nghĩa là gì? **AI chấp nhận, KHÔNG phải người duyệt**

Đo thật: `facts` có `needs_review=False`: **112**, `True`: **2**.

Cột quyết định giá trị đó là `FactValidator` (Tier 1 định lượng + Tier 2 LLM-as-judge) —
**máy**, không phải người. Có endpoint `PATCH /facts/{id}` cho người duyệt, nhưng:

🔴 **Bảng `facts` KHÔNG có cột `reviewed_by` hay `reviewed_at`.** Nên hệ thống **không thể
phân biệt** "AI không gắn cờ" với "người đã xác nhận". Cả hai đều là `needs_review=False`.

⇒ Trả lời câu hỏi: **đáp án B** (AI pipeline tự chấp nhận).

⇒ Hệ quả bắt buộc: `quyet_dinh` / `viec_can_lam` / `van_de_ton_dong` lấy từ facts
`needs_review=False` **không được `AUTO_FILL`**. "Máy không nghi ngờ" ≠ "người đã xác nhận",
và biên bản là văn bản có người ký.

⚠️ **Đánh đổi phải nói rõ với Tech Lead:** sau thay đổi này, `AUTO_FILL` gần như chỉ còn cho
metadata tất định (`tieu_de`, `ngay_hop`, `thoi_luong`, `nguoi_tham_du` có danh tính thật).
Mọi thứ do LLM sinh đều là `REVIEW`. Đó là lựa chọn precision-first, đúng với ưu tiên §4 —
nhưng nếu bạn muốn `AUTO_FILL` rộng hơn thì **phải thêm cột `reviewed_by`/`reviewed_at` vào
`facts` trước** (task riêng, có migration), rồi mới `AUTO_FILL` cho fact người đã duyệt thật.

---

## G. Hành vi khi thất bại

| Tình huống | Hệ thống phải làm |
|---|---|
| Không xác định được vai | Chuyển FieldMapper. Không đạt bằng chứng ⇒ `EMPTY`, reason `NO_EVIDENCE` |
| Vai thuộc `CHI_TU_BANG_CHUNG`, không có bằng chứng tường minh | `EMPTY`, reason `ROLE_REQUIRES_EXPLICIT_EVIDENCE`. **Cấm** lấy `meeting.started_at` |
| LLM FieldMapper lỗi | Mọi trường `EMPTY` + `needs_review=True` (hành vi hiện tại — **giữ nguyên**) |
| LLM phân loại vai lỗi | `vai_goi_y` rỗng ⇒ rơi FieldMapper. Không chặn cả lần điền |
| Không có fact nào | FieldMapper trả rỗng, không gọi LLM (`:187` — **giữ nguyên**) |
| Không có transcript | Rổ đối chiếu chỉ còn facts. `EXACT_SOURCE` vẫn hoạt động |
| Nhiều ứng viên ngang điểm | Giữ ứng viên đầu + lưu `candidates` (đã có). Nếu 2 ứng viên top cùng `EXACT_SOURCE` mà giá trị khác nhau ⇒ ép `needs_review=True` |
| Chỉ khớp mờ | `TRANSCRIPT_MATCH` ⇒ `REVIEW`, không bao giờ `AUTO_FILL` |
| Giá trị tổng hợp | `SYNTHESIZED` ⇒ `REVIEW` |
| `absentees` / `vote_count` | **`EMPTY`** — không có nguồn. Không suy `vắng = kỳ vọng − có mặt` khi chưa có danh sách kỳ vọng |

---

## H. Chiến lược chuyển đổi — 5 bước nhỏ, mỗi bước tự đứng được

| Bước | Nội dung | Rủi ro | Có thể merge riêng? |
|---|---|---|---|
| H1 | `FieldRole` + `EvidenceStrength` enum; đổi kiểu, **không** đổi hành vi | Rất thấp | ✅ |
| H2 | `_dien_theo_vai` → dict dispatch | Rất thấp | ✅ |
| H3 | **Siết evidence binding** (B2) + `EvidenceStrength` vào FieldMapper | Trung bình | ✅ |
| H4 | **Chính sách confidence** (B3) + `reason_code` + log | Trung bình | ✅ |
| H5 | **`CHI_TU_BANG_CHUNG`** + sửa prompt phân loại vai (B1) + `SYNTHESIZED` cho `muc_dich`/`noi_dung_thao_luan` | Cao nhất | ✅ |

H3-H5 sẽ **giảm** số trường auto-fill (nhiều trường chuyển sang REVIEW). Đó là **đúng mục
tiêu**, không phải hồi quy — nhưng phải báo trước cho Tech Lead để không hiểu nhầm.

---

## Kế hoạch test

### Precision
- `ngay_cap` / `thang_cap` / `nam_cap` + `meeting.started_at` có giá trị ⇒ **cả ba `EMPTY`**,
  reason `ROLE_REQUIRES_EXPLICIT_EVIDENCE`. 🔴 Test then chốt cho B1.
- LLM trả `vai_goi_y="ngay_hop"` cho field `"Ngày cấp"` ⇒ bị chặn, **không** điền.
- LLM khai `fact_ref="FACT_3"` nhưng quote nằm ở `FACT_17` ⇒ `TRANSCRIPT_MATCH`, **không**
  `EXACT_SOURCE`, `needs_review=True`. 🔴 Test then chốt cho B2 — **phải FAIL trên code hiện tại**.
- `plausibility=0.97` + `TRANSCRIPT_MATCH` ⇒ vẫn `needs_review=True`. 🔴 B3.
- Chỉ có fact `decision`, không ai nói số phiếu ⇒ `so_phieu_tan_thanh` = `EMPTY`.
- Có `nguoi_tham_du`, không có danh sách kỳ vọng ⇒ `absentees` = `EMPTY`.
- `"500 triệu"` **không** khớp `"200 triệu"` — **giữ nguyên test cũ**, không sửa.

### Recall
- `muc_dich` từ `overview`, **không** cần raw_quote ⇒ có giá trị + `needs_review=True`.
- `noi_dung_thao_luan` từ `summary_items` ⇒ có giá trị + `needs_review=True`.
- `quyet_dinh` từ `facts WHERE type=decision` ⇒ có giá trị.
- `viec_can_lam` từ `facts WHERE type=commitment` ⇒ có giá trị.
- ASR lệch hư từ nhưng **số đúng** ⇒ vẫn qua (test cũ, giữ).

### Safety
- Vai `None` ⇒ không auto-fill.
- LLM lỗi ⇒ mọi trường `EMPTY`, không bịa.
- Nguồn không tồn tại ⇒ `EMPTY`.
- `SYNTHESIZED` ⇒ luôn `REVIEW`, không bao giờ `AUTO_FILL`.

---

## Rủi ro

1. **Số trường auto-fill sẽ GIẢM sau H3-H5.** Đây là mục tiêu, nhưng nếu không nói trước sẽ bị
   hiểu là hồi quy. Cần đo trước/sau trên cùng một mẫu.
2. **`CHI_TU_BANG_CHUNG` là danh sách tay** ⇒ sẽ thiếu. Chấp nhận được: thiếu thì trường đó rơi
   xuống FieldMapper (vẫn có cổng verbatim), không phải mất an toàn hoàn toàn.
3. **`EXACT_SOURCE` phụ thuộc LLM khai đúng `fact_ref`.** LLM hay để rỗng ⇒ nhiều trường tụt
   xuống `TRANSCRIPT_MATCH` ⇒ REVIEW nhiều hơn dự kiến. **Phải đo tỉ lệ `fact_ref` rỗng trên
   dữ liệu thật trước khi chốt ngưỡng** — chưa đo, đừng đoán.
4. **Bẫy over-engineering còn lại:** sau H1-H2, code sẽ trông "sẵn sàng cho registry". Kìm lại.
   Điều kiện mở registry: > 20 vai, hoặc một vai cần nhiều nguồn có thứ tự ưu tiên.

---

## CODEX HANDOFF PROMPT

```
Thực hiện kế hoạch trong docs/CODEX_PLAN_FILL_V2.md.

TRƯỚC KHI SỬA BẤT KỲ DÒNG NÀO:
1. Đọc toàn bộ file kế hoạch, đặc biệt §B (nguyên nhân gốc), §D (phạm vi V1) và §H (thứ tự).
2. Chạy `pytest` để ghi nhận trạng thái hiện tại. Ghi lại số test pass/fail làm mốc.
3. Viết TRƯỚC hai test then chốt ở mục "Kế hoạch test" và xác nhận chúng FAIL trên code hiện tại:
   - fact_ref sai nguồn -> phải là TRANSCRIPT_MATCH chứ không EXACT_SOURCE
   - ngay_cap không được lấy giá trị từ meeting.started_at
   Nếu chúng PASS ngay từ đầu thì bạn viết test sai — dừng và báo.

THỰC HIỆN TỪNG BƯỚC H1 -> H5 theo §H. Mỗi bước chạy pytest xong mới sang bước sau.
Không gộp các bước.

RÀNG BUỘC CỨNG — vi phạm bất kỳ điều nào là làm sai:
- KHÔNG hạ `_NGUONG_GIONG_NHAU` hay bất kỳ ngưỡng verbatim nào.
- KHÔNG sửa/bỏ `_so_deu_co_mat` (hàng rào số cho tiền, ngày, mã số thuế).
- KHÔNG để LLM tự sinh FieldRole. LLM chỉ được chọn trong tập đóng; Python kiểm lại.
- Map Python tất định (`vai_cua_field_key`) LUÔN thắng gợi ý LLM (`vai_goi_y`).
- Nguồn tất định (meeting/users/persons/facts theo type) ưu tiên hơn LLM.
- Trường tổng hợp (muc_dich, noi_dung_thao_luan) LUÔN needs_review=True.
- Trường không có nguồn hợp lệ -> EMPTY, KHÔNG lấy giá trị gần nghĩa để lấp chỗ trống.
- KHÔNG tạo migration. Kế hoạch đã kết luận V1 không cần. Nếu bạn tin là cần -> DỪNG và báo,
  đừng tự tạo.
- KHÔNG tạo resolver ABC, registry, class SourcePolicy, hay FillCandidate mới — §C3/C4 đã
  loại bỏ có lý do. Dùng dict dispatch.
- KHÔNG thêm cột DB cho fill_decision — §C5, 3 trạng thái đã biểu diễn được bằng
  (value, needs_review).
- KHÔNG đưa transcript vào prompt FieldMapper.
- KHÔNG đụng embedding/retrieval.
- KHÔNG mở rộng phạm vi: gom ý kiến theo người nói, danh sách kỳ vọng, reviewed_by/reviewed_at
  đều NGOÀI V1.

BỐN GUARD BẮT BUỘC (thứ tự áp dụng trong FieldMapper — sai thứ tự là sai kết quả):
  1. KHONG_CO_NGUON  -> EMPTY ngay, trước cả khi gọi LLM (NO_SOURCE_AVAILABLE)
  2. EvidenceStrength: EXACT_SOURCE > TRANSCRIPT_MATCH > OTHER_FACT_MATCH > NONE
     - OTHER_FACT_MATCH: LLM khai sai nguồn -> luôn REVIEW, không bao giờ AUTO_FILL
     - TRANSCRIPT_MATCH: luôn REVIEW
  3. TRUONG_NHAY_CAM -> bắt buộc CẢ HAI: EXACT_SOURCE **VÀ** neo từ vựng (NEO_TU_VUNG).
     Thiếu một trong hai -> EMPTY (ROLE_REQUIRES_EXPLICIT_EVIDENCE).
     ĐỌC KỸ §2b: EXACT_SOURCE một mình KHÔNG chứng minh đúng ngữ nghĩa.
  4. Guard hình dạng cho gio/phut/ngay/thang/nam theo luật số chính xác ở §2c
     (KHÔNG dùng luật "nhiều hơn một cụm số") -> VALUE_SHAPE_MISMATCH.

Trường nhạy cảm qua được cả 4 guard VẪN needs_review=True. Guard chỉ bảo đảm "bằng chứng có
nhắc tới khái niệm của trường", KHÔNG bảo đảm giá trị đúng. Đừng viết docstring nói mạnh hơn.

QUAN SÁT ĐƯỢC (rẻ, không lộ dữ liệu nhạy cảm):
  logger.info mỗi trường: field_key, vai, resolver/fieldmapper, fact_ref có/không,
  evidence_strength, reason_code, quyết định. TUYỆT ĐỐI KHÔNG log nội dung transcript
  hay raw_quote đầy đủ.

KHI XONG:
- Chạy `pytest`, `ruff check src tests`, `cd frontend && npm run typecheck`.
- Báo cáo: file nào sửa, test nào mới, kết quả 3 lệnh trên, và ĐẶC BIỆT: số trường
  auto-fill trước vs sau (dự kiến giảm — đó là đúng mục tiêu, không phải hồi quy).
- Nếu chỗ nào kế hoạch mô tả không khớp code thật: DỪNG và báo, không tự suy diễn.
```
