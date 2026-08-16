# 11 — Hạn chế hiện tại & hướng mở rộng

> Ghi nhận các hạn chế của hệ thống xử lý biên bản cuộc họp, kèm **nguyên nhân gốc đã truy được trong code**, và phác thảo hướng mở rộng cho giai đoạn tiếp theo.
>
> **Trạng thái tài liệu:** phân tích, **chưa benchmark**. Chỉ mục [Số đo thật](#số-đo-thật) là số đã đo; mọi con số tăng tốc khác đều là *ước lượng chưa kiểm chứng* và được ghi rõ như vậy.
>
> Liên quan: [07 — Lộ trình triển khai](07-lo-trinh-trien-khai.md) · [03 — Trích dẫn nguồn](03-trich-dan-nguon.md) · [`.claude/claude.md`](../../../.claude/claude.md)

---

## Tóm tắt cho người vội

Bản ghi nhận ban đầu nêu 4 hạn chế. Sau khi đối chiếu với code, có **ba điều làm thay đổi cách xử lý**:

| | Phát hiện | Hệ quả |
| :--- | :--- | :--- |
| 1 | "Chạy chậm" và "treo mãi không xong" là **hai vấn đề khác nhau**, nguyên nhân riêng biệt | Gộp lại sẽ sửa nhầm chỗ |
| 2 | Cá nhân hoá (§3) **gần như đã có đủ hạ tầng** — thiếu đúng một mắt xích | Rẻ hơn nhiều so với vẻ ngoài |
| 3 | Nhận diện giọng (§2) **đắt hơn vẻ ngoài** và bị §1 chặn | Nên làm sau §3, dù đánh số trước |

Vì vậy **thứ tự làm hợp lý không trùng thứ tự đánh số** — xem [Thứ tự đề xuất](#thứ-tự-đề-xuất).

---

## Số đo thật

Đo trên một file MP3 thật của người dùng, job `e1ee8529`:

| Hạng mục | Giá trị |
| :--- | :--- |
| Độ dài audio | **288 giây** (4.8 phút) |
| Kết quả | `done`, **9 đoạn** transcript |
| RSS tiến trình lúc chạy | **1.27 GB** (model đã nạp thật) |
| CPU khi đang nhận dạng | **~90%** — tức khoảng **1 lõi trên 8** |
| Model trên đĩa | 3.1 GB (`diepho/PhoWhisper-medium-ct2`) |
| Thời gian xử lý | ~5-6 phút ≈ **1× thời gian thật** |

> Con số "1 lõi trên 8" là chi tiết quan trọng nhất ở bảng này — xem [§1b](#1b--inference-chậm-thật).

---

## Cấu hình liên quan (để tra nhanh)

| Nơi | Nội dung |
| :--- | :--- |
| [`src/config.py:48-55`](../../../src/config.py) | `PhoWhisper-medium-ct2`, `device=cpu`, `int8`, `beam_size=5`, `denoise=off` |
| [`transcription.py:92,99,100`](../../../src/services/transcription.py) | `WhisperModel(...)` gọi **không truyền `cpu_threads`** |
| [`transcription.py:247-253`](../../../src/services/transcription.py) | `vad_filter=True`, `beam_size=5`, `word_timestamps=True` |
| [`transcription.py:347-353`](../../../src/services/transcription.py) | **Bản thứ hai** của cùng bộ tham số, trong `transcribe_array()` (mic trực tiếp) |
| [`transcription.py:267+`](../../../src/services/transcription.py) | `_collect_segments()` — dùng `words` **chỉ để nắn `start`/`end`** |
| `.claude/claude.md` §5.1 | Quy định chia file 10-15 phút → **chưa implement** |
| `.claude/claude.md` §8 | "RQ hay Celery" → **vẫn đang mở** |

> **Bẫy khi sửa:** tham số `model.transcribe()` xuất hiện ở **hai** chỗ (dòng 247 và 347). Sửa một chỗ rồi tưởng xong là lỗi dễ mắc.

---

## §1 — Tốc độ nhận dạng giọng nói (STT)

**Ghi nhận ban đầu:** *"Mô hình PhoWhisper đang có tốc độ xử lý rất chậm. File MP3 15 phút chạy mất rất nhiều thời gian và thường xuyên trong tình trạng treo, chạy mãi chưa xong."*

Đây thực chất là **hai vấn đề khác nhau bị gộp làm một**. Tách ra mới sửa đúng chỗ.

### 1a — Job chết âm thầm

*Đây mới là nguyên nhân thật của "treo, chạy mãi chưa xong".*

**Thực trạng.** Hai bước AI (STT và tóm tắt) chạy bằng `BackgroundTasks` của FastAPI — tức là **nằm bên trong tiến trình web**. Server tắt hay khởi động lại (Ctrl+C, `--reload` khi sửa code, deploy) thì task chết ngay lập tức, nhưng dòng trong DB vẫn nằm nguyên ở `processing`.

**Hậu quả dây chuyền:**

- Giao diện đọc `status = processing` rồi quay vòng **vô tận** — trông y hệt như đang chạy rất lâu.
- Nút bấm bị khoá, API trả 400, vì cả hai đều tưởng job đang chạy dở.
- Người dùng **không có cách nào cứu**, phải sửa tay trong DB.

**Bằng chứng.** Tại thời điểm khảo sát có 2 job kẹt ở `processing` từ 05:12 và 10:28, trong khi tiến trình web mới khởi động lúc 17:55 và RSS chỉ 75 MB — tức model PhoWhisper **chưa từng được nạp** trong tiến trình đó. Không có gì đang chạy cả.

**Đã vá tạm.** `danh_dau_job_mo_coi()` trong [`audio_pipeline_service.py`](../../../src/services/audio_pipeline_service.py) — lúc server khởi động, mọi job còn `processing` chắc chắn là rác của lần trước (vì `BackgroundTasks` không sống qua restart), nên đánh dấu lỗi kèm lời nhắc bấm lại.

> Đây là **băng dán, không phải cách sửa**. Nó chỉ dọn xác sau khi việc đã hỏng. Cách sửa thật là hàng đợi riêng tiến trình — xem [§5](#5--chưa-có-hàng-đợi-thật-phát-hiện-thêm).

### 1b — Inference chậm thật

**Thực trạng.** 288 giây audio mất ~5-6 phút xử lý, tức **≈1× thời gian thật**. Suy ra file 15 phút mất 15-20 phút — khớp chính xác với mô tả ban đầu.

**Nguyên nhân gốc.** Bốn thứ cộng dồn, xếp theo **rủi ro chất lượng tăng dần**:

| # | Đòn bẩy | Vì sao chậm | Đánh đổi |
| :-- | :--- | :--- | :--- |
| 1 | **`cpu_threads` không được đặt** | `WhisperModel()` ([dòng 92, 99, 100](../../../src/services/transcription.py)) không truyền tham số này, CTranslate2 tự chọn rất dè dặt. Đo được **~1 lõi/8** | **Không ảnh hưởng chất lượng.** Làm trước tiên |
| 2 | **`word_timestamps=True`** | Thêm một lượt căn chỉnh cross-attention cho từng đoạn | Không đổi nội dung chữ. Nhưng xem [§6](#6--độ-mịn-transcript-làm-hỏng-trích-dẫn-phát-hiện-thêm) trước khi tắt |
| 3 | **`beam_size=5`** | Dò 5 nhánh thay vì 1 | Nhanh rõ, chính tả kém đi chút. Comment sẵn trong `config.py` đã ghi: *"beam 1 = nhanh nhất; 2 = cân bằng; 5 = chậm, chính xác hơn chút"* |
| 4 | **Model `medium` (769M)** | To nhất trong các lựa chọn khả dĩ trên CPU | Nhanh nhất nếu đổi, **nhưng rủi ro chất lượng cao nhất** — đây là tiếng Việt có giọng địa phương, đúng lý do chọn PhoWhisper. `config.py` đã ghi sẵn lựa chọn thay thế: `diepho/PhoWhisper-small-ct2` |

#### Đánh đổi chất lượng ở đây **đo được**, không phải cảm tính

Dự án **đã có sẵn** [`scripts/eval_wer.py`](../../../scripts/eval_wer.py) — đo WER trên dataset **ViMD**, tách theo vùng miền (`North` / `Central` / `South`), chính là tập mà `.claude/claude.md` §5.1 giao cho phần fine-tune PhoWhisper:

```bash
python scripts/eval_wer.py --region Central --n 8
```

Nghĩa là với đòn bẩy #3 và #4 — hai cái duy nhất có rủi ro chất lượng thật — **không cần đoán**. Chạy WER trước/sau, theo từng vùng miền, sẽ trả lời được câu hỏi *"nhanh gấp đôi thì mất bao nhiêu độ chính xác, và mất ở giọng vùng nào"*.

> Đây là lý do các đòn bẩy được xếp theo rủi ro tăng dần: #1 và #2 **không đổi chất lượng** nên cứ làm; #3 và #4 thì **đo rồi mới quyết**.

**Hai yếu tố ngoài tham số:**

- **Chưa chia file song song.** `.claude/claude.md` §5.1 quy định cắt 10-15 phút mỗi đoạn để giảm tải RAM và chạy song song — **chưa implement**, hiện cả file vào một lần gọi.
- **Trần phần cứng là có thật.** Render **không có GPU instance** (§9.1 claude.md). Tối ưu CPU có giới hạn, không thể tối ưu vô hạn. Nếu yêu cầu nghiệp vụ đòi nhanh hơn mức CPU cho phép thì đó là **quyết định hạ tầng**, không phải quyết định code.

**Phụ thuộc.** Cần [§1a](#1a--job-chết-âm-thầm) xong trước — không thể đo tin cậy nếu job cứ chết giữa chừng.

---

## §2 — Nhận diện và ghi nhớ giọng nói người cũ

**Yêu cầu nghiệp vụ:** *hệ thống nhận diện được giọng của người đã từng họp; nhãn tên và vai trò do Thư ký lưu lại, hệ thống dựa vào đó tự động định danh ở các cuộc họp sau.*

**Đây là mở rộng scope thật, không phải thiếu sót.** [`docs/database/transcript_segments.md`](../../database/transcript_segments.md) ghi rõ: với file MP3 upload thì `speaker_label` **luôn NULL**, vì một luồng audio đã trộn sẵn thì không tách được ai nói — Phase 1 cố ý không làm speaker diarization.

### Hai bài toán khác nhau, hay bị nhầm là một

| | Diarization | Định danh |
| :--- | :--- | :--- |
| Trả lời câu hỏi | *"Ai nói lúc nào?"* (Người A, Người B…) | *"Người A này là ai trong hệ thống?"* |
| Công cụ | pyannote.audio hoặc tương đương | Speaker embedding (ECAPA-TDNN, 192 chiều) + so độ tương đồng |
| Đầu ra | Nhãn ẩn danh + mốc thời gian | `speaker_user_id` trỏ về `users` |

Làm được §2 phải có **cả hai**. Bỏ bước một thì không biết cắt giọng ở đâu để mà so.

### Tận dụng được gì

| Đã có | Dùng vào việc gì |
| :--- | :--- |
| `pgvector` **đã bật** trên Neon | Lưu và so vân giọng |
| `transcript_segments.speaker_label` / `speaker_user_id` | Cột đã sẵn, đúng chỗ để ghi kết quả |
| `user_profiles.role_note` | Đúng chỗ để lưu **"vai trò"** mà Thư ký gán |

### Cần làm mới

- **Bảng lưu vân giọng.** Embedding speaker là **192 chiều**, khác hẳn `facts.embedding` **1024 chiều** của BGE-M3 (`EMBEDDING_DIM` tại [`ai_memory.py:30`](../../../src/db/models/ai_memory.py)). Phải là bảng/cột riêng, **không dùng chung**.
- **Vòng lặp Thư ký.** Thư ký sửa nhãn sai → chính bản sửa đó thành dữ liệu ghi danh lại cho lần sau. Đây là phần biến tính năng từ "đoán một lần" thành "càng dùng càng đúng", và cũng là phần dễ bị bỏ quên nhất.

### Rủi ro chính

Diarization **cũng chạy trên CPU và cũng nặng**. Nó **cộng dồn** lên một pipeline STT vốn đã ≈1× thời gian thật. Cắm §2 vào trước khi giải quyết §1 sẽ khiến file 15 phút mất còn lâu hơn nữa.

**Phụ thuộc: §1 (cả 1a lẫn 1b).**

---

## §3 — Cá nhân hoá nội dung tóm tắt

**Yêu cầu nghiệp vụ:** *trả về bản tóm tắt theo đúng định dạng, mức độ chi tiết và phong cách mà từng người dùng mong muốn.*

**Không phải xây mới — hạ tầng đã nằm sẵn, thiếu đúng một mắt xích.**

| Thành phần | Trạng thái |
| :--- | :--- |
| Bảng `user_profiles` (`role_note`, `interests`, `tone`) | **Có thật trên Neon**, model tại [`ai_memory.py:121`](../../../src/db/models/ai_memory.py) — **chưa có dòng nào** |
| Bảng `facts` + `embedding` + `tsv` | **Có thật**, [`ai_memory.py:81,116`](../../../src/db/models/ai_memory.py) — **luôn rỗng** |
| Thiết kế `Personalizer` | **Đã viết sẵn**: [`docs/database/user_profiles.md`](../../database/user_profiles.md), roadmap [bước 12](07-lo-trinh-trien-khai.md) |
| Node `fact_extractor` | ❌ **KHÔNG tồn tại** — `src/agents/nodes/` chỉ có `curator`, `analyst`, `critic`, `highlighter` |

**Mắt xích thiếu chính là dòng cuối:** `facts` luôn rỗng vì chưa ai trích xuất fact. Có Fact Extractor rồi thì Personalizer chỉ còn là:

```
FACTS (lọc owner_user_id = tôi)  +  USER_PROFILES (tone, role_note)  →  Personalizer diễn đạt lại
```

— đúng như `user_profiles.md` đã thiết kế, không cần hạ tầng mới.

### Hai ràng buộc kiến trúc bắt buộc

**1. Render lúc đọc, theo từng người — không ghi đè.**
Một audio job có **nhiều người đọc với sở thích khác nhau**. Nếu cá nhân hoá ghi thẳng vào `summary_items` thì người sau ghi đè người trước, vì bảng đó dùng chung cho cả job. Cá nhân hoá phải xảy ra **lúc đọc**, theo `user_id` của người đang xem.

**2. Không được phá trích dẫn nguồn.**
Trích dẫn là bất biến cốt lõi của dự án ([03 — Trích dẫn nguồn](03-trich-dan-nguon.md)). Cá nhân hoá chỉ được đổi **cách diễn đạt**, không được đổi **nội dung đã có bằng chứng**. Cách an toàn: giữ nguyên đầu ra có cấu trúc của Analyst/Critic, thêm một bước diễn đạt lại phía trên — không sửa prompt Analyst theo sở thích từng người.

**Phụ thuộc: Fact Extractor.**

---

## §4 — Tự động điền biên bản theo biểu mẫu động *(Phase 2)*

**Yêu cầu nghiệp vụ (Phase 2):** *người dùng tải lên biểu mẫu biên bản của riêng họ; sau cuộc họp AI tự phân tích và điền nội dung đã bàn vào đúng các trường trong biểu mẫu.*

Giữ nguyên là **Phase 2**, đúng phạm vi đã chốt ở `.claude/claude.md`.

**Điểm đáng ghi để không làm lại từ đầu:** bảng `facts` với `FactType` — `DECISION` / `COMMITMENT` / `OPEN_QUESTION` / `RISK` / `INFO` — **chính là dạng trung gian đúng** để điền vào các trường biểu mẫu. Một biên bản họp về bản chất là: quyết định gì, ai nhận việc gì, còn treo gì, rủi ro gì.

Nghĩa là §4 **thừa hưởng trực tiếp Fact Extractor của §3**, không phải xây thêm tầng trích xuất riêng. Đây là lý do nên làm Fact Extractor sớm: nó phục vụ **cả §3 lẫn §4**.

---

## §5 — Chưa có hàng đợi thật *(phát hiện thêm)*

**Thực trạng.** `BackgroundTasks` đang gánh toàn bộ việc nặng. Bốn hệ quả:

| Vấn đề | Hậu quả cụ thể |
| :--- | :--- |
| Chết theo tiến trình web | Gốc của [§1a](#1a--job-chết-âm-thầm) |
| Không có retry | Lỗi mạng khi tải R2 = mất trắng, phải bấm lại tay |
| Không quan sát được | Không biết đang có bao nhiêu job, chạy tới đâu, hàng đợi dài bao nhiêu |
| Tranh CPU với chính server | Job STT ăn CPU làm chậm cả API đang phục vụ người khác |

**Đây là gốc của §1a, và sẽ càng đau khi thêm diarization ở §2** — lúc đó mỗi job ăn CPU gấp đôi.

Câu hỏi *"RQ hay Celery"* ở `.claude/claude.md` §8 vẫn đang để mở. **Cần chốt**, không để mở nữa — nó đang chặn §1 và §2.

---

## §6 — Độ mịn transcript làm hỏng trích dẫn *(phát hiện thêm)*

**Thực trạng.** 9 đoạn cho 288 giây ≈ **32 giây một đoạn**. Đó là cửa sổ ~30 giây thô của Whisper, không phải câu.

**Hậu quả.** `citations.start_ms`/`end_ms` trỏ vào một khối 30 giây. Tính năng *"bấm 🔊 nghe lại đúng đoạn"* ([roadmap bước 10](07-lo-trinh-trien-khai.md)) sẽ phát nguyên nửa phút thay vì đúng câu người ta nói — làm giảm giá trị của chính tính năng trích dẫn mà dự án lấy làm cốt lõi.

**Nghịch lý cần giải.** `word_timestamps=True` **đã tính mốc từng từ rồi** và đã trả giá thời gian cho việc đó, nhưng `_collect_segments()` ([dòng 267+](../../../src/services/transcription.py)) chỉ dùng kết quả để **nắn `start`/`end` của đoạn**, không dùng để tách câu. Tức là **đang trả tiền mà không lấy hàng**.

Hai hướng **ngược nhau**, phải chọn một:

| Hướng | Được | Mất |
| :--- | :--- | :--- |
| **Tắt** `word_timestamps` | Nhanh hơn (đòn bẩy #2 ở [§1b](#1b--inference-chậm-thật)) | Đoạn vẫn thô 30s, trích dẫn vẫn kém chính xác |
| **Dùng đúng** nó để tách câu | Trích dẫn chính xác tới câu, **không tốn thêm** — vì đã tính rồi | Không nhanh lên |

> Đây là chỗ §1 (tốc độ) và §6 (chất lượng trích dẫn) **xung đột trực tiếp**. Không có phương án thắng cả hai; phải quyết định ưu tiên.

---

## Thứ tự đề xuất

```
§5 hàng đợi thật ───┬── chặn ──> §1b  (không đo tin cậy được nếu job cứ chết giữa chừng)
                    └── chặn ──> §2   (diarization còn nặng hơn STT)

§1b tốc độ STT ─────────── chặn ──> §2, và chặn việc test mọi thứ khác
                                     (mỗi vòng thử mất 20 phút thì không lặp được)

Fact Extractor ─────┬── chặn ──> §3  Personalizer
                    └── chặn ──> §4  điền biểu mẫu
```

**Khuyến nghị: §1 → Fact Extractor → §3 → §2 → §4.**

**Vì sao đảo §2 xuống sau §3, dù bản ghi nhận đánh số ngược lại:**

- **§3 gần như miễn phí** — hạ tầng có sẵn, thiếu đúng một node, và cho ra kết quả nhìn thấy được ngay.
- **§2 đắt, rủi ro cao, và bị §1 chặn** — làm sớm thì vừa chậm vừa dễ hỏng.
- Làm §3 trước thì **có thứ demo được** trong lúc §1 còn đang tối ưu, thay vì chờ đợi không có gì.

---

## Phụ lục — còn tồn, ngoài phạm vi tài liệu này

Neon hiện có **4 bảng không thuộc model nào**: `meeting_rooms`, `meeting_sessions`, `meeting_session_participants`, `meeting_history`. Cấu trúc khác với `meetings` / `meeting_participants` / `meeting_notes` / `meeting_messages` mà nhóm đã thống nhất ([09 — Sơ đồ database](09-so-do-database.md)).

Nghi là nhánh LiveKit tạo thẳng lên DB không qua alembic. Đây là **xung đột schema thật**, cần bàn với người phụ trách phần đó — ghi lại ở đây để không quên, không xử lý trong phạm vi tài liệu này.
