"""Kiểm `FieldMapper` — `_kiem_tra_verbatim` (an toàn chống bịa) là phần quan trọng nhất.

LLM mock ở ranh giới `ainvoke_ket_qua`/`get_structured_llm` (cùng cách `test_template_parser.py`
đã làm), giữ nguyên logic đối chiếu/lọc thật của FieldMapper.

V2: ứng viên tách `raw_quote` (chép nguyên văn, dùng để đối chiếu) khỏi `normalized_value`
(giá trị đã định dạng, dùng để điền). Xem docstring `field_mapper.py`.
"""

import uuid

import pytest

from src.agents.nodes import field_mapper as fm
from src.agents.nodes.field_mapper import (
    DanhSachTruongDaDienTho,
    FieldMapper,
    TruongDaDienTho,
    UngVienTruong,
)
from src.db.models import Fact, TemplateField, TranscriptSegment


def _segment(text_cleaned: str = "", text_raw: str = "") -> TranscriptSegment:
    return TranscriptSegment(
        job_id=None, start_ms=0, end_ms=1000, text_raw=text_raw, text_cleaned=text_cleaned
    )


def _field(key: str) -> TemplateField:
    return TemplateField(field_key=key, label=key, field_type="text", order_index=0)


def _fact(content: str = "...") -> Fact:
    f = Fact(type="info", content=content, source_type="audio_job", source_id=None)
    f.id = uuid.uuid4()
    return f


def _mapper(threshold: float = 0.7) -> FieldMapper:
    return FieldMapper(confidence_threshold=threshold)


def _llm_gia(schema, temperature=None):
    """Thay `get_structured_llm` — không lambda, theo ràng buộc OOP của dự án."""
    return object()


def _gan_llm(monkeypatch, ket_qua: DanhSachTruongDaDienTho) -> None:
    async def ainvoke_gia(llm, prompt, *, ten, so_lan_thu=2):
        return ket_qua

    monkeypatch.setattr(fm, "get_structured_llm", _llm_gia)
    monkeypatch.setattr(fm, "ainvoke_ket_qua", ainvoke_gia)


# ---------------------------------------------------------------------------
# _kiem_tra_verbatim — an toàn chống bịa, phần quan trọng nhất
# ---------------------------------------------------------------------------


def test_verbatim_khop_text_cleaned() -> None:
    segs = [_segment(text_cleaned="Ngân sách marketing quý này là 200 triệu đồng.")]
    assert _mapper()._kiem_tra_verbatim("200 triệu đồng", segs) is True


def test_verbatim_khong_khop_thi_false() -> None:
    segs = [_segment(text_cleaned="Ngân sách marketing quý này là 200 triệu đồng.")]
    assert _mapper()._kiem_tra_verbatim("500 triệu đồng", segs) is False


def test_verbatim_fallback_text_raw_khi_khong_co_cleaned() -> None:
    segs = [_segment(text_raw="cloudflare r2")]
    assert _mapper()._kiem_tra_verbatim("cloudflare r2", segs) is True


def test_verbatim_khong_phan_biet_hoa_thuong_va_khoang_trang_thua() -> None:
    segs = [_segment(text_cleaned="Hạn  bàn giao   là 20/8.")]
    assert _mapper()._kiem_tra_verbatim("hạn bàn giao là 20/8", segs) is True


def test_verbatim_gia_tri_rong_thi_false() -> None:
    segs = [_segment(text_cleaned="Nội dung bất kỳ.")]
    assert _mapper()._kiem_tra_verbatim("", segs) is False
    assert _mapper()._kiem_tra_verbatim("   ", segs) is False


def test_verbatim_khong_co_segment_nao_thi_false() -> None:
    assert _mapper()._kiem_tra_verbatim("bất kỳ giá trị nào", []) is False


# ---- V2: nới lỏng đối chiếu ----


def test_verbatim_bo_qua_khac_biet_dau_cau() -> None:
    """"20/08/2026" vs "20-08-2026" — chỉ khác dấu phân cách, phải coi là một."""
    segs = [_segment(text_cleaned="Hạn bàn giao là 20-08-2026 theo thoả thuận.")]
    assert _mapper()._kiem_tra_verbatim("20/08/2026", segs) is True


