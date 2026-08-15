# 18 — Phản biện: luồng Multi-Agent sinh hợp đồng sau cuộc họp

> Đánh giá phản biện đề xuất: sau cuộc họp, hệ thống tự điền các mẫu hợp đồng người dùng tải
> lên. Tài liệu này **không đề xuất thay đổi code nào** — chỉ nêu điểm yếu và điều kiện cần.
>
> **Bản 2 — cập nhật 2026-08-13 sau khi merge nhánh `ExtractedFact`.** Fact Extractor giờ đã
> chạy thật trong pipeline, nên mọi nhận định ở bản 1 được **kiểm chứng lại bằng dữ liệu thật
> trên Neon** thay vì chỉ đọc code. Ba thay đổi so với bản 1:
>
> - **§0 — bản 1 SAI**: Pha 2 không còn là ô trống, đã chạy end-to-end.
> - **§1.3 — bản nháp bản 2 SAI, đã đính chính**: quote là bản *chuẩn hoá*, không phải bịa.
> - **§1.6 — phát hiện mới, đã sửa xong**: `due_date` bị suy diễn từ "quý 2/2027".
>
> ⬅️ [12 — Tiến độ dự án](12-tien-do-du-an.md) · [Về mục lục](../ARCHITECTURE.md)

---

## Đề xuất được đánh giá

Luồng 4 pha:

1. **Trước họp** — user upload format hợp đồng → Parser Agent nhận diện các trường → lưu DB
2. **Sau họp** — ASR + diarization → transcript → Fact Extractor → `facts`
3. **Sinh hợp đồng** — Matcher chọn mẫu → Filler điền → Critic đối chiếu chống ảo giác → `Đủ thông tin?`
4. **Trả kết quả** — đủ thì ra hợp đồng hoàn chỉnh; thiếu thì bản nháp + danh sách câu hỏi

**Mức rủi ro đã chốt:** AI điền trước, trả về cho người dùng sửa, kèm danh sách giá trị ứng
viên để chọn. Hướng này đúng. Tài liệu nêu **những gì vẫn sai kể cả khi đã có người rà**.

---

## 0. Đã thay đổi so với bản 1: Pha 2 hết là ô trống

Bản 1 viết *"Pha 2 và Pha 3 hiện là ô trống"*. **Điều đó không còn đúng.** Sau merge
`ExtractedFact` (commit `e7dea7f`):

| Bản 1 nói | Thực tế bây giờ |
|---|---|
| Graph không có node Fact Extractor | ✅ `fact_extractor_node` chạy **song song với Analyst** ([meeting_graph.py:127](../../../src/agents/meeting_graph.py)) |
| `extract_facts()` không có caller | ✅ Được gọi trong graph |
| Không ai construct `Fact(...)` | ✅ [`_ghi_facts()`](../../../src/services/audio_pipeline_service.py) ghi thật |
| `evidence` không có writer | ✅ [`_ghi_citation()`](../../../src/services/audio_pipeline_service.py) ghi sang `citations` |
| Bảng `facts` luôn rỗng | ✅ **16 dòng thật trên Neon** |
| `facts.tsv` chưa có trigger | ✅ Trigger `trg_facts_tsv` (migration `b4d7e9a18c53`) |
| Chưa có embedding | ✅ `embedding.py` qua Modal, **16/16 fact có vector** |

Thêm hạ tầng mới: [`retrieval.py`](../../../src/services/retrieval.py) — RAG hybrid (vector +
full-text). **ACL của nó viết đúng**: fact chỉ hiện khi thuộc hội thoại user là thành viên,
hoặc đến từ `audio_job` do chính user sở hữu. Không rò rỉ giữa các user.

Thiết kế node cũng cẩn thận: `fact_extractor_node` **không bao giờ ghi `state["error"]`** —
Fact Extractor hỏng thì Analyst vẫn chạy, tóm tắt vẫn ra.

> **Nhưng có dữ liệu thật lại làm lộ ra những lỗi mà đọc code không thấy được.** Ba mục dưới
> đây (§1.3, §1.4, §1.6) giờ là **số đo**, không phải suy luận — và nặng hơn bản 1.

---

## 1. Nhóm lỗi CHÍ MẠNG — sai mà không ai biết là sai

Người rà chỉ bắt được lỗi **nhìn thấy được**. Những lỗi dưới đây trông hoàn toàn bình thường.

