"""Chuyển mẫu `.docx` dạng heuristic (dấu chấm `……`, `____`) thành mẫu Jinja2 thật.

VÌ SAO CẦN MODULE NÀY — lỗ hổng đo được 2026-08-19:
`DocumentExporter.xuat_docx` render bằng `docxtpl` (Jinja2), tức nó chỉ thay được
`{{field_key}}`. Mẫu heuristic không có biến Jinja nào — chỉ có dấu chấm — nên `render()`
không có chỗ ghi, trả lại file y nguyên và **mọi giá trị đã điền bị bỏ IM LẶNG**.
`PlaceholderScanner` có ghi vị trí (`PlaceholderHit.vi_tri`) nhưng `TemplateFieldParser`
vứt đi, và `template_fields` không có cột lưu vị trí ⇒ trước module này, đường ghi ngược
vào file KHÔNG TỒN TẠI.

CÁCH LÀM: ngay sau khi parse, thay đúng những đoạn dấu chấm đã được chấp nhận thành
`{{field_key}}` rồi lưu ra một object key RIÊNG. Bản gốc giữ nguyên (quyết định của Tech Lead
2026-08-19: không ghi đè, để hoàn tác được). Nhờ vậy toàn bộ đường xuất hiện có — `docxtpl`,
`Listing` cho trường `list`, watermark bản nháp — chạy nguyên vẹn, không phải sửa exporter.

KHÔNG gọi LLM. Vị trí lấy lại bằng cách chạy lại `PlaceholderScanner` trên **cùng** file:
scanner là hàm thuần, cùng đầu vào cho cùng kết quả, nên `hit_index` ghi lúc parse vẫn trỏ
đúng hit.
"""

from __future__ import annotations

import copy
from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from src.agents.nodes.placeholder_scanner import PlaceholderPosition, PlaceholderScanner
from src.core.logging import get_logger

logger = get_logger(__name__)

HAU_TO_BAN_JINJA = ".jinja.docx"

# Thẻ định dạng thuộc về NHÃN chứ không thuộc về giá trị. Khi biến phải chèn vào cùng run với
# nhãn ("I. THÀNH PHẦN THAM DỰ:"), giữ lại mấy thẻ này khiến giá trị điền ra bị in đậm/đổi màu
# như tiêu đề — đo được trên bản xuất thật 2026-08-26: cả danh sách người dự bị in đậm dính
# vào tiêu đề. Font chữ (`rFonts`) và cỡ chữ (`sz`) KHÔNG nằm trong danh sách này: hai thứ đó
# phải giữ, nếu không giá trị rơi về font mặc định của theme (Calibri) giữa một văn bản Times.
_THE_CUA_NHAN = (
    "rStyle", "b", "bCs", "i", "iCs", "u", "strike", "dstrike",
    "caps", "smallCaps", "color", "highlight", "vertAlign",
)
# Thẻ font/cỡ chữ cần bù từ style của paragraph khi run gốc không khai báo gì.
_THE_FONT = ("rFonts", "sz", "szCs")


def khoa_ban_jinja(storage_object_key: str) -> str:
    """Key của bản đã chuyển. Suy ra từ key gốc nên KHÔNG cần thêm cột DB."""
    return f"{storage_object_key}{HAU_TO_BAN_JINJA}"


def chuyen_sang_jinja(
    docx_bytes: bytes,
    key_theo_hit: dict[int, str],
    *,
    khoa_nhieu_dong: set[str] | None = None,
) -> bytes | None:
    """Thay đoạn dấu chấm của từng hit đã chấp nhận bằng `{{field_key}}`.

    `key_theo_hit`: chỉ số hit (theo thứ tự `PlaceholderScanner.quet`) -> `field_key`.
    Trả `None` nếu không thay được gì hoặc kết quả không mở lại được như file Word hợp lệ —
    gọi bên ngoài phải coi đó là "bỏ qua, dùng bản gốc", KHÔNG được ghi đè bằng file hỏng.
    """
    if not key_theo_hit:
        return None

    hits = PlaceholderScanner().quet(docx_bytes)
    cap: list[tuple[PlaceholderPosition, str]] = []
    for chi_so, field_key in key_theo_hit.items():
        if not (0 <= chi_so < len(hits)):
            logger.warning("Bỏ hit %s: ngoài phạm vi %s hit", chi_so, len(hits))
            continue
        cap.append((hits[chi_so].vi_tri, field_key))

    return chuyen_sang_jinja_theo_vi_tri(docx_bytes, cap, khoa_nhieu_dong=khoa_nhieu_dong)


