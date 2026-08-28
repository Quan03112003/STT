"""Panel "Nguồn trong file" phải hiện MỖI vị trí bằng chứng đúng MỘT lần.

Nhiều fact độc lập có thể cùng trích một đoạn transcript. Hiển thị theo fact thì người dùng
thấy cùng một đoạn ghi âm lặp lại nhiều lần với nhiều nút "Nghe" giống hệt nhau.

Gom theo DANH TÍNH BẢN GHI NGUỒN — không theo nội dung, không theo mốc hiển thị MM:SS.
"""

from __future__ import annotations

import uuid

from src.models.chat import FactHit
from src.models.voice import CitationItem
from src.services.chat_service import gom_nguon_bang_chung

JOB_ID = uuid.uuid4()


def _fact(noi_dung: str, loai: str = "info") -> FactHit:
    return FactHit(id=uuid.uuid4(), type=loai, content=noi_dung, audio_job_id=JOB_ID)


def _citation(
    *,
    source_id: uuid.UUID | None,
    start_ms: int,
    end_ms: int,
    quote: str = "trích dẫn",
    text_raw: str | None = "lời nói gốc",
) -> CitationItem:
    return CitationItem(
        quote=quote,
        text_raw=text_raw,
        start_ms=start_ms,
        end_ms=end_ms,
        source_type="transcript_segment" if source_id else None,
        source_id=source_id,
    )


def test_ba_fact_cung_mot_doan_transcript_thanh_mot_the_nguon():
    """§14.1 — chính là lỗi đang gặp: F1/F2/F3 ở 06:13 hiện ba thẻ giống nhau."""
    doan_s42 = uuid.uuid4()
    f1 = _fact("Đại biểu đề nghị rà soát tổng thể nhu cầu đầu tư.")
    f2 = _fact("Đại biểu kiến nghị xem xét tăng hỗ trợ.")
    f3 = _fact("Đại biểu đề xuất năm 2026 cần tập trung.")
    citations = {
        f1.id: [_citation(source_id=doan_s42, start_ms=373_000, end_ms=377_300)],
        f2.id: [_citation(source_id=doan_s42, start_ms=373_100, end_ms=378_000)],
        f3.id: [_citation(source_id=doan_s42, start_ms=373_000, end_ms=376_700)],
    }

    nguon = gom_nguon_bang_chung([f1, f2, f3], citations)

    assert len(nguon) == 1
    assert nguon[0].source_id == doan_s42


def test_gom_the_khong_lam_mat_fact_nao():
    """§14.2 + §12 — gom HIỂN THỊ, không xoá dữ kiện. Quan hệ fact↔nguồn phải còn nguyên."""
    doan = uuid.uuid4()
    f1, f2, f3 = _fact("một"), _fact("hai"), _fact("ba")
    citations = {
        f.id: [_citation(source_id=doan, start_ms=1_000, end_ms=2_000)] for f in (f1, f2, f3)
    }

    nguon = gom_nguon_bang_chung([f1, f2, f3], citations)

    assert nguon[0].fact_ids == [f1.id, f2.id, f3.id]
    assert len(nguon[0].fact_ids) == 3


def test_cung_mm_ss_nhung_khac_nguon_thi_van_la_hai_the():
    """§5 + §14.3 — 06:13,050 và 06:13,850 cùng hiện "06:13" nhưng là hai bằng chứng khác.

    Đây là lý do KHÔNG được gom theo mốc thời gian đã làm tròn.
    """
    f1, f2 = _fact("một"), _fact("hai")
    citations = {
        f1.id: [_citation(source_id=uuid.uuid4(), start_ms=373_050, end_ms=373_600)],
        f2.id: [_citation(source_id=uuid.uuid4(), start_ms=373_850, end_ms=374_600)],
    }

    nguon = gom_nguon_bang_chung([f1, f2], citations)

    assert len(nguon) == 2


def test_cung_nguon_khac_khoang_thi_lay_hop_toi_thieu():
    """§4 + §14.4 + §9 — một thẻ, và khoảng phát phải phủ trọn mọi đoạn được trích."""
    doan = uuid.uuid4()
    f1, f2, f3 = _fact("một"), _fact("hai"), _fact("ba")
    citations = {
        f1.id: [_citation(source_id=doan, start_ms=372_800, end_ms=377_300)],
        f2.id: [_citation(source_id=doan, start_ms=373_100, end_ms=378_000)],
        f3.id: [_citation(source_id=doan, start_ms=373_000, end_ms=376_700)],
    }

    nguon = gom_nguon_bang_chung([f1, f2, f3], citations)

    assert len(nguon) == 1
    assert nguon[0].start_ms == 372_800
    assert nguon[0].end_ms == 378_000