def test_verbatim_chap_nhan_lech_nho_do_asr() -> None:
    """Sai số ASR vài ký tự không được làm mất trắng dữ liệu (eval: 'Cloudflare R2')."""
    segs = [_segment(text_raw="chúng ta sẽ dùng cloudflare r2 để lưu file")]
    assert _mapper()._kiem_tra_verbatim("cloudfare r2 để lưu file", segs) is True


def test_verbatim_van_loai_gia_tri_khac_han() -> None:
    """Nới lỏng KHÔNG được nới tới mức nhận nhầm con số khác."""
    segs = [_segment(text_cleaned="Ngân sách được duyệt là 200 triệu đồng cho quý này.")]
    assert _mapper()._kiem_tra_verbatim("999 tỷ đồng cho quý này", segs) is False


def test_verbatim_sai_mot_chu_so_thi_loai() -> None:
    """Hàng rào SỐ: đo được `SequenceMatcher('500 triệu đồng','200 triệu đồng') = 0.93`,
    thừa vượt ngưỡng 0.8 — nếu chỉ dựa vào tỉ lệ ký tự thì hệ thống điền SAI SỐ TIỀN."""
    segs = [_segment(text_cleaned="Ngân sách được duyệt là 200 triệu đồng.")]
    assert _mapper()._kiem_tra_verbatim("500 triệu đồng", segs) is False
    assert _mapper()._kiem_tra_verbatim("200 triệu đồng", segs) is True


def test_verbatim_sai_ngay_thi_loai_nhung_khac_dinh_dang_thi_khong() -> None:
    segs = [_segment(text_cleaned="Hạn bàn giao là 20-08-2026 theo thoả thuận.")]
    # chỉ khác dấu phân cách -> cùng bộ số -> qua
    assert _mapper()._kiem_tra_verbatim("20/08/2026", segs) is True
    # khác chính con số ngày -> loại, dù chuỗi rất giống nhau
    assert _mapper()._kiem_tra_verbatim("21/08/2026", segs) is False


def test_verbatim_sai_ma_so_thue_thi_loai() -> None:
    facts = [_fact("Mã số thuế bên A là 0101234567")]
    assert _mapper()._kiem_tra_verbatim("mã số thuế bên A là 0101234568", [], facts) is False


def test_verbatim_chuoi_ngan_chi_khop_tuyet_doi() -> None:
    """Chuỗi ngắn: "Bên A" vs "Bên B" giống ~0.8 — phải chặn, không thì nhận nhầm bên ký."""
    segs = [_segment(text_cleaned="Bên B chịu trách nhiệm bàn giao.")]
    assert _mapper()._kiem_tra_verbatim("Bên A", segs) is False


def test_verbatim_khong_bi_pha_boi_doan_dai() -> None:
    """Cụm ngắn nằm gọn trong đoạn rất dài vẫn phải khớp (lý do phải trượt cửa sổ)."""
    dai = "Chúng ta bàn nhiều việc. " * 40
    segs = [_segment(text_cleaned=dai + "Ngân sách là 200 triệu đồng. " + dai)]
    assert _mapper()._kiem_tra_verbatim("ngân sách là 200 triệu đồng", segs) is True


def test_verbatim_doi_chieu_ca_facts() -> None:
    """Prompt chỉ đưa facts cho LLM đọc -> phải đối chiếu được với facts, không chỉ transcript."""
    facts = [_fact("Mã số thuế bên A là 0101234567")]
    assert _mapper()._kiem_tra_verbatim("mã số thuế bên A là 0101234567", [], facts) is True
    assert _mapper()._kiem_tra_verbatim("mã số thuế bên A là 9999999999", [], facts) is False


# ---------------------------------------------------------------------------
# dien_cac_truong — luồng đầy đủ
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_khong_co_field_thi_rong() -> None:
    assert await _mapper().dien_cac_truong([], [], []) == []