def chuyen_sang_jinja_theo_vi_tri(
    docx_bytes: bytes,
    cap: list[tuple[PlaceholderPosition, str]],
    *,
    khoa_nhieu_dong: set[str] | None = None,
) -> bytes | None:
    """Như `chuyen_sang_jinja` nhưng nhận thẳng VỊ TRÍ, không qua `PlaceholderScanner`.

    `MinutesSectionScanner` (quét mục theo nhãn) tự biết vị trí của mình và không sinh
    `PlaceholderHit` nào — nó không đi tìm dấu chấm mà đi tìm nhãn mục, nên `hit_index` không
    có nghĩa với nó. Tách hàm ở đây để hai bộ quét dùng CHUNG một đường ghi ngược vào file
    thay vì mỗi bên tự dựng một bản `.docx` theo cách riêng.

    `khoa_nhieu_dong`: các `field_key` sẽ điền ra NHIỀU DÒNG (`field_type="list"`). Đoạn nhận
    chúng được bỏ căn đều — xem `_bo_can_deu`.
    """
    if not cap:
        return None

    document = Document(BytesIO(docx_bytes))

    # Gom theo từng paragraph rồi thay TỪ PHẢI SANG TRÁI: thay từ trái sẽ làm lệch mọi
    # offset phía sau trong cùng đoạn (2 ô trên một dòng là chuyện thường: "ngày …… tháng ……").
    theo_paragraph: dict[tuple, list[tuple[PlaceholderPosition, str]]] = {}
    o_bang_trong: list[tuple[PlaceholderPosition, str]] = []

    for vt, field_key in cap:
        if vt.start is None or vt.end is None:
            o_bang_trong.append((vt, field_key))
            continue
        khoa = (vt.table_index, vt.row, vt.col, vt.para_index)
        theo_paragraph.setdefault(khoa, []).append((vt, field_key))

    da_thay = 0
    for khoa, nhom in theo_paragraph.items():
        paragraph = _tim_paragraph(document, *khoa)
        if paragraph is None:
            continue
        for vt, field_key in sorted(nhom, key=_khoa_lui_dan, reverse=True):
            thay_bang = _bien_kem_khoang_cach(paragraph.text, vt.start, field_key)
            if _thay_trong_paragraph(paragraph, vt.start, vt.end, thay_bang):
                da_thay += 1
                if khoa_nhieu_dong and field_key in khoa_nhieu_dong:
                    _bo_can_deu(paragraph)

    for vt, field_key in o_bang_trong:
        if vt.table_index is None or vt.row is None or vt.col is None:
            continue
        try:
            o = document.tables[vt.table_index].cell(vt.row, vt.col)
        except (IndexError, KeyError):
            continue
        o.text = f"{{{{{field_key}}}}}"
        da_thay += 1

    if da_thay == 0:
        return None

    out = BytesIO()
    document.save(out)
    ket_qua = out.getvalue()

    # Mở lại để chắc chắn không sinh file hỏng — đây là thứ đứng giữa một bug ở trên và
    # một mẫu không dùng được của người dùng.
    try:
        Document(BytesIO(ket_qua))
    except Exception as exc:
        logger.warning("Bản .docx sau khi chuyển Jinja không mở lại được (%s) — bỏ qua", exc)
        return None

    logger.info("Chuyển mẫu sang Jinja: thay %s/%s vị trí", da_thay, len(cap))
    return ket_qua