### 1.3 Quote là bản CHUẨN HOÁ, không phải nguyên văn — 3/16 khớp chuỗi

> ⚠️ **Đính chính.** Bản nháp đầu của mục này viết *"0/16 — quote bị chế lại, bằng chứng
> giả"*. **Sai.** Hai lỗi trong phép đo: (1) so với `text_cleaned`, nhưng cột đó NULL cả
> 16/16 (Curator chưa chạy cho job này) nên bản LLM đọc thật là `text_raw` — số đúng là
> **3/16**; (2) chuỗi không khớp **không đồng nghĩa với bịa**. Kiểm tay từng cặp cho thấy
> nội dung trung thực.

Ví dụ thật, cặp quote ↔ nguồn:

```
QUOTE : "tỉnh Hưng Yên hoàn thành việc giải phóng mặt bằng 12,66 héc ta đối với đất
         nông nghiệp trước ngày 30/6/2026, đối với đất ở trước ngày 15/7/2026"

NGUỒN : "tỉnh hưng yên hoàn thành việc giải phóng mặt b mười hai phẩy sáu mươi sáu héc ta
         đối với đất nông nghiệp trước ngày ba mươi tháng sáu năm hai ngàn không trăm hai
         mươi sáu đối với đất ở trước ngày mười lăm tháng bảy năm hai ngàn không trăm hai
         mươi sáu"
```

Cùng một câu. Khác nhau ở: số nói bằng chữ → chữ số, ngày → `30/6/2026`, thêm dấu câu và
viết hoa, vá chỗ ASR cắt cụt (`mặt b` → `mặt bằng`). **Đây là chuẩn hoá, không phải bịa.**

### Chuẩn hoá là ĐÚNG — vấn đề nằm ở chỗ khác

> **Đính chính lần 2 (2026-08-13).** Bản trước của mục này ngụ ý nên ép quote về nguyên văn,
> và §5.2 từng viết *"tiền/tên/ngày phải copy nguyên văn"*. **Sai, và bất khả thi**: nguồn nói
> `"mười hai phẩy sáu mươi sáu héc ta"` — không thể copy nguyên văn cụm đó vào ô số lượng.
> Chuẩn hoá là **bắt buộc**, không phải tuỳ chọn.

`content` và `quote` làm hai việc khác nhau, và chỉ một trong hai có vấn đề:

| | Việc của nó | Chuẩn hoá? |
|---|---|---|
| `content` | Câu biên bản để đọc | ✅ **Nên chuẩn hoá.** Không ai muốn đọc "mười hai phẩy sáu mươi sáu" trong biên bản |
| `quote` | Bằng chứng để đối chiếu `content` | ⚠️ Chuẩn hoá thì dễ đọc, nhưng **mất tính độc lập** — xem dưới |

**Vấn đề thật: bằng chứng không độc lập với khẳng định.**

`content` và `quote` do **cùng một LLM sinh ra trong cùng một lượt gọi**. Nếu nó nghe nhầm
hoặc quy đổi sai, cả hai mang **cùng một cái sai, nhất quán với nhau**. Người rà nhìn thấy hai
văn bản khớp nhau và kết luận "đã kiểm chứng" — trong khi thực chất chỉ có **một** lần suy
luận. Bằng chứng sinh ra từ cùng nguồn với khẳng định thì không phải bằng chứng độc lập.

**Hai việc cần làm — cả hai đều làm việc CÙNG chuẩn hoá, không chống lại nó:**

1. ✅ **Trả `text_raw` kèm mỗi citation** — đã làm 2026-08-13. Trước đó `CitationItem` chỉ có
   `quote`/`start_ms`/`end_ms`, nên người rà **không có cách nào xem lời nói gốc**. Giờ có cả
   hai: bản dễ đọc để đọc, bản gốc để đối chiếu. Đúng cách [`critic.py`](../../../src/agents/nodes/critic.py)
   làm ở tầng 3 (truyền cả `text_cleaned` lẫn `text_raw` cho LLM).

2. ⚠️ **Kiểm chéo con số bằng parser tất định** — chưa làm. Nguồn nói
   `"mười hai phẩy sáu mươi sáu"` → parse máy móc → `12.66`; LLM ghi `"12,66"` → khớp. Lệch
   thì cảnh báo. [`date_grounding.py`](../../../src/agents/date_grounding.py) đã đọc được số
   tiếng Việt dạng chữ cho ngày tháng — mở rộng sang số lượng/tiền là cùng kỹ thuật.
   Chi tiết giới hạn của cách này: xem §1.7.

