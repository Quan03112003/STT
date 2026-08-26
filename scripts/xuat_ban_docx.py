"""Convert `.md` sang `.docx` THẬT bằng python-docx — tự parse, không phụ thuộc Word/pandoc.

Lý do không dùng Word COM: đã thử — Word KHÔNG tự parse Markdown khi mở file `.md`, chỉ mở
như văn bản thô (0 bảng, 0 heading style, ký tự `#`/`**`/`|` giữ nguyên). Không có `pandoc`
trên máy. Nên tự viết converter tối giản, chỉ cần đủ cho một báo cáo: heading, bảng, đậm,
code inline/block, blockquote, gạch đầu dòng, hr.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

_BOLD_CODE = re.compile(r"(\*\*.+?\*\*|`[^`]+?`)")


def _them_run_dinh_dang(doan, text: str) -> None:
    """Tách `**đậm**` và `` `code` `` trong một dòng, giữ phần còn lại là chữ thường."""
    vi_tri = 0
    for m in _BOLD_CODE.finditer(text):
        if m.start() > vi_tri:
            doan.add_run(text[vi_tri : m.start()])
        tho = m.group(0)
        if tho.startswith("**"):
            doan.add_run(tho[2:-2]).bold = True
        else:
            chay = doan.add_run(tho[1:-1])
            chay.font.name = "Consolas"
            chay.font.size = Pt(10)
        vi_tri = m.end()
    if vi_tri < len(text):
        doan.add_run(text[vi_tri:])


def _ke_border_bang(table) -> None:
    """python-docx không có API kẻ viền bảng — phải chèn XML `tblBorders` tay."""
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.makeelement(qn("w:tblBorders"), {})
    for canh in ("top", "left", "bottom", "right", "insideH", "insideV"):
        vien = borders.makeelement(qn(f"w:{canh}"), {})
        vien.set(qn("w:val"), "single")
        vien.set(qn("w:sz"), "4")
        vien.set(qn("w:color"), "999999")
        borders.append(vien)
    tbl_pr.append(borders)


def convert(md_path: Path, docx_path: Path) -> None:
    dong = md_path.read_text(encoding="utf-8").splitlines()
    doc = Document()

    style_normal = doc.styles["Normal"]
    style_normal.font.name = "Calibri"
    style_normal.font.size = Pt(11)

    i = 0
    while i < len(dong):
        line = dong[i]
        thua = line.strip()

        if not thua:
            i += 1
            continue

        # --- heading ---
        if thua.startswith("#"):
            muc = len(thua) - len(thua.lstrip("#"))
            text = thua[muc:].strip()
            # `add_heading(text, ...)` nhận CHUỖI THÔ, không tự xử lý `**đậm**`/`` `code` ``
            # còn sót trong tiêu đề (vd "— `chạy được, lộ 2 lỗi`") — phải dựng paragraph tay
            # rồi chạy qua `_them_run_dinh_dang` như các loại dòng khác.
            p = doc.add_paragraph(style=f"Heading {min(muc, 4)}")
            _them_run_dinh_dang(p, text)
            i += 1
            continue

        # --- hr ---
        if thua == "---":
            i += 1
            continue

        # --- bảng markdown: dòng đầu | a | b |, dòng kế |---|---| ---
        if thua.startswith("|") and i + 1 < len(dong) and re.match(r"^\|[\s:-]+\|", dong[i + 1].strip()):
            hang_dau = [c.strip() for c in thua.strip("|").split("|")]
            j = i + 2
            hang: list[list[str]] = []
            while j < len(dong) and dong[j].strip().startswith("|"):
                hang.append([c.strip() for c in dong[j].strip("|").split("|")])
                j += 1
            so_cot = len(hang_dau)
            table = doc.add_table(rows=1 + len(hang), cols=so_cot)
            table.style = "Light Grid Accent 1"
            _ke_border_bang(table)
            for c, val in enumerate(hang_dau):
                o = table.rows[0].cells[c].paragraphs[0]
                _them_run_dinh_dang(o, val)
                for r in o.runs:
                    r.bold = True
            for r_idx, hang_du_lieu in enumerate(hang, start=1):
                for c in range(so_cot):
                    val = hang_du_lieu[c] if c < len(hang_du_lieu) else ""
                    _them_run_dinh_dang(table.rows[r_idx].cells[c].paragraphs[0], val)
            doc.add_paragraph()
            i = j
            continue

        # --- code block ``` ---
        if thua.startswith("```"):
            j = i + 1
            khoi: list[str] = []
            while j < len(dong) and not dong[j].strip().startswith("```"):
                khoi.append(dong[j])
                j += 1
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            chay = p.add_run("\n".join(khoi))
            chay.font.name = "Consolas"
            chay.font.size = Pt(9.5)
            chay.font.color.rgb = RGBColor(0x1A, 0x1A, 0x1A)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(4)
            # nền xám nhẹ cho khối code — chèn shading XML tay
            shd = p._p.get_or_add_pPr().makeelement(qn("w:shd"), {})
            shd.set(qn("w:fill"), "F2F2F2")
            p._p.get_or_add_pPr().append(shd)
            i = j + 1
            continue

        # --- blockquote > ---
        if thua.startswith(">"):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(6)
            _them_run_dinh_dang(p, thua.lstrip("> ").strip())
            for r in p.runs:
                r.italic = True
            i += 1
            continue

        # --- gạch đầu dòng ---
        if thua.startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            _them_run_dinh_dang(p, thua[2:])
            i += 1
            continue

        # --- đoạn văn thường ---
        p = doc.add_paragraph()
        _them_run_dinh_dang(p, thua)
        i += 1

    doc.save(str(docx_path))
    print(f"{len(dong)} dòng nguồn -> {docx_path}")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
