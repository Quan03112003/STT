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

from io import BytesIO

from docx import Document
from docx.text.paragraph import Paragraph

from src.agents.nodes.placeholder_scanner import PlaceholderHit, PlaceholderScanner
from src.core.logging import get_logger

logger = get_logger(__name__)

HAU_TO_BAN_JINJA = ".jinja.docx"


def khoa_ban_jinja(storage_object_key: str) -> str:
    """Key của bản đã chuyển. Suy ra từ key gốc nên KHÔNG cần thêm cột DB."""
    return f"{storage_object_key}{HAU_TO_BAN_JINJA}"


def chuyen_sang_jinja(docx_bytes: bytes, key_theo_hit: dict[int, str]) -> bytes | None:
    """Thay đoạn dấu chấm của từng hit đã chấp nhận bằng `{{field_key}}`.

    `key_theo_hit`: chỉ số hit (theo thứ tự `PlaceholderScanner.quet`) -> `field_key`.
    Trả `None` nếu không thay được gì hoặc kết quả không mở lại được như file Word hợp lệ —
    gọi bên ngoài phải coi đó là "bỏ qua, dùng bản gốc", KHÔNG được ghi đè bằng file hỏng.
    """
    if not key_theo_hit:
        return None

    document = Document(BytesIO(docx_bytes))
    hits = PlaceholderScanner().quet(docx_bytes)

    # Gom theo từng paragraph rồi thay TỪ PHẢI SANG TRÁI: thay từ trái sẽ làm lệch mọi
    # offset phía sau trong cùng đoạn (2 ô trên một dòng là chuyện thường: "ngày …… tháng ……").
    theo_paragraph: dict[tuple, list[tuple[PlaceholderHit, str]]] = {}
    o_bang_trong: list[tuple[PlaceholderHit, str]] = []

    for chi_so, field_key in key_theo_hit.items():
        if not (0 <= chi_so < len(hits)):
            logger.warning("Bỏ hit %s: ngoài phạm vi %s hit", chi_so, len(hits))
            continue
        hit = hits[chi_so]
        vt = hit.vi_tri
        if vt.start is None or vt.end is None:
            o_bang_trong.append((hit, field_key))
            continue
        khoa = (vt.table_index, vt.row, vt.col, vt.para_index)
        theo_paragraph.setdefault(khoa, []).append((hit, field_key))

    da_thay = 0
    for khoa, nhom in theo_paragraph.items():
        paragraph = _tim_paragraph(document, *khoa)
        if paragraph is None:
            continue
        for hit, field_key in sorted(nhom, key=lambda x: x[0].vi_tri.start, reverse=True):
            if _thay_trong_paragraph(paragraph, hit.vi_tri.start, hit.vi_tri.end, f"{{{{{field_key}}}}}"):
                da_thay += 1

    for hit, field_key in o_bang_trong:
        vt = hit.vi_tri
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

    logger.info("Chuyển mẫu sang Jinja: thay %s/%s vị trí", da_thay, len(key_theo_hit))
    return ket_qua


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
    phải ghi xuyên run: chèn giá trị vào run đầu tiên chạm vào khoảng, xoá phần chồng lấn ở
    các run sau, GIỮ NGUYÊN phần văn bản nằm ngoài khoảng.
    """
    offset = 0
    da_chen = False
    for run in paragraph.runs:
        dau_run, cuoi_run = offset, offset + len(run.text)
        offset = cuoi_run
        if cuoi_run <= start or dau_run >= end:
            continue
        truoc = run.text[: max(0, start - dau_run)]
        sau = run.text[end - dau_run :] if end < cuoi_run else ""
        if da_chen:
            run.text = truoc + sau
        else:
            run.text = truoc + thay_bang + sau
            da_chen = True
    return da_chen
