"""Kiểm thử hậu xử lý transcript theo NGỮ CẢNH CUỘC HỌP THẬT, không theo bộ test WER.

Vì sao cần file này: `data/testaudio` chỉ có 9 file bản tin thời sự. Tối ưu bám theo
chúng dễ sinh ra quy tắc chỉ đúng với chúng (overfit) và làm hỏng cuộc họp thật —
họp nội bộ có tên dự án riêng, thuật ngữ kỹ thuật, tiếng Anh chêm dày đặc, người nói
ngắt quãng. WER trên bộ test KHÔNG bắt được các ca đó.

Các test dưới đây mô tả HÀNH VI ĐÚNG mong muốn, độc lập với bất kỳ file audio nào.
"""

from __future__ import annotations

import pytest

from src.services.transcript_postprocess import clean_transcript_text


def sach(text: str) -> str:
    """Làm sạch rồi HẠ CHỮ THƯỜNG chữ đầu câu.

    Các test trong file này kiểm tra NỘI DUNG (không mất chữ, không sai chính tả),
    không kiểm tra viết hoa. Từ khi `clean_transcript_text` viết hoa đầu câu (đúng văn
    phong biên bản, và WER bỏ qua hoa/thường vì dùng casefold), so sánh nguyên văn sẽ
    hỏng hàng loạt vì lý do không liên quan tới điều đang kiểm.
    """
    ket_qua = clean_transcript_text(text, language="vi")
    if ket_qua and text and text[:1].islower():
        ket_qua = ket_qua[:1].lower() + ket_qua[1:]
    return ket_qua


class TestKhongMatNoiDung:
    """Ưu tiên số một: KHÔNG được xoá mất nội dung thật của biên bản."""

    @pytest.mark.parametrize(
        "cau",
        [
            "doanh nghiệp FDI và CEO",
            "công ty vietnam report",
            "dự án The Forest City",
            "hợp tác với Samsung Electronics Vietnam",
            "triển khai module authentication service",
            "anh Tuấn trình bày KPI của team marketing",
            "ký hợp đồng với Microsoft Azure",
            "chuyển sang dùng PostgreSQL thay MySQL",
            "team backend deploy lên AWS Lambda",
            "khách hàng phản hồi về UI UX",
        ],
    )
    def test_giu_nguyen_cau_ket_thuc_bang_tu_nuoc_ngoai(self, cau: str) -> None:
        """Câu họp rất hay kết thúc bằng tên riêng/thuật ngữ tiếng Anh."""
        assert sach(cau).strip() == cau.strip()

    @pytest.mark.parametrize(
        "cau",
        [
            "doanh nghiep kinh doanh bat dong san",
            "cong ty co phan xay dung so mot",
            "anh Nam bao cao tinh hinh kinh doanh",
        ],
    )
    def test_giu_cau_tieng_viet_viet_khong_dau(self, cau: str) -> None:
        """Âm tiết tiếng Việt không dấu vẫn là chữ Latin — không được coi là rác."""
        assert sach(cau).strip() == cau.strip()

    def test_khong_tra_ve_rong_khi_dau_vao_co_noi_dung(self) -> None:
        cac_cau = [
            "báo cáo GDP quý 3",
            "dự án ERP của công ty",
            "họp review sprint hôm nay",
        ]
        for cau in cac_cau:
            assert sach(cau).strip(), f"mất trắng nội dung: {cau!r}"


class TestVanCatDuocRac:
    """Vẫn phải dọn được rác decoder — nếu không thì bản vá thành vô dụng."""

    @pytest.mark.parametrize(
        "cau,phan_giu",
        [
            ("cuộc họp kết thúc thank you for watching", "cuộc họp kết thúc"),
            ("nội dung chính please subscribe", "nội dung chính"),
            ("kết luận cuối cùng okay okay okay", "kết luận cuối cùng"),
        ],
    )
    def test_cat_duoi_rac_giu_phan_tieng_viet(self, cau: str, phan_giu: str) -> None:
        ket_qua = sach(cau)
        assert ket_qua.startswith(phan_giu)
        assert "subscribe" not in ket_qua.lower()
        assert "thank you" not in ket_qua.lower()


class TestChuanHoaKhongLamHong:
    """Chuẩn hoá phải đúng chính tả tiếng Việt, không được áp bừa."""

    @pytest.mark.parametrize(
        "cau",
        [
            "hoàn thành nhiệm vụ",
            "hoạt động kinh doanh",
            "toàn bộ dự án",
            "đoạn đường phía trước",
            "khoảng cách giữa hai bên",
            "kế hoạch quý bốn",
        ],
    )
    def test_khong_doi_chinh_ta_dung(self, cau: str) -> None:
        """"hoàn/hoạt/toàn/đoạn/khoảng" là chính tả DUY NHẤT đúng."""
        assert sach(cau).strip() == cau.strip()

    @pytest.mark.parametrize(
        "goc,mong_doi",
        [
            ("hoá đơn", "hóa đơn"),
            ("khoẻ mạnh", "khỏe mạnh"),
            ("toà nhà", "tòa nhà"),
        ],
    )
    def test_chuan_hoa_dau_thanh(self, goc: str, mong_doi: str) -> None:
        assert sach(goc).strip() == mong_doi

    @pytest.mark.parametrize(
        "goc,chua",
        [
            ("vốn ép đi ai tăng mạnh", "FDI"),
            ("giám đốc xi i âu phát biểu", "CEO"),
        ],
    )
    def test_ghep_viet_tat_bi_doc_roi(self, goc: str, chua: str) -> None:
        assert chua in sach(goc)


class TestNguCanhHopThat:
    """Các đoạn giống biên bản họp thật — nhiều rủi ro cùng lúc."""

    def test_doan_hop_ky_thuat(self) -> None:
        cau = (
            "anh Minh báo cáo tiến độ module authentication đã xong "
            "phần integration với API gateway"
        )
        ket_qua = sach(cau)
        for tu in ["Minh", "authentication", "integration", "API"]:
            assert tu in ket_qua, f"mất {tu!r} khỏi biên bản"

    def test_doan_hop_kinh_doanh(self) -> None:
        cau = "quý này doanh thu tăng 15% nhờ hợp đồng với đối tác Singapore"
        ket_qua = sach(cau)
        assert "15%" in ket_qua
        assert "Singapore" in ket_qua

    def test_cau_dai_nhieu_thuat_ngu_tieng_anh(self) -> None:
        cau = (
            "team product đề xuất chuyển roadmap sang mô hình agile "
            "với sprint hai tuần và daily standup"
        )
        assert sach(cau).strip() == cau.strip()