@pytest.mark.asyncio
async def test_khong_co_fact_thi_moi_truong_rong_khong_goi_llm(monkeypatch) -> None:
    goi_llm = False

    def get_structured_llm_gia(schema, temperature=None):
        nonlocal goi_llm
        goi_llm = True
        return object()

    monkeypatch.setattr(fm, "get_structured_llm", get_structured_llm_gia)

    ket_qua = await _mapper().dien_cac_truong([_field("ten_ben_a")], [], [])

    assert goi_llm is False
    assert len(ket_qua) == 1
    assert ket_qua[0].value is None
    assert ket_qua[0].needs_review is True


@pytest.mark.asyncio
async def test_llm_bia_gia_tri_khong_co_trong_transcript_thi_bi_loai(monkeypatch) -> None:
    """Ca quan trọng nhất: LLM trả candidate KHÔNG có thật trong evidence -> loại, value=None."""
    fact = _fact("Ngân sách 200 triệu đồng")
    segs = [_segment(text_cleaned="Cuộc họp không hề nhắc tới con số chín trăm chín chín.")]

    _gan_llm(
        monkeypatch,
        DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="ngan_sach",
                    candidates=[
                        UngVienTruong(
                            raw_quote="Ngân sách 999 tỷ đồng chưa từng được nhắc",
                            normalized_value="999.000.000.000 đồng",
                            plausibility=0.95,
                            fact_ref="FACT_1",
                        )
                    ],
                )
            ]
        ),
    )

    ket_qua = await _mapper().dien_cac_truong([_field("ngan_sach")], [fact], segs)

    assert len(ket_qua) == 1
    assert ket_qua[0].value is None
    assert ket_qua[0].needs_review is True
    assert ket_qua[0].candidates == []


@pytest.mark.asyncio
async def test_gia_tri_da_chuan_hoa_van_duoc_giu(monkeypatch) -> None:
    """REGRESSION V1: LLM nghe "hai mươi tháng tám" điền "20/08".

    V1 đối chiếu thẳng "20/08" với transcript -> trượt -> trường trống 0%. V2 đối chiếu
    `raw_quote` nên phải giữ được ứng viên VÀ điền bản đã định dạng.
    """
    fact = _fact("Hạn bàn giao là ngày hai mươi tháng tám")
    segs = [_segment(text_cleaned="Hạn bàn giao là ngày hai mươi tháng tám nhé.")]

    _gan_llm(
        monkeypatch,
        DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="han_ban_giao",
                    candidates=[
                        UngVienTruong(
                            raw_quote="ngày hai mươi tháng tám",
                            normalized_value="20/08",
                            plausibility=0.88,
                            fact_ref="FACT_1",
                        )
                    ],
                )
            ]
        ),
    )

    ket_qua = await _mapper(threshold=0.7).dien_cac_truong([_field("han_ban_giao")], [fact], segs)

    r = ket_qua[0]
    assert r.value == "20/08"  # điền bản ĐÃ chuẩn hoá, không phải raw_quote
    assert r.confidence == 0.88
    assert r.needs_review is False
    assert [c.value for c in r.candidates] == ["20/08"]


@pytest.mark.asyncio
async def test_thieu_raw_quote_thi_doi_chieu_normalized_value(monkeypatch) -> None:
    """LLM bỏ trống `raw_quote` -> vẫn phải đối chiếu thứ gì đó, không được cho qua thẳng."""
    fact = _fact("Bên A là Công ty ABC")
    segs = [_segment(text_cleaned="Bên A là Công ty ABC.")]

    _gan_llm(
        monkeypatch,
        DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="ten_ben_a",
                    candidates=[
                        UngVienTruong(
                            raw_quote="",
                            normalized_value="Công ty ABC",
                            plausibility=0.9,
                            fact_ref="FACT_1",
                        ),
                        UngVienTruong(
                            raw_quote="",
                            normalized_value="Công ty hoàn toàn bịa đặt",
                            plausibility=0.95,
                            fact_ref="FACT_1",
                        ),
                    ],
                )
            ]
        ),
    )

    ket_qua = await _mapper().dien_cac_truong([_field("ten_ben_a")], [fact], segs)

    assert [c.value for c in ket_qua[0].candidates] == ["Công ty ABC"]