def test_khac_nguon_du_noi_dung_giong_het_van_giu_rieng():
    """§14.5 + §11 — KHÔNG BAO GIỜ gom theo chữ. Hai lượt nói giống nhau là hai bằng chứng."""
    f1, f2 = _fact("Đồng ý."), _fact("Đồng ý.")
    citations = {
        f1.id: [_citation(source_id=uuid.uuid4(), start_ms=64_000, end_ms=66_000, text_raw="Đồng ý.")],
        f2.id: [_citation(source_id=uuid.uuid4(), start_ms=440_000, end_ms=442_000, text_raw="Đồng ý.")],
    }

    nguon = gom_nguon_bang_chung([f1, f2], citations)

    assert len(nguon) == 2


def test_the_nguon_sap_theo_thoi_gian_khong_theo_thu_tu_fact():
    """§10 + §14.6 — thứ tự phải là 01:04, 06:13, 08:52 chứ không phải F1, F2, F3."""
    f1, f2, f3 = _fact("nói ở 06:13"), _fact("nói ở 01:04"), _fact("nói ở 08:52")
    citations = {
        f1.id: [_citation(source_id=uuid.uuid4(), start_ms=373_000, end_ms=377_000)],
        f2.id: [_citation(source_id=uuid.uuid4(), start_ms=64_000, end_ms=68_000)],
        f3.id: [_citation(source_id=uuid.uuid4(), start_ms=532_000, end_ms=536_000)],
    }

    nguon = gom_nguon_bang_chung([f1, f2, f3], citations)

    assert [n.start_ms for n in nguon] == [64_000, 373_000, 532_000]


def test_the_nguon_uu_tien_loi_noi_goc_thay_vi_dien_dat_lai_cua_llm():
    """§8 — thẻ đại diện cho NGUỒN, nên hiện nguyên văn transcript nếu có."""
    doan = uuid.uuid4()
    f1 = _fact("Fact do LLM diễn đạt lại.")
    citations = {
        f1.id: [
            _citation(
                source_id=doan, start_ms=1_000, end_ms=2_000,
                quote="Câu LLM viết lại.", text_raw="nguyên văn người nói",
            )
        ]
    }

    nguon = gom_nguon_bang_chung([f1], citations)

    assert nguon[0].quote == "nguyên văn người nói"


def test_khong_co_source_id_thi_giu_rieng_tung_cai_khong_gop_bua():
    """§14.10 — bản ghi cũ thiếu `source_id`: thà hiện thừa thẻ còn hơn nhập nhằng."""
    f1, f2 = _fact("một"), _fact("hai")
    citations = {
        f1.id: [_citation(source_id=None, start_ms=1_000, end_ms=2_000)],
        f2.id: [_citation(source_id=None, start_ms=5_000, end_ms=6_000)],
    }

    nguon = gom_nguon_bang_chung([f1, f2], citations)

    assert len(nguon) == 2
    assert all(n.source_id is None for n in nguon)


def test_fact_khong_co_citation_thi_khong_sinh_the_va_khong_vo():
    """§14.10 — fact không kèm bằng chứng nào: bỏ qua êm, không dựng thẻ rỗng."""
    f1 = _fact("fact không có bằng chứng")

    assert gom_nguon_bang_chung([f1], {}) == []
    assert gom_nguon_bang_chung([], {}) == []


def test_mot_fact_trich_hai_doan_khac_nhau_thi_ra_hai_the():
    """Ngược lại của lỗi đang sửa: một fact dựa trên hai đoạn thì vẫn phải nghe được cả hai."""
    f1 = _fact("fact tổng hợp từ hai chỗ")
    citations = {
        f1.id: [
            _citation(source_id=uuid.uuid4(), start_ms=64_000, end_ms=68_000),
            _citation(source_id=uuid.uuid4(), start_ms=373_000, end_ms=377_000),
        ]
    }

    nguon = gom_nguon_bang_chung([f1], citations)

    assert len(nguon) == 2
    assert all(n.fact_ids == [f1.id] for n in nguon)


def test_giu_audio_job_id_de_con_nghe_lai_duoc():
    """§9 — mất `audio_job_id` là mất nút Nghe, lỗi im lặng khó thấy."""
    doan = uuid.uuid4()
    f1 = _fact("một")
    nguon = gom_nguon_bang_chung(
        [f1], {f1.id: [_citation(source_id=doan, start_ms=1_000, end_ms=2_000)]}
    )

    assert nguon[0].audio_job_id == JOB_ID
