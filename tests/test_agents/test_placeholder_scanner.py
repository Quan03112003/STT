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


def _paragraphs_docx_bytes(*paragraphs: str) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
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
    assert hits[0].context_dong_truoc == "Người chủ trì"
    assert hits[0].vi_tri.table_index == 0
    assert (hits[0].vi_tri.row, hits[0].vi_tri.col) == (0, 1)


def test_quet_cat_toi_da_120_hit_theo_thu_tu_va_log_canh_bao(caplog) -> None:
    text = "\n".join(f"Trường số {index}: ___" for index in range(150))

    with caplog.at_level("WARNING"):
        hits = PlaceholderScanner().quet(_docx_bytes(text))

    assert len(hits) == 120
    assert hits[0].context_truoc.endswith("Trường số 0: ")
    assert hits[-1].context_truoc.endswith("Trường số 119: ")
    assert "phát hiện 150 hit, cắt còn tối đa 120" in caplog.text


def test_m1_quet_nhan_chu_hoa_khong_co_dau_hai_cham() -> None:
    hits = PlaceholderScanner().quet(_docx_bytes("CÔNG TY …………………………"))

    assert len(hits) == 1
    assert "CÔNG TY" in hits[0].context_truoc


def test_m2_quet_nhan_so_hai_ky_tu() -> None:
    hits = PlaceholderScanner().quet(_docx_bytes("Số:..........."))

    assert len(hits) == 1


def test_m3_quet_bon_o_rieng_trong_mot_cau() -> None:
    hits = PlaceholderScanner().quet(
        _docx_bytes("Hôm nay vào hồi ……. ngày …… tháng …… năm ……. ")
    )

    assert len(hits) == 4


def test_m4_quet_ba_ky_tu_co_do_rong_hien_thi_du_bon() -> None:
    hits = PlaceholderScanner().quet(_docx_bytes("Số phiếu không tán thành: ….."))

    assert len(hits) == 1


def test_m5_quet_dung_nhan_o_paragraph_khong_rong_truoc_do() -> None:
    hits = PlaceholderScanner().quet(
        _paragraphs_docx_bytes("Quyết định:", "", "………………")
    )

    assert len(hits) == 1
    assert hits[0].context_dong_truoc == "Quyết định:"


def test_quet_gop_placeholder_bi_word_xe_thanh_bon_run() -> None:
    doc = Document()
    paragraph = doc.add_paragraph()
    for _ in range(4):
        paragraph.add_run("…")
    buf = BytesIO()
    doc.save(buf)

    hits = PlaceholderScanner().quet(buf.getvalue())

    assert len(hits) == 1
    assert hits[0].raw == "…………"
    assert sum(3 if char == "…" else 1 for char in hits[0].raw) == 12


def test_quet_giu_cac_ca_am_tinh_cham_lung_van_xuoi() -> None:
    scanner = PlaceholderScanner()

    assert scanner.quet(_docx_bytes("và các nội dung liên quan khác …")) == []
    assert scanner.quet(_docx_bytes("v.v..")) == []
