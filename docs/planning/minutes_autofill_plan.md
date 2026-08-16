# Kế hoạch: Chuyển trọng tâm sang **Biên bản cuộc họp** (giữ nguyên luồng hợp đồng)

> Tài liệu **bổ sung** cho [`contract_autofill_plan.md`](contract_autofill_plan.md), KHÔNG thay
> thế nó: toàn bộ hạ tầng mô tả ở đó (bảng, endpoint, R2, RQ job, HITL #1/#2, export) vẫn giữ
> nguyên. Tài liệu này chỉ mô tả phần THÊM để phục vụ biên bản cuộc họp.

---

## Context

Tính năng tự động điền **hợp đồng** (PR1–PR3) đã chạy được end-to-end: upload mẫu `.docx`
Jinja2 → parse biến → `FieldMapper` điền từ facts → màn HITL #2 sửa tay/chọn Top-5 → xuất
`.docx` qua R2.

Nhưng khi test thật, luồng này lộ ra điểm yếu **bản chất**: dữ liệu hợp đồng (mã số thuế, tên
pháp nhân, số tiền) hiếm khi được nói đủ và nói rõ trong một cuộc họp, nên phần lớn trường về
rỗng — đúng như `docs/architecture/detail/18-phan-bien-luong-sinh-hop-dong.md` §2.4 đã cảnh báo.

**Biên bản cuộc họp thì ngược lại**: gần như toàn bộ nội dung một biên bản chính là thứ hệ
thống ĐÃ CÓ SẴN dưới dạng có cấu trúc — `facts.type` (`decision` / `commitment` /
`open_question` / `risk` / `info`), `facts.owner_user_id`, `facts.due_date`, danh sách người
nói trong `transcript_segments.speaker_person_id`, tiêu đề/thời lượng trong `audio_jobs`.

Vì vậy hướng đi mới không phải "làm lại từ đầu" mà là: **đổi nguồn điền từ LLM-đoán sang
Python-tổng-hợp**, tái dùng nguyên xi toàn bộ hạ tầng upload mẫu / parse / HITL #2 / export.

**Kết luận về độ khó: DỄ hơn hợp đồng đáng kể.** Không có PR nào ngang tầm PR1 (instrument 2
pipeline STT + redeploy Modal). Ước lượng ~1 PR vừa, chủ yếu là code Python tất định + test.

---

## 1. Vì sao chuyển đổi rẻ — ba phát hiện đã kiểm chứng bằng code thật

| Phát hiện | Bằng chứng | Hệ quả |
|---|---|---|
| Hạ tầng vốn đã viết cho **cả hai** loại văn bản | Docstring `template_parser.py:3`, `document_exporter.py:1`, `_MAP_PROMPT` (`field_mapper.py:70`) đều ghi "hợp đồng/biên bản" | Bảng, endpoint, R2, RQ job, màn HITL #2, watermark BẢN NHÁP — **dùng lại 100%**, không sửa |
| `docxtpl` liệt kê đúng biến vòng lặp | Chạy thật: mẫu có `{% for v in ds_viec %}{{ v.ten }}{% endfor %}` → `get_undeclared_template_variables()` trả `['chu_tri', 'ds_viec', 'noi_dung']` — **có `ds_viec`, KHÔNG lẫn biến cục bộ `v`** | `TemplateFieldParser` **không cần sửa gì** để hỗ trợ trường danh sách |
| `docxtpl.Listing` xuống dòng đúng trong Word | Chạy thật: `Listing('dong 1\ndong 2')` → 1 đoạn Word có `<w:br/>` | Trường nhiều dòng không cần bảng mới, vẫn là 1 ô `text` trong DB |

Nói cách khác: **phần khó nhất của biên bản (nội dung dạng danh sách) đã có sẵn đường đi.**

---

## 2. Thay đổi cốt lõi: `MinutesFieldResolver` — điền bằng Python, không gọi LLM

Đây là điểm khác biệt lớn nhất so với hợp đồng và cũng là lý do biên bản đáng tin hơn.

`FieldMapper` (hợp đồng) phải: hỏi LLM → nhận `raw_quote` → đối chiếu ngược `_kiem_tra_verbatim`
→ chấm `plausibility`. Cả chuỗi đó tồn tại **chỉ vì** giá trị hợp đồng nằm rải rác trong lời nói.

Biên bản không cần chuỗi đó: `SELECT * FROM facts WHERE type='decision'` **chính là** mục
"Các quyết định". Không có bước đoán thì không có chỗ để bịa.

```python
class MinutesFieldResolver:
    """Điền các trường biên bản bằng dữ liệu ĐÃ CÓ CẤU TRÚC — Python thuần, KHÔNG gọi LLM.

    Cùng triết lý `PIPELINE.md` §0 và `Highlighter` (reduce 100% Python): chỗ nào dữ liệu đã
    tất định thì không đưa LLM vào, vì LLM chỉ thêm rủi ro bịa mà không thêm thông tin.
    """

    __slots__ = ("_job", "_facts", "_segments", "_persons")

    def __init__(self, *, job: AudioJob, facts: list[Fact],
                 segments: list[TranscriptSegment], persons: dict[uuid.UUID, str]) -> None:
        ...

    def giai_quyet(self, fields: list[TemplateField]) -> tuple[list[FilledFieldResult], list[TemplateField]]:
        """Trả (kết quả cho trường NHẬN RA, danh sách trường KHÔNG nhận ra).

        Trường không nhận ra được trả về nguyên vẹn để `FieldMapper` xử lý tiếp — không
        im lặng bỏ trống.
        """

    def _chuan_hoa_key(self, field_key: str) -> str:
        """Bỏ dấu + hạ chữ thường + gộp `-`/khoảng trắng về `_`, để `{{Ngày họp}}`,
        `{{ngay-hop}}`, `{{ngay_hop}}` cùng khớp một vai."""

    # --- mỗi vai một method, dễ test riêng, dễ thêm vai mới ---
    def _dien_nguoi_tham_du(self) -> FilledFieldResult: ...
    def _dien_quyet_dinh(self) -> FilledFieldResult: ...
    def _dien_viec_can_lam(self) -> FilledFieldResult: ...
    def _dien_van_de_ton_dong(self) -> FilledFieldResult: ...
    def _dien_noi_dung_thao_luan(self) -> FilledFieldResult: ...
    def _dien_metadata(self, vai: str) -> FilledFieldResult: ...
```

### 2.1 Bảng ánh xạ vai → nguồn dữ liệu (bộ từ khoá dành riêng, đã chốt ở §0)

| `field_key` chuẩn | Nguồn dữ liệu | Kiểu |
|---|---|---|
| `tieu_de_cuoc_hop` | `audio_jobs.title` | text |
| `ngay_hop` | `audio_jobs.created_at` (dd/mm/yyyy) | date |
| `thoi_luong` | `audio_jobs.duration_sec` → "1 giờ 12 phút" | text |
| `ds_nguoi_tham_du` | `persons.full_name` theo `transcript_segments.speaker_person_id` distinct; chưa gán tên thì dùng `speaker_label` thô | list |
| `ds_quyet_dinh` | `facts` type=`decision` | list |
| `ds_viec_can_lam` | `facts` type=`commitment` + `owner_user_id` → tên + `due_date` | list |
| `ds_van_de_ton_dong` | `facts` type=`open_question` ∪ `risk` | list |
| `noi_dung_thao_luan` | `summary_items` của job (đã có sẵn, có citations) | list |
| `ds_...` khác / tên lạ | → rơi về `FieldMapper` như hợp đồng | tuỳ |

**Cổng dữ liệu giữ nguyên**: chỉ lấy `Fact.needs_review.is_(False)` — đúng cổng mà
`fill_document_job` (`contract_fill_service.py:445-453`) và `retrieval.py::dieu_kien_acl` đang
áp. Fact chưa duyệt không được lọt vào biên bản.

### 2.2 Trường danh sách hỗ trợ hai cách viết mẫu

Người dùng tự soạn mẫu, nên chấp nhận cả hai:

* **Đơn giản** — `{{ ds_quyet_dinh }}` → render `Listing("- Chốt dùng Cloudflare R2\n- ...")`
* **Có cấu trúc** — `{%tr for v in ds_viec_can_lam %}{{ v.noi_dung }} | {{ v.nguoi }} | {{ v.han }}{%tr endfor %}` → truyền `list[dict]`

Cách phân biệt là **tất định, không đoán**: `DocumentExporter` truyền một object vừa là
chuỗi vừa iterate được (`list[dict]` kèm `__str__` trả bản gạch đầu dòng), nên cùng một giá trị
chạy đúng ở cả hai kiểu mẫu mà không cần biết trước người dùng viết kiểu nào.

---

## 3. Thay đổi Database (rất nhỏ)

```sql
-- Phân biệt mẫu biên bản với mẫu hợp đồng. Text, không ENUM — cùng quyết định đã áp cho
-- facts.source_type / citations.claim_type (enums.py §"Các giá trị đa hình").
ALTER TABLE contract_templates
  ADD COLUMN document_type text NOT NULL DEFAULT 'contract';
```

```sql
-- Trường danh sách nhiều dòng. LƯU Ý: template_field_type LÀ Postgres ENUM thật
-- (contract.py:89 dùng pg_enum) => bắt buộc ALTER TYPE, không phải sửa Python là xong.
ALTER TYPE template_field_type ADD VALUE IF NOT EXISTS 'list';
```

⚠️ **Cạm bẫy cụ thể**: `ALTER TYPE ... ADD VALUE` **không chạy được trong transaction block**
của Alembic mặc định — migration phải dùng `with op.get_context().autocommit_block():`. Và
Postgres **không cho xoá giá trị ENUM**, nên `downgrade()` chỉ log cảnh báo, không revert
được — phải ghi rõ trong docstring migration.

`filled_document_fields.value` vẫn là `text`, chứa nhiều dòng — **không cần bảng mới**.

Không đổi tên bảng `contract_*`. Đổi tên chỉ để "cho đúng nghĩa" sẽ kéo theo migration rename +
sửa ~15 file + ORM + FE, đổi lấy 0 giá trị chức năng.

---

## 4. API — không thêm endpoint mới

Toàn bộ endpoint `/api/v1/contracts/*` dùng lại nguyên trạng. Chỉ mở rộng:

| Endpoint | Mở rộng |
|---|---|
| `POST /contracts/templates` | nhận thêm form field `document_type` (`minutes` \| `contract`, mặc định `minutes`) |
| `GET /contracts/templates` | trả `document_type`; nhận query `?document_type=` để lọc |
| `GET /contracts/templates/starter?document_type=minutes` | **mới, 1 endpoint duy nhất** — trả file `.docx` mẫu biên bản chuẩn sinh bằng `python-docx`, đã cắm sẵn đúng bộ từ khoá §2.1 |

`GET .../starter` là chỗ chống rủi ro UX lớn nhất: bộ từ khoá dành riêng chỉ hữu ích nếu người
dùng biết nó tồn tại. Cho tải một file chạy được ngay rẻ hơn nhiều so với bắt họ đọc tài liệu.

---

## 5. Các file sẽ tạo/sửa

**Tạo mới**
- `src/services/minutes_field_resolver.py` — `MinutesFieldResolver` (§2), OOP `__slots__`, mirror `VoiceprintMatcher`/`GanNhanKetQua`
- `src/services/minutes_template_builder.py` — sinh file `.docx` mẫu chuẩn bằng `python-docx` (đã có sẵn trong deps qua `docxtpl`)
- `alembic/versions/<rev>_minutes_document_type.py` — §3, kèm `autocommit_block()`
- `tests/test_services/test_minutes_field_resolver.py`

**Sửa**
- `src/db/enums.py` — `TemplateFieldType.LIST`; thêm `DocumentType` StrEnum (`minutes`/`contract`)
- `src/db/models/contract.py` — cột `document_type` trên `ContractTemplate`
- `src/services/contract_fill_service.py` `fill_document_job` (dòng ~418-486) — **thay đổi hành vi chính**: nạp thêm `job`/`persons`/`summary_items`; nếu `template.document_type == 'minutes'` thì chạy `MinutesFieldResolver` trước, phần trường còn thừa mới đưa qua `FieldMapper`
- `src/services/document_exporter.py` — bọc giá trị trường `list` bằng `Listing`/`list[dict]` trước khi `render()`
- `src/services/contract_template_service.py` — nhận/lưu `document_type`, lọc theo nó
- `src/api/endpoints/contracts.py` — form field + query filter + endpoint `starter`
- `src/models/contract.py` — thêm `document_type` vào schema
- `src/agents/nodes/template_parser.py` — **chỉ 1 chỗ**: `field_key` khớp bộ từ khoá `ds_*` thì gán thẳng `field_type='list'`, bỏ qua LLM đoán cho biến đó

**Frontend**
- `frontend/types/contract.ts` — `document_type`, `field_type: ... | "list"`
- `frontend/components/contracts/FilledDocumentReview.tsx` — trường `list` render `<textarea>` thay `<input>`; **ẩn Top-5 candidates** với trường do resolver điền (chọn "ứng viên" cho một danh sách tổng hợp là vô nghĩa) và thay bằng dòng xuất xứ: *"Tổng hợp từ 4 quyết định đã duyệt"*
- `frontend/components/voice/VoiceAiPanel.tsx` — đổi nhãn *"Dùng làm hợp đồng"* → *"Xuất biên bản/hợp đồng từ mẫu"*; mục "Tạo tài liệu từ mẫu" thêm nút **"Tải mẫu biên bản chuẩn"**
- `frontend/app/globals.css` — style textarea + dòng xuất xứ

**Cố ý KHÔNG đụng**: `field_mapper.py`, toàn bộ HITL #1 (`confidence_scorer.py`, pipeline STT,
Modal), `alembic` các revision cũ.