`validate_fact_evidence()` vẫn chỉ kiểm `segment_id` có tồn tại, không đụng nội dung quote —
và **đó là đúng**, vì so chuỗi thô sẽ loại nhầm 13/16 quote hợp lệ.

### 1.7 Số tiếng Việt nói tắt — ranh giới của parser tất định *(mới)*

Ví dụ kinh điển trong đàm phán: **"hai tỷ ba"**.

| Cách đọc | Giá trị | Khi nào đúng |
|---|---|---|
| "hai tỷ ba" (nói tắt) | 2.300.000.000 | Thông dụng nhất — "ba" điền vào hàng kế tiếp |
| "hai tỷ **linh** ba" | 2.000.000.003 | Có "linh"/"lẻ" đánh dấu bậc bị bỏ qua |
| "hai tỷ ba **trăm triệu**" | 2.300.000.000 | Nói đủ, không mơ hồ |

Tiếng Việt **có** dấu hiệu phân biệt: `linh`/`lẻ`. Nên phần lớn ca là giải được. Rủi ro thật
nằm ở chỗ **ASR nuốt mất "linh"** — lúc đó `2.000.000.003` thành `2.300.000.000`, lệch 100 lần.

Nhưng: một hợp đồng trị giá 2.000.000.003 đồng là chuyện không có thật. Nên rủi ro thực tế
thấp — miễn là parser **biết tự nhận là mình không chắc** thay vì đoán.

> **Đây mới là giá trị của parser tất định.** Nó không thông minh hơn LLM. Ưu thế duy nhất
> của nó là **nói được "tôi không chắc"** — điều LLM về cấu trúc không làm (nó luôn trả một
> con số, với `confidence` 1.0 như §1.4 đã đo).

Thiết kế đúng: parser trả **ba** kết quả — `giá trị` / `MƠ HỒ` / `không phải số`. Gặp `MƠ HỒ`
ở trường quan trọng của hợp đồng thì **để trống và hỏi người dùng**, đúng nguyên tắc "thiếu là
trạng thái bình thường" ở §2.5.

Điều không kỹ thuật nào sửa được: nếu **chính người nói** đã mơ hồ, hệ thống phải **phơi bày**
sự mơ hồ đó ra, không phải tự chọn một cách hiểu.

### 1.6 `due_date` bị SUY DIỄN, tạo ra độ chính xác không có thật — ✅ **ĐÃ SỬA 2026-08-13**

> **Trạng thái: đã vá, và đã nâng cấp thêm một lần (2026-08-14).** Bản vá đầu (2026-08-13)
> xoá `due_date` khi không nói rõ. Bản hiện tại **không xoá nữa** — tách logic sang
> [`QuantitativeValidator`](../../../src/agents/nodes/fact_extractor.py) (Tier 1 của
> `FactValidator`, xem §1.4): **giữ nguyên** giá trị suy diễn làm gợi ý, gắn
> `needs_review=True` + `confidence=0.5`, chặn khỏi RAG tới khi người dùng duyệt qua
> `PATCH /facts/{id}`. `validate_fact_evidence()` giờ CHỈ kiểm cấu trúc (mã đoạn, type,
> content rỗng) — không còn chạm tới `due_date`/`needs_review`/`confidence`.
> [`src/agents/date_grounding.py`](../../../src/agents/date_grounding.py) (việc kiểm ngày có
> **nói rõ** hay không, đọc được cả dạng chữ lẫn chữ số) không đổi. Test:
> `tests/test_agents/test_date_grounding.py` (24 ca) + `test_fact_validator.py` (Tier 1).
> Dòng bịa duy nhất trong DB đã được dọn. Phần mô tả dưới đây giữ lại làm hồ sơ vấn đề.

Prompt ghi rõ: *"không suy ra ngày nếu họp không nói"*. Dữ liệu thật cho thấy **điều đó không
được tuân thủ**:

```
NGUỒN (text_raw) : "phấn đấu trong quý hai năm hai ngàn không trăm hai mươi bảy
                    hoàn thành công trình"
content          : "...hoàn thành công trình cầu Ngọc Hồi trong quý hai năm 2027."
due_date         : 2027-06-30        ← không ai nói ngày này
```

