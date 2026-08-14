"""`due_date` chỉ được giữ nguyên KHÔNG cờ `needs_review` khi ngày ĐƯỢC NÓI RÕ trong bằng chứng.

Ca gốc (đo thật trên Neon 2026-08-13, xem docs/architecture/18 §1.6): nguồn nói
"phấn đấu trong quý hai năm 2027" nhưng hệ thống lưu `due_date = 2027-06-30` — một ngày
không ai nói. Thiết kế Human-in-the-loop: KHÔNG xoá giá trị suy diễn, chỉ gắn cờ để người
dùng tự chốt (xem test_fact_extractor.py cho phần validate_fact_evidence).
"""

from datetime import date

import pytest

from src.agents.date_grounding import VietnameseDateGrounding


# --------------------------------------------------------------- ngay_duoc_noi_ro


@pytest.mark.parametrize(
    "ngay,text",
    [
        # PhoWhisper trả số dạng CHỮ — đây là dạng phổ biến nhất trong thực tế
        (date(2026, 6, 30), "trước ngày ba mươi tháng sáu năm hai ngàn không trăm hai mươi sáu"),
        (date(2026, 7, 15), "đối với đất ở trước ngày mười lăm tháng bảy"),
        (date(2026, 12, 31), "ngày ba mươi mốt tháng mười hai"),
        (date(2026, 3, 5), "mùng năm tháng ba"),
        (date(2026, 3, 5), "mồng năm tháng ba"),
        (date(2026, 5, 4), "ngày tư tháng năm"),  # "tư" = 4
        (date(2026, 6, 25), "ngày hai mươi lăm tháng sáu"),  # "lăm" = 5
        # Dạng chữ số
        (date(2026, 6, 30), "hoàn thành trước ngày 30/6/2026"),
        (date(2026, 5, 10), "xong trước 2026-05-10"),
        (date(2026, 6, 30), "hạn 30-6"),
    ],
)
def test_ngay_noi_ro_thi_nhan(ngay, text):
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(ngay, [text]) is True


@pytest.mark.parametrize(
    "ngay,text",
    [
        # ĐÂY LÀ CA GỐC — khoảng thời gian, không phải ngày
        (date(2027, 6, 30), "phấn đấu trong quý hai năm hai ngàn không trăm hai mươi bảy"),
        (date(2026, 12, 31), "hoàn thành vào cuối năm hai ngàn không trăm hai mươi sáu"),
        (date(2026, 9, 30), "sẽ xong trong tháng sau"),
        (date(2026, 6, 30), "hoàn thành trong nửa đầu năm"),
        (date(2026, 6, 30), "trước ngày mười lăm tháng bảy"),
    ],
)
def test_chi_noi_khoang_thoi_gian_thi_khong_nhan(ngay, text):
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(ngay, [text]) is False


def test_khong_doc_nham_so_do_luong_thanh_ngay():
    """"12,66 héc ta ... tháng sáu" KHÔNG được đọc thành ngày 12 tháng 6."""
    text = "giải phóng mặt bằng mười hai phẩy sáu mươi sáu héc ta hoàn thành trong tháng sáu"
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(date(2026, 6, 12), [text]) is False


def test_quet_duoc_nhieu_bo_ba_trong_mot_doan():
    text = "đất nông nghiệp trước ngày ba mươi tháng sáu đất ở trước ngày mười lăm tháng bảy"
    assert VietnameseDateGrounding.cac_bo_ba_ngay(text) == {(30, 6, None), (15, 7, None)}


def test_doc_duoc_nam_dang_chu():
    text = "trước ngày ba mươi tháng sáu năm hai ngàn không trăm hai mươi sáu"
    assert VietnameseDateGrounding.cac_bo_ba_ngay(text) == {(30, 6, 2026)}


def test_khong_khop_nham_sang_nam_khac_trong_cung_doan():
    """REGRESSION — một đoạn dài chứa cả mốc 30/6/2026 THẬT lẫn "quý hai năm 2027" MƠ HỒ.

    Chỉ so ngày+tháng thì `due_date = 2027-06-30` (bịa) khớp nhầm vào mốc 30/6/**2026** và lọt.
    """
    doan_dai = (
        "tỉnh hưng yên hoàn thành giải phóng mặt bằng trước ngày ba mươi tháng sáu "
        "năm hai ngàn không trăm hai mươi sáu đối với đất ở trước ngày mười lăm tháng bảy "
        "năm hai ngàn không trăm hai mươi sáu các đơn vị liên quan phấn đấu trong quý hai "
        "năm hai ngàn không trăm hai mươi bảy hoàn thành công trình cầu ngọc hồi"
    )
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(date(2026, 6, 30), [doan_dai]) is True
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(date(2027, 6, 30), [doan_dai]) is False


def test_khong_neu_nam_thi_bo_qua_nam():
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(date(2026, 6, 30), ["hạn chót ngày ba mươi tháng sáu"]) is True
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(date(2030, 6, 30), ["hạn chót ngày ba mươi tháng sáu"]) is True


def test_tim_trong_nhieu_doan():
    assert VietnameseDateGrounding.ngay_duoc_noi_ro(date(2026, 6, 30), ["không có gì", "hạn ngày 30/6/2026"]) is True