---

## 6. Rủi ro đã lường trước

| Rủi ro | Xử lý |
|---|---|
| `ALTER TYPE ADD VALUE` không revert được | Ghi rõ trong migration; `downgrade()` chỉ cảnh báo. Đã kiểm: đây là giới hạn của Postgres, không phải chọn sai |
| Người tham dự chưa được đặt tên → biên bản ghi `SPEAKER_01` | Chấp nhận và **hiện rõ** ở màn HITL #2 (*"3/5 người chưa đặt tên — sửa ở màn transcript"*), không im lặng. Đúng nguyên tắc doc 18 §2.4 |
| Cuộc họp chưa bấm "Tóm tắt bằng AI" → 0 fact → biên bản rỗng | Cổng `_chan_neu_khong_co_fact` (`contract_fill_service.py:262`) **đã có sẵn** và đã báo lỗi bằng tiếng Việt rõ ràng — dùng lại, không viết thêm |
| Mẫu người dùng đặt tên biến lạ | Rơi về `FieldMapper` như hợp đồng — chất lượng bằng hiện tại, không tệ hơn |
| Trường `list` rất dài làm vỡ layout Word | Chấp nhận ở V1 (mẫu do người dùng kiểm soát); ghi vào phần "còn mở" |

---

## 7. Kiểm chứng khi code xong