def _bien_kem_khoang_cach(text: str, start: int, field_key: str) -> str:
    """`{{field_key}}`, thêm một khoảng trắng phía trước nếu chỗ điền dính ngay vào chữ.

    Mẫu Word đời thật rất hay viết chỗ điền sát chữ vì hàng dấu chấm tự nó đã tách ra nhìn:

        "Chủ trì (chủ tọa):........."   -> điền xong thành "Chủ trì (chủ tọa):Nguyễn Văn A"
        "kết thúc vào.... giờ"          -> "kết thúc vào11 giờ"

    Dấu chấm biến mất thì hai chữ dính vào nhau. Trong văn bản có hiệu lực pháp lý thì đó là
    lỗi trình bày thấy ngay.

    Chỉ xét ký tự NGAY TRƯỚC: mẫu nào đã có khoảng trắng hoặc tab thì giữ nguyên như tác giả
    mẫu đã canh, không chèn thêm. Phía sau không cần xử lý — chỗ điền luôn kết thúc ở cuối
    dòng hoặc trước một khoảng trắng sẵn có ("ngày.... tháng....").

    Đọc `text` TRƯỚC khi thay: vòng lặp gọi hàm này chạy từ phải sang trái nên mọi vị trí bên
    trái vẫn còn nguyên offset lúc được xét.
    """
    bien = f"{{{{{field_key}}}}}"
    if start > 0 and not text[start - 1].isspace():
        return f" {bien}"
    return bien


def _bo_can_deu(paragraph: Paragraph) -> None:
    """Bỏ căn đều hai bên cho đoạn sắp nhận giá trị nhiều dòng.

    Word KÉO GIÃN mọi dòng kết thúc bằng ngắt dòng thủ công (`<w:br/>`) khi đoạn căn đều — khác
    hẳn dòng cuối của một đoạn, vốn được để yên. `DocumentExporter` bọc trường `list` bằng
    `docxtpl.Listing`, tức mỗi dòng đều kết thúc bằng `<w:br/>`, nên một danh sách người dự bị
    dàn kín chiều ngang trang: "- SPEAKER_00" 12 ký tự trải hết 16cm (lỗi người dùng báo
    2026-08-26). Chỉ đụng tới đoạn CÓ giá trị nhiều dòng, phần còn lại của mẫu giữ nguyên
    căn lề người soạn đã chọn.
    """
    if paragraph.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT


def _khoa_lui_dan(muc: tuple[PlaceholderPosition, str]) -> int:
    """Key sắp xếp tách riêng thành hàm (ràng buộc OOP của dự án: không dùng `lambda`)."""
    return muc[0].start or 0


def _tim_paragraph(
    document: Document,
    table_index: int | None,
    row: int | None,
    col: int | None,
    para_index: int | None,
) -> Paragraph | None:
    """Định vị lại đúng paragraph mà scanner đã quét (thân bài hoặc trong ô bảng)."""
    if para_index is None:
        return None
    try:
        if table_index is None:
            return document.paragraphs[para_index]
        if row is None or col is None:
            return None
        return document.tables[table_index].cell(row, col).paragraphs[para_index]
    except (IndexError, KeyError):
        return None