@pytest.mark.asyncio
async def test_candidate_that_duoc_giu_va_xep_hang_theo_plausibility(monkeypatch) -> None:
    fact = _fact("Bên A là Công ty ABC, có nhắc Công ty XYZ")
    segs = [
        _segment(text_cleaned="Bên A là Công ty ABC."),
        _segment(text_cleaned="Có người nhắc tới Công ty XYZ nhưng không phải bên A."),
    ]

    _gan_llm(
        monkeypatch,
        DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="ten_ben_a",
                    candidates=[
                        UngVienTruong(
                            raw_quote="nhắc tới Công ty XYZ",
                            normalized_value="Công ty XYZ",
                            plausibility=0.4,
                            fact_ref="FACT_1",
                        ),
                        UngVienTruong(
                            raw_quote="Bên A là Công ty ABC",
                            normalized_value="Công ty ABC",
                            plausibility=0.9,
                            fact_ref="FACT_1",
                        ),
                        UngVienTruong(
                            raw_quote="Công ty bịa đặt chưa ai nói bao giờ",
                            normalized_value="Công ty bịa đặt",
                            plausibility=0.99,
                            fact_ref="FACT_1",
                        ),
                    ],
                )
            ]
        ),
    )

    ket_qua = await _mapper(threshold=0.7).dien_cac_truong([_field("ten_ben_a")], [fact], segs)

    r = ket_qua[0]
    # "Công ty bịa đặt" (0.99) không có bằng chứng -> loại; còn lại 2, xếp giảm dần plausibility
    assert [c.value for c in r.candidates] == ["Công ty ABC", "Công ty XYZ"]
    assert r.value == "Công ty ABC"
    assert r.confidence == 0.9
    assert r.needs_review is False  # 0.9 >= threshold 0.7


@pytest.mark.asyncio
async def test_duoi_nguong_thi_needs_review_true(monkeypatch) -> None:
    fact = _fact("Có thể là công ty ABC")
    segs = [_segment(text_cleaned="Có thể là công ty ABC.")]

    _gan_llm(
        monkeypatch,
        DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key="ten_ben_a",
                    candidates=[
                        UngVienTruong(
                            raw_quote="Có thể là công ty ABC",
                            normalized_value="Công ty ABC",
                            plausibility=0.3,
                            fact_ref="FACT_1",
                        )
                    ],
                )
            ]
        ),
    )

    ket_qua = await _mapper(threshold=0.7).dien_cac_truong([_field("ten_ben_a")], [fact], segs)

    assert ket_qua[0].needs_review is True
    assert ket_qua[0].value is not None  # vẫn điền, chỉ là cần xem lại


@pytest.mark.asyncio
async def test_llm_loi_thi_moi_truong_rong(monkeypatch) -> None:
    fact = _fact()

    def get_structured_llm_loi(schema, temperature=None):
        raise RuntimeError("provider lỗi")

    monkeypatch.setattr(fm, "get_structured_llm", get_structured_llm_loi)

    ket_qua = await _mapper().dien_cac_truong(
        [_field("a"), _field("b")], [fact], [_segment(text_cleaned="x")]
    )

    assert len(ket_qua) == 2
    assert all(r.value is None and r.needs_review is True for r in ket_qua)


async def _dien_mot_ung_vien(
    monkeypatch,
    *,
    field_key: str,
    facts: list[Fact],
    segments: list[TranscriptSegment],
    raw_quote: str,
    normalized_value: str,
    plausibility: float = 0.99,
    fact_ref: str = "FACT_1",
):
    _gan_llm(
        monkeypatch,
        DanhSachTruongDaDienTho(
            fields=[
                TruongDaDienTho(
                    field_key=field_key,
                    candidates=[
                        UngVienTruong(
                            raw_quote=raw_quote,
                            normalized_value=normalized_value,
                            plausibility=plausibility,
                            fact_ref=fact_ref,
                        )
                    ],
                )
            ]
        ),
    )
    return (
        await _mapper().dien_cac_truong([_field(field_key)], facts, segments)
    )[0]


