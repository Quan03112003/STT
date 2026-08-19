"""Kiểm `TemplateFieldParser` — trích biến Jinja2 thật (docxtpl) + đối chiếu kết quả LLM.

`_lay_bien_jinja` dùng docx thật (python-docx dựng tay), không mock — đúng API thật đang gọi.
Phần LLM (`_doan_nhan_va_kieu`) mock ở ranh giới `ainvoke_ket_qua`/`get_structured_llm`, giữ
nguyên logic đối chiếu/dự phòng thật của parser.
"""

from io import BytesIO

import pytest
from docx import Document

from src.agents.nodes import template_parser as tp
from src.agents.nodes.placeholder_scanner import PlaceholderHit, PlaceholderPosition
from src.agents.nodes.template_parser import (
    DanhSachTruongDuDoan,
    DanhSachTruongSuyDoan,
    ParsedField,
    TemplateFieldParser,
    TruongDuDoan,
    TruongSuyDoan,
)


def _docx_bytes(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _hit(index: int) -> PlaceholderHit:
    return PlaceholderHit(
        raw="___",
        context_truoc=f"Trường {index}:",
        context_sau="",
        vi_tri=PlaceholderPosition(para_index=index),
    )


def test_lay_bien_jinja_liet_ke_dung_bien_that() -> None:
    data = _docx_bytes("Bên A: {{ ten_ben_a }}, số tiền {{ so_tien }} đồng, hạn {{ han_ban_giao }}")
    parser = TemplateFieldParser()

    bien = parser._lay_bien_jinja(data)

    assert bien == {"ten_ben_a", "so_tien", "han_ban_giao"}


def test_lay_bien_jinja_khong_co_bien_thi_rong() -> None:
    data = _docx_bytes("Văn bản tĩnh, không có placeholder nào.")
    parser = TemplateFieldParser()

    assert parser._lay_bien_jinja(data) == set()


def test_doi_chieu_bo_bien_llm_bia_them() -> None:
    parser = TemplateFieldParser()
    danh_sach_thu_tu = ["ten_ben_a", "so_tien"]
    du_doan = [
        TruongDuDoan(field_key="ten_ben_a", label="Tên bên A", field_type="text"),
        TruongDuDoan(field_key="so_tien", label="Số tiền", field_type="currency"),
        TruongDuDoan(field_key="bia_them_khong_co_that", label="???", field_type="text"),
    ]

    ket_qua = parser._doi_chieu_voi_bien_that(danh_sach_thu_tu, du_doan)

    keys = [f.field_key for f in ket_qua]
    assert keys == ["ten_ben_a", "so_tien"]
    assert ket_qua[1].field_type == "currency"


def test_doi_chieu_bu_nhan_tho_cho_bien_llm_bo_sot() -> None:
    parser = TemplateFieldParser()
    danh_sach_thu_tu = ["ten_ben_a", "so_tien", "han_ban_giao"]
    # LLM chỉ trả về 2/3 biến — biến còn lại KHÔNG được mất.
    du_doan = [TruongDuDoan(field_key="ten_ben_a", label="Tên bên A", field_type="text")]

    ket_qua = parser._doi_chieu_voi_bien_that(danh_sach_thu_tu, du_doan)

    assert len(ket_qua) == 3
    bo_sot = next(f for f in ket_qua if f.field_key == "han_ban_giao")
    assert bo_sot.label == "han_ban_giao"  # dự phòng = chính field_key thô
    assert bo_sot.field_type == "text"


def test_ket_qua_du_phong_giu_dung_thu_tu_va_field_key() -> None:
    parser = TemplateFieldParser()
    ket_qua = parser._ket_qua_du_phong(["b", "a", "c"])

    assert [f.field_key for f in ket_qua] == ["b", "a", "c"]
    assert [f.order_index for f in ket_qua] == [0, 1, 2]
    assert all(f.label == f.field_key and f.field_type == "text" for f in ket_qua)
    assert all(f.detected_by == "jinja" for f in ket_qua)


@pytest.mark.asyncio
async def test_phan_tich_khong_co_bien_thi_tra_ve_rong() -> None:
    data = _docx_bytes("Không có placeholder.")
    parser = TemplateFieldParser()

    assert await parser.phan_tich(data) == []


@pytest.mark.asyncio
async def test_phan_tich_goi_llm_that_va_ghep_ket_qua(monkeypatch) -> None:
    data = _docx_bytes("{{ ten_ben_a }} ký ngày {{ ngay_ky }}")

    class _LlmGia:
        pass

    def get_structured_llm_gia(schema, temperature=None):
        assert schema is DanhSachTruongDuDoan
        return _LlmGia()

    async def ainvoke_ket_qua_gia(llm, prompt, *, ten, so_lan_thu=2):
        assert "ten_ben_a" in prompt
        assert "ngay_ky" in prompt
        return DanhSachTruongDuDoan(
            fields=[
                TruongDuDoan(field_key="ten_ben_a", label="Tên bên A", field_type="text"),
                TruongDuDoan(field_key="ngay_ky", label="Ngày ký", field_type="date"),
            ]
        )

    monkeypatch.setattr(tp, "get_structured_llm", get_structured_llm_gia)
    monkeypatch.setattr(tp, "ainvoke_ket_qua", ainvoke_ket_qua_gia)

    parser = TemplateFieldParser()
    ket_qua: list[ParsedField] = await parser.phan_tich(data)

    theo_key = {f.field_key: f for f in ket_qua}
    assert theo_key["ten_ben_a"].label == "Tên bên A"
    assert theo_key["ngay_ky"].field_type == "date"
    assert all(field.detected_by == "jinja" for field in ket_qua)


@pytest.mark.asyncio
async def test_phan_tich_llm_loi_thi_dung_du_phong(monkeypatch) -> None:
    data = _docx_bytes("{{ so_tien }}")

    def get_structured_llm_loi(schema, temperature=None):
        raise RuntimeError("provider lỗi")

    monkeypatch.setattr(tp, "get_structured_llm", get_structured_llm_loi)

    parser = TemplateFieldParser()
    ket_qua = await parser.phan_tich(data)

    assert len(ket_qua) == 1
    assert ket_qua[0].field_key == "so_tien"
    assert ket_qua[0].label == "so_tien"


def test_doi_chieu_hit_loai_tu_choi_va_index_bia() -> None:
    parser = TemplateFieldParser()
    result = parser._doi_chieu_voi_hit(
        [_hit(0)],
        [
            TruongSuyDoan(index=0, is_placeholder=False),
            TruongSuyDoan(
                index=99,
                is_placeholder=True,
                field_key="bia_them",
                label="Bịa thêm",
            ),
        ],
    )

    assert result == []


def test_doi_chieu_hit_khu_trung_va_chuan_hoa_key_co_dau() -> None:
    parser = TemplateFieldParser()
    result = parser._doi_chieu_voi_hit(
        [_hit(0), _hit(1)],
        [
            TruongSuyDoan(
                index=0,
                is_placeholder=True,
                field_key="Họ và tên",
                label="Họ và tên bên A",
            ),
            TruongSuyDoan(
                index=1,
                is_placeholder=True,
                field_key="Họ và tên",
                label="Họ và tên bên B",
            ),
        ],
    )

    assert [field.field_key for field in result] == ["ho_va_ten", "ho_va_ten_2"]
    assert all(field.detected_by == "heuristic" for field in result)


def test_doi_chieu_hit_chi_nhan_vai_goi_y_trong_tap_dong() -> None:
    result = TemplateFieldParser()._doi_chieu_voi_hit(
        [_hit(0), _hit(1)],
        [
            TruongSuyDoan(
                index=0,
                is_placeholder=True,
                field_key="Mục chương trình",
                label="Mục chương trình",
                vai_goi_y="muc_dich",
            ),
            TruongSuyDoan(
                index=1,
                is_placeholder=True,
                field_key="Trường lạ",
                label="Trường lạ",
                vai_goi_y="vai_llm_tu_bia",
            ),
        ],
    )

    assert result[0].vai_goi_y == "muc_dich"
    assert result[1].vai_goi_y is None


@pytest.mark.asyncio
async def test_suy_ten_tu_hit_llm_loi_tra_rong(monkeypatch) -> None:
    def get_structured_llm_loi(schema, temperature=None):
        assert schema is DanhSachTruongSuyDoan
        raise RuntimeError("provider lỗi")

    monkeypatch.setattr(tp, "get_structured_llm", get_structured_llm_loi)

    assert await TemplateFieldParser()._suy_ten_tu_hit([_hit(0)]) == []


@pytest.mark.asyncio
async def test_suy_ten_tu_hit_truyen_context_dong_truoc_cho_llm(monkeypatch) -> None:
    hit = PlaceholderHit(
        raw="………………",
        context_truoc="",
        context_sau="",
        vi_tri=PlaceholderPosition(para_index=1),
        context_dong_truoc="Quyết định:",
    )

    async def ainvoke_heuristic(llm, prompt, *, ten, so_lan_thu=2):
        assert "context_dong_truoc='Quyết định:'" in prompt
        assert "`muc_dich`" in prompt
        assert "nếu không chắc thì để chuỗi rỗng" in prompt
        return DanhSachTruongSuyDoan(
            fields=[TruongSuyDoan(index=0, is_placeholder=False)]
        )

    monkeypatch.setattr(tp, "get_structured_llm", lambda schema, temperature=None: object())
    monkeypatch.setattr(tp, "ainvoke_ket_qua", ainvoke_heuristic)

    assert await TemplateFieldParser()._suy_ten_tu_hit([hit]) == []


@pytest.mark.asyncio
async def test_phan_tich_jinja_khong_tron_scanner(monkeypatch) -> None:
    data = _docx_bytes("Bên A: {{ ten_ben_a }}; ghi chú: _____")
    scanner_calls = 0

    def quet_khong_duoc_goi(self, docx_bytes):
        nonlocal scanner_calls
        scanner_calls += 1
        return []

    async def ainvoke_jinja(llm, prompt, *, ten, so_lan_thu=2):
        return DanhSachTruongDuDoan(
            fields=[
                TruongDuDoan(
                    field_key="ten_ben_a",
                    label="Tên bên A",
                    field_type="text",
                )
            ]
        )

    monkeypatch.setattr(tp.PlaceholderScanner, "quet", quet_khong_duoc_goi)
    monkeypatch.setattr(tp, "get_structured_llm", lambda schema, temperature=None: object())
    monkeypatch.setattr(tp, "ainvoke_ket_qua", ainvoke_jinja)

    result = await TemplateFieldParser().phan_tich(data)

    assert scanner_calls == 0
    assert [(field.field_key, field.detected_by) for field in result] == [
        ("ten_ben_a", "jinja")
    ]


@pytest.mark.asyncio
async def test_phan_tich_heuristic_chi_chay_khi_bat_co(monkeypatch) -> None:
    data = _docx_bytes("Họ và tên: _____")

    async def ainvoke_heuristic(llm, prompt, *, ten, so_lan_thu=2):
        assert "context_truoc='Họ và tên: '" in prompt
        return DanhSachTruongSuyDoan(
            fields=[
                TruongSuyDoan(
                    index=0,
                    is_placeholder=True,
                    field_key="Họ và tên",
                    label="Họ và tên",
                )
            ]
        )

    monkeypatch.setattr(
        tp,
        "get_settings",
        lambda: type("SettingsGia", (), {"enable_heuristic_template_parse": True})(),
    )
    monkeypatch.setattr(tp, "get_structured_llm", lambda schema, temperature=None: object())
    monkeypatch.setattr(tp, "ainvoke_ket_qua", ainvoke_heuristic)

    result = await TemplateFieldParser().phan_tich(data)

    assert [(field.field_key, field.detected_by) for field in result] == [
        ("ho_va_ten", "heuristic")
    ]