def _thay_trong_paragraph(paragraph: Paragraph, start: int, end: int, thay_bang: str) -> bool:
    """Thay đoạn `[start, end)` của `paragraph.text` bằng `thay_bang`, đi qua nhiều run.

    Word xẻ một chuỗi dấu chấm thành nhiều run (đổi format, spell-check, language tag) — cùng
    lý do `PlaceholderScanner` phải quét `paragraph.text` thay vì từng run. Nên ở đây cũng
    phải ghi xuyên run.

    Biến luôn được đặt vào một RUN RIÊNG chứ không nhét vào giữa `run.text` của run cũ. Nhét
    chung thì giá trị điền ra thừa hưởng đúng định dạng của thứ nó tình cờ nằm cạnh — đo được
    trên bản xuất thật 2026-08-26: chỗ nào ghi đè lên run tiêu đề thì cả danh sách người dự bị
    in đậm dính vào tiêu đề, chỗ nào ghi đè lên hàng chấm không khai báo font thì chữ rơi về
    font mặc định của theme giữa một văn bản Times New Roman.
    """
    runs = list(paragraph.runs)

    if not runs:
        # Paragraph trống hoàn toàn — không có run nào để chép định dạng, đành để Word lấy
        # theo style của paragraph.
        paragraph.add_run(thay_bang)
        return True

    # Khoảng RỖNG ở cuối đoạn (`start == end == len(text)`): không run nào chồng lấn nên vòng
    # lặp bên dưới sẽ không ghi được gì và trả `False` — mục coi như biến mất im lặng. Đây là
    # kiểu `noi_tiep` của `MinutesSectionScanner`: nhãn "I. Thành phần tham dự:" không có hàng
    # dấu chấm nào, phải NỐI biến vào cuối. Run cuối đang giữ NHÃN nên phải bỏ định dạng nhãn.
    if start >= end:
        runs[-1]._element.addnext(
            _run_moi(runs[-1], f" {thay_bang}", paragraph, giu_dinh_dang=False)
        )
        return True

    offset = 0
    da_chen = False
    for run in runs:
        dau_run, cuoi_run = offset, offset + len(run.text)
        offset = cuoi_run
        if cuoi_run <= start or dau_run >= end:
            continue

        truoc = run.text[: max(0, start - dau_run)]
        sau = run.text[end - dau_run :] if end < cuoi_run else ""

        if da_chen:
            run.text = truoc + sau
            continue

        # Run này CHỈ chứa chỗ giữ chỗ -> giữ nguyên định dạng người soạn mẫu đã đặt cho ô đó.
        # Còn chứa cả chữ khác (nhãn nằm chung run) -> chữ đó là NHÃN, không được lây định dạng
        # sang giá trị.
        chi_co_cho_giu_cho = not truoc and not sau

        run.text = truoc
        moi = _run_moi(run, thay_bang, paragraph, giu_dinh_dang=chi_co_cho_giu_cho)
        run._element.addnext(moi)
        if sau:
            moi.addnext(_run_moi(run, sau, paragraph, giu_dinh_dang=True))
        if not truoc:
            # Run gốc giờ rỗng hoàn toàn — xoá để file không tích rác qua mỗi lần chuyển.
            run._element.getparent().remove(run._element)
        da_chen = True

    return da_chen


def _run_moi(
    run_mau, noi_dung: str, paragraph: Paragraph, *, giu_dinh_dang: bool
):
    """Dựng một `<w:r>` mới chép định dạng từ `run_mau`, chứa đúng `noi_dung`.

    `giu_dinh_dang=False` -> bỏ các thẻ nhấn mạnh của nhãn (`_THE_CUA_NHAN`) nhưng GIỮ font và
    cỡ chữ, để giá trị đọc như thân bài chứ không như tiêu đề.

    Dù giữ hay bỏ, font/cỡ chữ thiếu đều được bù từ style của paragraph — run không khai báo gì
    sẽ rơi xuống `docDefaults` của file (thường là font theme, Calibri), lạc hẳn giữa một văn
    bản Times New Roman.
    """
    el = copy.deepcopy(run_mau._element)
    for con in list(el):
        if con.tag != qn("w:rPr"):
            el.remove(con)

    rpr = el.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        el.insert(0, rpr)

    if not giu_dinh_dang:
        for ten in _THE_CUA_NHAN:
            for the in rpr.findall(qn(f"w:{ten}")):
                rpr.remove(the)

    _bu_font_tu_style(rpr, paragraph)

    the_van_ban = OxmlElement("w:t")
    the_van_ban.set(qn("xml:space"), "preserve")
    the_van_ban.text = noi_dung
    el.append(the_van_ban)
    return el


def _bu_font_tu_style(rpr, paragraph: Paragraph) -> None:
    """Chép `rFonts`/`sz`/`szCs` từ style của paragraph vào `rpr` nếu run chưa có."""
    try:
        style_rpr = paragraph.style.element.find(qn("w:rPr"))
    except AttributeError:
        return
    if style_rpr is None:
        return
    for ten in _THE_FONT:
        if rpr.find(qn(f"w:{ten}")) is not None:
            continue
        nguon = style_rpr.find(qn(f"w:{ten}"))
        if nguon is not None:
            rpr.append(copy.deepcopy(nguon))
