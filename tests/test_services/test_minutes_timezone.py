"""Ngày/giờ điền vào biên bản phải là GIỜ VIỆT NAM, không phải UTC.

DB lưu `timestamptz` (UTC). Trước 30/08/2026, `MinutesFieldResolver` gọi thẳng `strftime`
trên giá trị UTC đó — cuộc họp lúc 05:26 sáng 30/08 giờ Việt Nam ra "22 giờ ngày 29 tháng
08": lệch 7 tiếng và SAI HẲN MỘT NGÀY. Biên bản sai ngày thì không còn giá trị pháp lý, nên
bộ test này giữ cả HAI thứ: đúng giờ, và đúng ngày khi mốc rơi qua nửa đêm UTC.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.services.minutes_field_resolver import MinutesFieldResolver


def _resolver(tao_luc: datetime) -> MinutesFieldResolver:
    return MinutesFieldResolver(
        job=SimpleNamespace(created_at=tao_luc, duration_sec=None),
        facts=[],
        segments=[],
        summary_items=[],
        ten_nguoi={},
    )


# 22:26 UTC ngày 29/08 CHÍNH LÀ 05:26 sáng ngày 30/08 giờ Việt Nam — đúng ca đã gặp thật.
_QUA_NUA_DEM = datetime(2026, 8, 29, 22, 26, 34, tzinfo=UTC)


def test_gio_doi_ve_gio_viet_nam():
    assert _resolver(_QUA_NUA_DEM)._gio() == "05"


def test_phut_giu_nguyen_khi_doi_mui_gio():
    assert _resolver(_QUA_NUA_DEM)._phut() == "26"


@pytest.mark.parametrize(
    ("ham", "mong_doi"),
    [("_ngay", "30"), ("_thang", "08"), ("_nam", "2026")],
)
def test_ngay_thang_nam_theo_lich_viet_nam(ham, mong_doi):
    """Đây là phần dễ sai nhất: 22:26 UTC ngày 29 là ngày 30 ở Việt Nam."""
    assert getattr(_resolver(_QUA_NUA_DEM), ham)() == mong_doi


def test_ngay_hop_dung_ngay_khi_vat_qua_nua_dem():
    assert _resolver(_QUA_NUA_DEM)._ngay_hop() == "30/08/2026"


def test_moc_naive_duoc_coi_la_utc():
    """Mốc không mang tzinfo phải được coi là UTC, không phải giờ máy chủ — nếu không thì
    cùng một bản ghi cho ra hai kết quả khác nhau tuỳ máy nào chạy worker."""
    naive = datetime(2026, 8, 29, 22, 26, 34)
    assert _resolver(naive)._gio() == "05"
    assert _resolver(naive)._ngay() == "30"


def test_giua_ngay_thi_chi_lech_gio_khong_lech_ngay():
    giua_trua_utc = datetime(2026, 8, 29, 3, 15, 0, tzinfo=UTC)
    r = _resolver(giua_trua_utc)
    assert (r._gio(), r._phut(), r._ngay()) == ("10", "15", "29")


def test_khong_co_moc_thi_tra_none_chu_khong_bia():
    r = _resolver(None)  # type: ignore[arg-type]
    assert r._gio() is None
    assert r._ngay_hop() is None