@pytest.mark.asyncio
async def test_ngay_cap_exact_source_thieu_neo_cap_van_rong(monkeypatch) -> None:
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="ngay_cap",
        facts=[_fact("Hôm nay cuộc họp diễn ra ngày 16/08/2026.")],
        segments=[],
        raw_quote="cuộc họp diễn ra ngày 16/08/2026",
        normalized_value="16/08/2026",
    )

    assert result.value is None
    assert result.reason_code == "SENSITIVE_FIELD_SEMANTIC_MISMATCH"


@pytest.mark.asyncio
@pytest.mark.parametrize("field_key", ["thang", "nam", "gio"])
async def test_truong_thoi_gian_tach_phan_loai_gia_tri_ca_ngay(
    monkeypatch, field_key
) -> None:
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key=field_key,
        facts=[_fact("Cuộc họp diễn ra ngày 16/08/2026.")],
        segments=[],
        raw_quote="16/08/2026",
        normalized_value="16/08/2026",
    )

    assert result.value is None
    assert result.reason_code == "VALUE_SHAPE_MISMATCH"


@pytest.mark.asyncio
async def test_truong_khong_co_nguon_bo_qua_llm(monkeypatch) -> None:
    llm_da_goi = False

    def get_structured_llm_theo_doi(schema, temperature=None):
        nonlocal llm_da_goi
        llm_da_goi = True
        return object()

    monkeypatch.setattr(fm, "get_structured_llm", get_structured_llm_theo_doi)
    result = (
        await _mapper().dien_cac_truong(
            [_field("thanh_vien_vang_mat")],
            [_fact("SPEAKER_00 và SPEAKER_01 có mặt")],
            [_segment(text_cleaned="SPEAKER_00 và SPEAKER_01 có mặt")],
        )
    )[0]

    assert llm_da_goi is False
    assert result.value is None
    assert result.reason_code == "NO_SOURCE_AVAILABLE"


@pytest.mark.asyncio
async def test_fact_ref_sai_nhung_quote_o_fact_khac_la_other_fact_match(
    monkeypatch,
) -> None:
    fact_khai = _fact("Bên A là Công ty ABC")
    fact_that = _fact("Ngân sách được duyệt là 200 triệu đồng")
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="ngan_sach",
        facts=[fact_khai, fact_that],
        segments=[],
        raw_quote="Ngân sách được duyệt là 200 triệu đồng",
        normalized_value="200.000.000 đồng",
        fact_ref="FACT_1",
    )

    assert result.value == "200.000.000 đồng"
    assert result.evidence_strength == "other_fact_match"
    assert result.needs_review is True
    assert result.source_fact_id is None


@pytest.mark.asyncio
async def test_quote_chi_co_trong_transcript_la_transcript_match(monkeypatch) -> None:
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="dia_diem_hop",
        facts=[_fact("Cuộc họp bàn về kế hoạch quý ba")],
        segments=[_segment(text_cleaned="Địa điểm họp là phòng A301")],
        raw_quote="Địa điểm họp là phòng A301",
        normalized_value="Phòng A301",
    )

    assert result.evidence_strength == "transcript_match"
    assert result.needs_review is True
    assert result.source_fact_id is None


@pytest.mark.asyncio
async def test_plausibility_cao_khong_auto_fill_transcript_match(monkeypatch) -> None:
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="dia_diem_hop",
        facts=[_fact("Cuộc họp bàn về kế hoạch quý ba")],
        segments=[_segment(text_cleaned="Địa điểm họp là phòng A301")],
        raw_quote="Địa điểm họp là phòng A301",
        normalized_value="Phòng A301",
        plausibility=0.99,
    )

    assert result.confidence <= 0.6
    assert result.needs_review is True