Kiểm máy móc trên chính chuỗi nguồn:

| Câu hỏi | Kết quả |
|---|---|
| Nguồn có nói ngày 30/6/2027 (dạng chữ)? | **False** |
| Nguồn chỉ nói "quý hai năm 2027"? | **True** |

Đối chứng cho thấy đây không phải lỗi hệ thống ở mọi ca: fact "Hưng Yên… trước ngày
**ba mươi tháng sáu năm hai ngàn không trăm hai mươi sáu**" → `due_date = 2026-06-30` là
**đúng**, vì nguồn nói thẳng ngày. Vấn đề chỉ xảy ra khi nguồn nói **khoảng thời gian** thay
vì ngày cụ thể — và đúng lúc đó thì không có gì đánh dấu.

"Quý 2/2027" là một khoảng ba tháng. Hệ thống biến nó thành **một ngày cụ thể**. `content`
vẫn giữ đúng chữ "quý hai", nhưng cột `due_date` — thứ mà Filler Agent sẽ đọc để điền vào ô
"Thời hạn hoàn thành" — mang một ngày **do LLM bịa ra**.

Với biên bản họp thì đây là phiền toái. Với hợp đồng, đó là **một mốc phạt hợp đồng mà không
bên nào từng đồng ý**. Và nó im lặng: `content` và `due_date` mâu thuẫn nhau nhưng không có
cảnh báo nào.

Chỉ 4/16 fact có `due_date`, và **1 trong 4 cái đó là ngày suy diễn** — tỉ lệ 25% trên mẫu
nhỏ, nhưng đủ để thấy đây không phải ca hiếm.

### 1.4 `facts.confidence` luôn = 1.0 — ✅ **ĐÃ SỬA 2026-08-14**

> **Trạng thái: đã vá.** [`FactValidator`](../../../src/agents/nodes/fact_extractor.py) chấm
> điểm theo 2 tầng độc lập:
>
> - **Tier 1** (`QuantitativeValidator`) — tất định, Python thuần, không LLM. Hiện chỉ có
>   `due_date` (trường định lượng duy nhất tồn tại thật). Không nói rõ → `confidence=0.5`.
> - **Tier 2** (`QualitativeCritic`) — LLM-as-a-Judge chấm "mức độ cam kết" cho
>   `decision`/`commitment` (1.0 đồng thuận / 0.5 đề xuất một phía / 0.2 giả định-bị bác bỏ).
>
> Cả hai tầng cùng chạy khi áp dụng → lấy **confidence thấp hơn**. **An toàn bắt buộc**: bất
> kỳ tầng nào chấm `dat=False` (confidence < 1.0) đều tự động `needs_review=True` — kể cả
> Tier 2, dù nó là LLM. Đây KHÔNG phải tuỳ chọn: xem §1.1 ngay dưới đây — dự án đã đo LLM tự
> kiểm thất bại 3/3 lần cho lớp lỗi tương tự, nên Tier 2 không được phép tự do quyết định gì
> vào RAG mà không qua `needs_review`. Test: `tests/test_agents/test_fact_validator.py`
> (16 ca, gồm ca "cả 2 tầng cùng áp dụng, lấy điểm thấp hơn"). Phần mô tả dưới đây giữ lại
> làm hồ sơ vấn đề.

Bản 1 suy luận từ code. Số đo lúc phát hiện (trước khi vá):

- [`_ghi_facts()`](../../../src/services/audio_pipeline_service.py) truyền **`confidence=1.0` cứng**
- Truy vấn Neon: `SELECT count(*) FROM facts WHERE confidence <> 1.0` → **0**
- `ExtractedFact` không có field confidence; Critic chỉ chấm `SummaryItem`, không chấm fact

> **Đây là vấn đề trực tiếp với thiết kế đã chốt.** "Trả những nội dung có khả năng để người
> dùng chọn" đòi hỏi **xếp hạng** ứng viên. Trước khi vá, mọi fact — kể cả cái có ngày bịa ở
> §1.6 — đều mang cùng một điểm 1.0. Danh sách không xếp hạng được thì chỉ là đẩy gánh nặng
> phán đoán sang user mà không cho họ thêm thông tin nào.

### 1.1 Lớp lỗi "hai giá trị đều hợp lệ" — đã thử bắt 3 lần, thất bại cả 3

