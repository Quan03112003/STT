from io import BytesIO

from docx import Document

from src.agents.nodes.placeholder_scanner import PlaceholderScanner


def _docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _table_docx_bytes() -> bytes:
    doc = Document()
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Người chủ trì"
    table.cell(0, 1).text = ""
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_quet_bat_dung_cac_placeholder_co_nhan() -> None:
    data = _docx_bytes(
        "Họ và tên: ……………\nNgày họp: ___/___/___\nChức vụ: [CHỨC VỤ]"
    )

    hits = PlaceholderScanner().quet(data)

    assert [hit.raw for hit in hits] == ["……………", "___/___/___", "[CHỨC VỤ]"]
    assert hits[2].goi_y == "CHỨC VỤ"
    assert "Họ và tên:" in hits[0].context_truoc


def test_quet_bo_cham_lung_van_xuoi_va_ba_cham_thuong() -> None:
    data = _docx_bytes('và các nội dung liên quan khác…\nGhi chú: "..."')

    assert PlaceholderScanner().quet(data) == []


def test_quet_o_bang_trong_lay_nhan_ben_trai() -> None:
    hits = PlaceholderScanner().quet(_table_docx_bytes())

    assert len(hits) == 1
    assert hits[0].raw == ""
    assert hits[0].context_truoc == "Người chủ trì"
    assert hits[0].vi_tri.table_index == 0
    assert (hits[0].vi_tri.row, hits[0].vi_tri.col) == (0, 1)


def test_quet_cat_toi_da_60_hit_va_log_canh_bao(caplog) -> None:
    text = "\n".join(f"Trường số {index}: ___" for index in range(100))

    with caplog.at_level("WARNING"):
        hits = PlaceholderScanner().quet(_docx_bytes(text))

    assert len(hits) == 60
    assert "cắt còn tối đa 60" in caplog.text