@pytest.mark.asyncio
async def test_ngay_cap_co_neo_dung_duoc_giu_nhung_can_duyet(monkeypatch) -> None:
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="ngay_cap",
        facts=[_fact("Giấy phép được cấp ngày 20/08/2026.")],
        segments=[],
        raw_quote="Giấy phép được cấp ngày 20/08/2026",
        normalized_value="20/08/2026",
    )

    assert result.value == "20/08/2026"
    assert result.evidence_strength == "exact_source"
    assert result.needs_review is True


@pytest.mark.asyncio
async def test_ma_so_thue_co_neo_dung_duoc_giu_nhung_can_duyet(monkeypatch) -> None:
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="ma_so_thue",
        facts=[_fact("Mã số thuế của công ty là 0123456789.")],
        segments=[],
        raw_quote="Mã số thuế của công ty là 0123456789",
        normalized_value="0123456789",
    )

    assert result.value == "0123456789"
    assert result.evidence_strength == "exact_source"
    assert result.needs_review is True


@pytest.mark.asyncio
async def test_tom_tat_chung_khong_duoc_dien_y_kien_ca_nhan(monkeypatch) -> None:
    result = (
        await _mapper().dien_cac_truong(
            [_field("y_kien_phat_bieu")],
            [_fact("Tóm tắt chung: nhóm thống nhất triển khai phương án A")],
            [],
        )
    )[0]

    assert result.value is None
    assert result.reason_code == "NO_SOURCE_AVAILABLE"


@pytest.mark.parametrize(
    ("field_key", "value"),
    [
        ("thang", "tháng 8"),
        ("nam", "năm 2026"),
        ("ngay", "ngày 16"),
        ("gio", "9 giờ"),
        ("gio", "09h30"),
        ("gio", "09:30"),
        ("phut", "30 phút"),
    ],
)
def test_shape_cho_phep_dang_tieng_viet_hop_le(field_key, value) -> None:
    assert FieldMapper._dung_hinh_dang(field_key, value) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field_key", "evidence", "normalized_value"),
    [
        ("ngay_cap", "Cuộc họp cập nhật ngày 16/08/2026.", "16/08/2026"),
        ("ngay_cap", "Ngày cập nhật báo cáo là 16/08/2026.", "16/08/2026"),
        ("ngay_ky", "Kỳ họp diễn ra ngày 16/08/2026.", "16/08/2026"),
        ("ngay_ky", "Ngày kỳ họp tiếp theo là 16/08/2026.", "16/08/2026"),
        ("so_cmnd", "Báo cáo chứng minh hiệu quả phương án.", "0123456789"),
    ],
)
async def test_neo_bo_dau_khong_duoc_nhan_nham_khai_niem(
    monkeypatch, field_key, evidence, normalized_value
) -> None:
    result = await _dien_mot_ung_vien(
        monkeypatch,
        field_key=field_key,
        facts=[_fact(evidence)],
        segments=[],
        raw_quote=evidence,
        normalized_value=normalized_value,
    )

    assert result.value is None
    assert result.reason_code == "SENSITIVE_FIELD_SEMANTIC_MISMATCH"


@pytest.mark.asyncio
async def test_so_phieu_can_count_tuong_minh_va_khop_evidence(monkeypatch) -> None:
    khong_co_count = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="so_phieu_tan_thanh",
        facts=[_fact("Cuộc họp đã biểu quyết nhưng chưa công bố số phiếu.")],
        segments=[],
        raw_quote="Cuộc họp đã biểu quyết nhưng chưa công bố số phiếu",
        normalized_value="3",
    )
    sai_count = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="so_phieu_tan_thanh",
        facts=[_fact("Kết quả có 3 phiếu tán thành.")],
        segments=[],
        raw_quote="Kết quả có 3 phiếu tán thành",
        normalized_value="5",
    )
    dung_count = await _dien_mot_ung_vien(
        monkeypatch,
        field_key="so_phieu_tan_thanh",
        facts=[_fact("Kết quả có 3 phiếu tán thành.")],
        segments=[],
        raw_quote="Kết quả có 3 phiếu tán thành",
        normalized_value="3",
    )

    assert khong_co_count.value is None
    assert sai_count.value is None
    assert dung_count.value == "3"
    assert dung_count.needs_review is True