[`critic.py:17-35`](../../../src/agents/nodes/critic.py) ghi lại ca thật: nói "OpenRouter" →
Curator viết "OpenAI". Ba cách đã thử, trượt cả ba (hỏi kèm trong prompt tầng 3; so ngữ âm
theo từ điển — báo nhầm 4/5 ca đúng; gọi LLM riêng — vẫn trượt vì hai tên chung tiền tố).

Kết luận của chính tài liệu: chống bằng **phòng** (glossary đầy đủ), **không phải bằng guard
agent**. Đề xuất chuyển đúng lớp lỗi đó sang tên đối tác, tên người ký, và con số — "hai tỷ
ba" vs "hai tỷ ba trăm triệu" đều là cụm hợp lệ.

Sơ đồ đặt niềm tin vào ô *"Critic Agent đối chiếu chéo chống ảo giác"*. Dự án **đã có bằng
chứng đo được rằng cách đó không hiệu quả**.

### 1.2 Critic tầng 2 so với bản ĐÃ BỊ SỬA SAI

`critic.py` tự thừa nhận: tầng 2 so quote với `text_cleaned` — *"nếu Curator sửa sai thì
Analyst chép trung thực cái sai đó, tầng 2 vẫn khớp 100% và cho qua"*. Với hợp đồng, "khớp
với bản đã sai" là xác nhận vô giá trị.

### 1.5 Một block lỗi = mất trắng, im lặng

Vẫn nguyên: `except Exception: logger.warning(...); return []` cho mỗi block
([fact_extractor.py:243](../../../src/agents/nodes/fact_extractor.py)). Node cha cũng nuốt lỗi
để không chặn Analyst — đúng cho tóm tắt, nhưng với hợp đồng thì **một block 7–8 phút chứa
đúng điều khoản quan trọng có thể biến mất mà không ai biết**.

Người rà thấy ô trống sẽ tưởng "cuộc họp không nói", chứ không nghĩ "LLM lỗi".

---

## 2. Nhóm lỗi CẤU TRÚC — dữ liệu không có hình dạng của hợp đồng

### 2.1 `ExtractedFact` không có chỗ cho giá trị hợp đồng

Schema không đổi sau merge: `type`, `topic`, `content` (văn xuôi), `owner_name`, `due_date`,
`evidence`. **Không có**: số tiền, đơn vị tiền tệ, %, ngày hiệu lực, bên A/bên B, điều kiện.

Dữ liệu thật xác nhận: mọi con số nằm chìm trong `content` — *"giải phóng mặt bằng **12,66
héc ta** đất nông nghiệp"*, *"xóa bỏ hoàn toàn **231 chợ cóc**"*. Filler Agent sẽ phải parse
lại văn xuôi tiếng Việt bằng LLM lần nữa để moi số ra: thêm một tầng sai số, và là tầng
**không có evidence nào ràng buộc**.

*(Lưu ý về mẫu: 16 fact hiện có đến từ bản tin thời sự về hạ tầng đô thị, không phải đàm phán
thương mại. Trong mẫu này **không có một con số tiền nào** — nên chưa thể đánh giá được chất
lượng trích xuất giá trị tiền tệ. Cần transcript đàm phán thật mới kết luận được.)*

### 2.2 Đúng MỘT ô ngày — và nó đang bị suy diễn

`due_date` là ô ngày duy nhất, ISO, sai định dạng thì xoá âm thầm. Hợp đồng cần tối thiểu:
ngày ký, ngày hiệu lực, ngày hết hạn, các mốc thanh toán. Xem thêm §1.6 về việc ô này đang
chứa ngày bịa.

### 2.3 Lệch schema — đã gỡ được 1/3

| Extractor trả | Bảng `facts` | Trạng thái |
|---|---|---|
| `evidence` | → `citations` | ✅ **ĐÃ GỠ** — `_ghi_citation()` ghi thật, 16/16 fact có citation |
| `owner_name` (`"anh Tiến"`) | `owner_user_id: UUID` | ❌ Vẫn rơi. Writer ghi thẳng `owner_user_id=None`, docstring xác nhận *"không map tên sang user"*. Đo: **0/16 fact có owner_user_id** |
| `topic` | *(không có cột)* | ❌ Vẫn rơi hoàn toàn |

`topic` mất là đáng tiếc cho tính năng hợp đồng: đó chính là nhãn chủ đề dùng để nhóm fact
theo điều khoản.