**Unit test** (style `tests/test_services/test_retrieval.py`):
- `_chuan_hoa_key`: `{{Ngày họp}}` / `{{ngay-hop}}` / `{{ngay_hop}}` cùng ra một vai
- `_dien_viec_can_lam`: fact `commitment` có/không `owner_user_id`, có/không `due_date`
- Fact `needs_review=True` **không** lọt vào biên bản (test hồi quy cổng dữ liệu)
- Trường không nhận ra được **trả về** cho `FieldMapper`, không biến mất
- `document_exporter`: trường `list` render đúng cả mẫu `{{ds }}` lẫn mẫu `{% for %}`

**End-to-end thật**, dùng lại hạ tầng eval đã có:
1. `eval/results/traces/meeting_test.mp3` — upload, bật cờ, transcribe, **đặt tên người nói**
2. Bấm "Tóm tắt bằng AI" (bắt buộc — đây chính là bước bị bỏ sót lần test hợp đồng trước, gây "mọi trường trống")
3. `GET /contracts/templates/starter?document_type=minutes` → tải mẫu → upload lại
4. `POST /contracts/fill` → xác nhận: người tham dự đúng tên đã đặt, `ds_quyet_dinh` khớp số fact `decision` trong DB, `ds_viec_can_lam` có tên người + hạn
5. Sửa 1 trường tay → export `.docx` → **mở file thật bằng Word/LibreOffice**, kiểm xuống dòng đúng trong trường danh sách
6. Dọn dữ liệu test khỏi Neon + R2 (`facts`/`citations` **không có FK cascade** — phải xoá tay, đã vấp 2 lần)

**Trước khi commit**: `pytest`, `ruff check`, `npm run typecheck`, migration up/down trên
SQLite **và** Neon (bọc rollback), rồi `detect_changes({scope:"compare", base_ref:"main"})`.

---

## 8. Việc còn tồn từ đợt trước (không thuộc phạm vi này)

- Task #91/#92: browser smoke-test `FilledDocumentReview` + dọn dữ liệu test PR3
- Người dùng cần chạy `modal deploy src/modal/modal_app.py` để `confidence` thôi trả `None`
- Ghi chú cuối `field_mapper.py`: đưa transcript vào `_MAP_PROMPT` để khôi phục bảo đảm verbatim mạnh
