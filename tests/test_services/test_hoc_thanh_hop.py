"""Sửa "họp" bị PhoWhisper nhận thành "học".

Cặp này chỉ khác phụ âm cuối p/c nên rất dễ lẫn. Đo trên file họp thật 28 phút:
"cuộc họp" đúng 46 lần nhưng "cuộc học" sai 8 lần, cùng ~24 chỗ khác.

Nguy hiểm của luật này: "học" là từ hợp lệ và xuất hiện thật. Thay mù sẽ phá
"học sinh", "bài học", "học hỏi". Nên nửa dưới của test — các ca PHẢI GIỮ NGUYÊN —
quan trọng ngang nửa trên.
"""

import pytest

from src.services.transcript_postprocess import sua_hoc_thanh_hop


class TestSuaThanhHop:
    @pytest.mark.parametrize(
        "vao,ra",
        [
            ("cuộc học của mình", "cuộc họp của mình"),
            ("kết quả học thế thì", "kết quả họp thế thì"),
            ("mục tiêu học là để làm gì", "mục tiêu họp là để làm gì"),
            ("người học có nhiều ý kiến", "người họp có nhiều ý kiến"),
            ("tổ chức học định kỳ", "tổ chức họp định kỳ"),
            ("biên bản học hôm nay", "biên bản họp hôm nay"),
            ("chuẩn bị học ngày mai", "chuẩn bị họp ngày mai"),
        ],
    )
    def test_sua_khi_ngu_canh_ro(self, vao: str, ra: str) -> None:
        assert sua_hoc_thanh_hop(vao) == ra

    def test_cau_that_tu_file_hop(self) -> None:
        """Câu thật từ transcript, cả ba chỗ đều là "họp" nhận nhầm."""
        vao = "tại sao phải học học có cần chứ vì không học không giải quyết được"
        ra = "tại sao phải họp họp có cần chứ vì không họp không giải quyết được"
        assert sua_hoc_thanh_hop(vao) == ra


class TestGiuNguyenHocThat:
    """Nửa quan trọng nhất: "học" đúng thì KHÔNG được đụng tới."""

    @pytest.mark.parametrize(
        "cau",
        [
            "buổi học tập trung vào kỹ năng",
            "học sinh và học viên tham gia",
            "bài học kinh nghiệm",
            "người học việc mới vào",
            "cần học hỏi thêm",
            "kỳ học phí năm nay",
            "nên học cách lắng nghe",
            "học được nhiều điều",
            "cần học thêm kiến thức",
            "trường đại học Bách khoa",
            "học bổng toàn phần",
        ],
    )
    def test_khong_doi(self, cau: str) -> None:
        assert sua_hoc_thanh_hop(cau) == cau


def test_khong_doi_van_ban_khong_lien_quan() -> None:
    assert sua_hoc_thanh_hop("hôm nay trời đẹp") == "hôm nay trời đẹp"
    assert sua_hoc_thanh_hop("") == ""