### 2.4 Mô hình pháp nhân — có thêm một mảnh nhỏ

`persons` giờ **có `user_id`** (thêm 2026-08-13, migration `b1d4c7e29f83`) nối danh tính
giọng nói với tài khoản web. Nhưng vẫn **không có**: mã số thuế, địa chỉ đăng ký, người đại
diện theo pháp luật, chức danh, tài khoản ngân hàng. `organizations`/`departments` đã chủ
động bỏ.

### 2.5 Hệ quả: nhánh "Thiếu" là MẶC ĐỊNH, không phải ngoại lệ

Điểm quan trọng nhất về thiết kế sản phẩm, và dữ liệu thật càng củng cố.

Liệt kê các trường của một hợp đồng rồi hỏi *"cuộc họp có nói ra không"*: tên pháp nhân đầy
đủ, MST, địa chỉ, người đại diện, chức vụ, số tài khoản, luật áp dụng, cơ quan giải quyết
tranh chấp, điều khoản phạt, bất khả kháng… **Gần như không cái nào.** 16 fact thật hiện có
không chứa một trường nào trong số đó.

Sơ đồ vẽ `Check{Đủ thông tin?}` như ngã rẽ cân bằng. Thực tế rẽ sang "Thiếu" gần 100% số lần.
**Thiết kế nên xoay quanh "thiếu là trạng thái bình thường".**

### 2.6 Fact cắt theo block 7–8 phút, không merge xuyên block

MAP theo block, REDUCE chỉ dedupe bằng so chuỗi chính xác. Một điều khoản bàn vắt qua ranh
giới block sinh 2 fact rời rạc, có thể mâu thuẫn. Đàm phán hợp đồng **liên tục quay lại điều
khoản cũ** — đúng kiểu hội thoại mà cắt block làm hỏng nhất.

---

## 3. Nhóm lỗi NỀN MÓNG — chưa đo, chưa biết đang đứng trên gì

| Vấn đề | Trạng thái |
|---|---|
| **WER chưa từng đo** | `scripts/eval_wer.py` có sẵn, dataset ViMD tách theo vùng miền, [11 §1b](11-han-che-va-huong-mo-rong.md) **vẫn không có một con số nào** |
| **Chưa có bộ eval cố định** | [08 §2](08-chat-luong-va-rui-ro.md) yêu cầu 15–20 transcript có đáp án tay — **vẫn chưa dựng**, không có thư mục eval nào |
| **DeepSeek không tất định kể cả `temperature=0`** | `PIPELINE.md` §6, đã đo ở Curator. Cùng cuộc họp chạy 2 lần ra 2 bản khác nhau |
| **Trích dẫn thô ~32 giây/đoạn** | [11 §6](11-han-che-va-huong-mo-rong.md). Muốn nghe lại xác nhận từng con số thì mỗi trường phải nghe nửa phút |
| **Chưa có thư viện sinh docx/pdf** | Pha 4 chưa có công cụ |
| ~~`facts.tsv` chưa có trigger~~ | ✅ Đã có (migration `b4d7e9a18c53`) |
| ~~Chưa có embedding cho fact~~ | ✅ Đã có, 16/16 fact có vector |

Bộ eval cố định giờ **cấp thiết hơn bản 1**: đã có pipeline chạy thật, nhưng vẫn không trả
lời được "điền đúng bao nhiêu %". §1.3 và §1.6 chỉ lộ ra vì tôi truy vấn tay 16 dòng — một
bộ eval sẽ bắt được chúng tự động.

---

## 4. Nhóm lỗi VỀ BẢN CHẤT — không sửa bằng kỹ thuật được

### 4.1 Lời nói trong họp không phải điều khoản hợp đồng

Người ta trong họp nói **xấp xỉ**, đổi ý giữa câu, mặc cả, nói "khoảng", "phấn đấu". Dữ liệu
thật minh hoạ đúng điều này: *"**phấn đấu** trong quý hai năm 2027 hoàn thành"* — "phấn đấu"
là ngôn ngữ của mục tiêu, không phải cam kết ràng buộc. Fact Extractor xếp nó thành
`commitment` kèm hạn chót cụ thể.

**Quyết định trong họp ≠ điều khoản ràng buộc pháp lý.** Một câu nói không phải đề nghị giao
kết + chấp nhận đề nghị. Khoảng cách đó là chỗ mọi tranh chấp hợp đồng phát sinh.

### 4.2 Có mặt trong cuộc họp ≠ có thẩm quyền ký

Người nói "chốt 2 tỷ" có thể không có quyền quyết định tài chính. Hệ thống không mô hình hoá
thẩm quyền.

### 4.3 Matcher Agent chọn nhầm mẫu = sai toàn tập nhưng trông hoàn hảo

Chọn nhầm NDA thay vì hợp đồng dịch vụ thì mọi thứ phía sau vẫn chạy trơn tru, ra văn bản
đúng định dạng, **sai hoàn toàn bản chất**. Không nên để AI tự quyết — **user chọn mẫu, AI
chỉ gợi ý**.

### 4.4 Parser Agent cho format tuỳ ý là bài toán riêng

docx có bảng, merge cell, placeholder đủ quy ước (`{{ten}}`, `[TÊN]`, `……………`). Bài toán độc
lập, khó, repo chưa có gì.

### 4.5 Không có tính bất biến để truy vết

`PIPELINE.md` §2: Curator **mutate `Segment.text_cleaned` tại chỗ**. Với hợp đồng cần chứng
minh "giá trị này lấy từ câu nào, lúc mấy giờ" và **bản ghi đó không đổi về sau**. Kiến trúc
hiện tại không đảm bảo — và §1.3 làm nó tệ hơn: `citations.quote` lưu bản LLM viết lại, nên
ngay cả bản ghi trích dẫn cũng không phải nguồn gốc.

---

## 5. Bốn điều nên đổi ngay trong sơ đồ

1. **Bỏ chữ "Hoàn chỉnh" ở đầu ra.** Kể cả khi đủ trường, đầu ra vẫn là **bản nháp** đóng dấu
   DRAFT. Chữ "hoàn chỉnh" mời người ta ký.

2. **Trích xuất, không sinh, cho các trường quan trọng.** Tiền/tên/ngày phải là **copy nguyên
   văn** kèm `segment_id` + quote **đã verify bằng Python**. Không có trích dẫn khớp thì **để
   trống, không đoán**. §1.3 cho thấy nếu không ép ở tầng code thì prompt nói gì cũng vô ích.

3. **Không để LLM chuẩn hoá ngày.** Giữ nguyên chuỗi người ta nói ("quý 2/2027", "30 ngày kể
   từ ngày ký") và để **người dùng chọn ngày cụ thể**. Nếu vẫn muốn tự chuyển thì phải đánh
   dấu rõ là giá trị suy diễn và không được xếp cùng hạng với ngày nói thẳng (§1.6).

4. **Validate bằng Python, không bằng LLM.** Tiền/ngày/MST/số tài khoản có luật rõ ràng — dùng
   validator tất định. Dự án đã theo triết lý này (`PIPELINE.md` §0: *"verification là Python
   thuần"*; Highlighter reduce 100% Python). **Đừng thêm "Critic Agent kiểm tra tính pháp
   lý"** — §1.1 là bằng chứng đo được rằng LLM tự kiểm không ăn thua.

---

## 6. Điều kiện cần trước khi khởi động

| # | Điều kiện | Trạng thái | Vì sao chặn |
|---|---|---|---|
| 1 | Nối Fact Extractor vào pipeline | ✅ **XONG** | — |
| 2 | Ghi `evidence` sang `citations` | ✅ **XONG** | — |
| 3 | **Verify quote sau khi CHUẨN HOÁ cả hai vế** (bỏ dấu câu, quy số về một dạng) rồi mới so | ⚠️ Chưa có. **KHÔNG** copy nguyên cách của Critic tầng 2 — so chuỗi thô loại nhầm 13/16 quote hợp lệ | Bước LLM chuẩn hoá số/ngày hiện không ai đối chiếu — §1.3 |
| 4 | **Không tự suy diễn `due_date`** | ✅ **XONG** — `date_grounding.py`, 24 test | — |
| 5 | Chấm `confidence` cho fact | ✅ **XONG** — `FactValidator` Tier 1+2, `PATCH /facts/{id}` duyệt trả về 1.0 | — |
| 6 | Đo WER theo vùng miền | ❌ Chưa có số | Không biết sai số đầu vào |
| 7 | Bộ eval cố định 15–20 transcript | ❌ Chưa dựng | Cách duy nhất trả lời "điền đúng bao nhiêu %" |
| 8 | Tách câu bằng `word_timestamps` | ❌ | Người rà cần nghe đúng câu, không phải 30 giây |
| 9 | Mô hình pháp nhân (MST, địa chỉ, người đại diện) | ⚠️ Mới có `persons.user_id` | Phần lớn trường hợp đồng không nằm trong lời nói |
| 10 | Báo lỗi block thất bại ra tới UI | ❌ | "Thiếu im lặng" là chế độ hỏng nguy hiểm nhất |

**Điều kiện 3 và 4 là mới trong bản này, và cả hai đều là lỗi đang chạy trong production** —
khác với các điều kiện còn lại vốn chỉ là "chưa làm". Chúng ảnh hưởng cả tính năng biên bản
họp hiện tại, không riêng gì hợp đồng.

---

## Kết luận

**Đã tiến bộ thật.** Pha 2 chạy được: fact vào DB, có citation, có embedding, có full-text,
RAG có ACL đúng. Bản 1 viết "ô trống" — giờ không còn đúng, và đó là công sức đáng ghi nhận.

**Chất lượng trích xuất tốt hơn tôi dự đoán ở bản 1.** Kiểm tay 16 fact: nội dung trung thực
với nguồn, quote đúng câu, số liệu chuyển đổi chính xác (`mười hai phẩy sáu mươi sáu` →
`12,66`). Không tìm thấy ca bịa đặt nào.

**Một lỗi thật, đo được — và đã sửa xong.** `due_date` bị suy diễn khi nguồn nói **khoảng
thời gian** thay vì ngày cụ thể ("quý 2/2027" → `2027-06-30`, im lặng, mâu thuẫn với chính
`content`). Đã vá bằng [`date_grounding.py`](../../../src/agents/date_grounding.py) — Python
thuần, không thêm lượt gọi LLM. Xem §1.6.

Còn lại: `confidence` phẳng 1.0 (16/16) khiến tính năng "danh sách ứng viên để người dùng
chọn" **vẫn chưa dùng được** — mọi ứng viên cùng một điểm, không xếp hạng được.

Ba trục đánh giá:

- **Dữ liệu** — vẫn là điểm yếu lớn nhất: `facts` không có hình dạng dữ liệu hợp đồng (không
  tiền, một ô ngày, không pháp nhân). Không thay đổi so với bản 1.
- **Độ tin cậy** — **tốt hơn bản 1 đánh giá**, nhưng vẫn thiếu hai thứ: cơ chế chấm điểm, và
  một tầng đối chiếu bước LLM chuẩn hoá số/ngày.
- **Bản chất** — không đổi: *"phấn đấu trong quý hai"* — ngôn ngữ của mục tiêu — bị ghi thành
  `commitment` có hạn chót, ngay trong dữ liệu thật.

Tin tốt: điều kiện 3 và 5 còn lại cũng **sửa được bằng Python thuần** (điều kiện 4 vừa xong là bằng chứng), không cần thêm agent, không tốn
thêm lượt gọi LLM — đúng triết lý dự án đang theo. Nên làm sớm vì chúng đang ảnh hưởng tính
năng biên bản họp hiện tại, độc lập với việc có làm hợp đồng hay không.

> **Bài học về chính tài liệu này.** Bản nháp đầu kết luận "quote là bằng chứng giả" từ một
> phép đo sai — so với `text_cleaned` (NULL cả 16 dòng) và coi "không khớp chuỗi" là "bịa".
> Đúng lớp lỗi mà §1.1 cảnh báo: một kết luận nghe hợp lý, có vẻ có số liệu, nhưng sai gốc.
> Chỉ phát hiện được khi in cặp quote ↔ nguồn ra đọc bằng mắt. Đây chính là lý do
> **điều kiện 7 (bộ eval cố định) đáng giá hơn mọi guard tự động**.

---

## Đọc tiếp

- [11 — Hạn chế & hướng mở rộng](11-han-che-va-huong-mo-rong.md) — §4 điền biểu mẫu, §6 độ mịn transcript
- [08 — Chất lượng & Rủi ro](08-chat-luong-va-rui-ro.md) — bộ đánh giá cố định
- [`src/agents/PIPELINE.md`](../../../src/agents/PIPELINE.md) — hạn chế đã đo của từng agent
- [Về mục lục](../ARCHITECTURE.md)
