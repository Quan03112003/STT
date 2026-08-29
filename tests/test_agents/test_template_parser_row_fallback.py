"""Qwen là model chính; DeepSeek chỉ cứu ĐÚNG hàng Qwen trả về không dùng được.

Mỗi test ở đây đều đếm số lần DeepSeek bị gọi, vì thứ dễ hỏng nhất không phải "có cứu được
không" mà là "có lỡ gọi DeepSeek cho hàng Qwen đã làm đúng không". DeepSeek luôn được mock —
bộ test thường không tiêu tiền API.
"""

from types import SimpleNamespace

import pytest

from src.agents.nodes import template_parser as tp
from src.agents.nodes.placeholder_scanner import PlaceholderHit, PlaceholderPosition
from src.services.minutes_field_resolver import chuan_hoa_field_key
from src.services.modal_templateparser_v5 import TemplatePrediction, normalize_prediction
from src.services.templateparser_contract import (
    chuan_hoa_person_role,
    kiem_tra_du_doan,
)


def _hit(nhan: str = "Chủ trì: ") -> PlaceholderHit:
    return PlaceholderHit(
        "........", nhan, "", PlaceholderPosition(para_index=0), context_dong_truoc="Biên bản"
    )


def _settings(fallback: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        template_parser_compare=False,
        template_parser_backend="qwen_v5",
        template_parser_fallback_deepseek=fallback,
    )


def _tot(index: int, key: str = "chu_tri") -> tp.TruongSuyDoan:
    return tp.TruongSuyDoan(
        index=index, is_placeholder=True, field_key=key, label=key, field_type="text"
    )


def _hong(index: int, ly_do: str = "field_type_unsupported: 'date_time'") -> tp.TruongSuyDoan:
    return tp.TruongSuyDoan(
        index=index, is_placeholder=True, field_key="", ly_do_hong=ly_do, raw_output="{...}"
    )


class _DemDeepSeek:
    """Mock DeepSeek: đếm số lần gọi và ghi lại đúng những hit nào được đưa sang."""

    def __init__(self, tra_ve: list[tp.TruongSuyDoan] | None = None, no: bool = False):
        self.so_lan = 0
        self.hits_da_thay: list[list[PlaceholderHit]] = []
        self._tra_ve = tra_ve
        self._no = no

    async def __call__(self, hits, *, ten: str = ""):
        self.so_lan += 1
        self.hits_da_thay.append(list(hits))
        if self._no:
            raise RuntimeError("DeepSeek 500")
        if self._tra_ve is not None:
            return self._tra_ve
        return [
            tp.TruongSuyDoan(
                index=0,
                is_placeholder=True,
                field_key="nguoi_lap_bien_ban",
                label="Người lập biên bản",
                field_type="text",
            )
        ]


async def _chay(monkeypatch, hits, du_doan, deep, fallback=True):
    parser = tp.TemplateFieldParser()
    monkeypatch.setattr(tp, "get_settings", lambda: _settings(fallback))

    async def qwen(_hits):
        return du_doan

    monkeypatch.setattr(parser, "_qwen_predictions", qwen)
    monkeypatch.setattr(parser, "_suy_ten_tho", deep)
    return await parser._classify_hits(hits)


# --- 1. lô toàn hàng hợp lệ: KHÔNG được gọi DeepSeek lần nào -------------------------------
@pytest.mark.asyncio
async def test_lo_toan_hop_le_khong_goi_deepseek(monkeypatch):
    deep = _DemDeepSeek()
    ket_qua = await _chay(
        monkeypatch, [_hit(), _hit(), _hit()], [_tot(0), _tot(1, "dia_diem"), _tot(2, "ngay_hop")], deep
    )
    assert deep.so_lan == 0
    assert len(ket_qua) == 3


# --- 2 & 3. đúng số hàng hỏng = đúng số lần gọi -------------------------------------------
@pytest.mark.asyncio
async def test_mot_hang_hong_thi_dung_mot_lan_deepseek(monkeypatch):
    deep = _DemDeepSeek()
    hits = [_hit(), _hit()]
    await _chay(monkeypatch, hits, [_tot(0), _hong(1)], deep)
    assert deep.so_lan == 1
    # và DeepSeek chỉ được nhìn thấy đúng hàng hỏng
    assert deep.hits_da_thay[0] == [hits[1]]


@pytest.mark.asyncio
async def test_hai_hang_hong_thi_dung_hai_lan_deepseek(monkeypatch):
    deep = _DemDeepSeek()
    await _chay(monkeypatch, [_hit(), _hit(), _hit()], [_hong(0), _tot(1), _hong(2)], deep)
    assert deep.so_lan == 2


# --- 4. DeepSeek KHÔNG được ghi đè hàng Qwen hợp lệ ----------------------------------------
@pytest.mark.asyncio
async def test_deepseek_khong_ghi_de_hang_qwen_hop_le(monkeypatch):
    deep = _DemDeepSeek(
        tra_ve=[tp.TruongSuyDoan(index=0, is_placeholder=True, field_key="khac_han", field_type="text")]
    )
    ket_qua = await _chay(monkeypatch, [_hit(), _hit()], [_tot(0, "chu_tri"), _hong(1)], deep)
    keys = {f.field_key for f in ket_qua}
    assert "chu_tri" in keys, "hàng Qwen hợp lệ phải được giữ nguyên"
    assert deep.so_lan == 1


# --- 5. Qwen hỏng + DeepSeek tốt = cứu được ------------------------------------------------
@pytest.mark.asyncio
async def test_qwen_hong_deepseek_tot_thi_cuu_duoc(monkeypatch):
    deep = _DemDeepSeek()
    ket_qua = await _chay(monkeypatch, [_hit(), _hit()], [_tot(0), _hong(1)], deep)
    assert {f.field_key for f in ket_qua} == {"chu_tri", "nguoi_lap_bien_ban"}


# --- 6. Qwen hỏng + DeepSeek cũng hỏng = lô vẫn chạy, hàng đó biến mất chứ không giả hợp lệ -
@pytest.mark.asyncio
async def test_ca_hai_hong_thi_lo_van_chay(monkeypatch):
    deep = _DemDeepSeek(no=True)
    ket_qua = await _chay(monkeypatch, [_hit(), _hit()], [_tot(0), _hong(1)], deep)
    assert [f.field_key for f in ket_qua] == ["chu_tri"], "hàng tốt phải sống sót"
    assert deep.so_lan == 1


@pytest.mark.asyncio
async def test_deepseek_tra_ve_hang_van_khong_hop_le_thi_khong_nhan(monkeypatch):
    # DeepSeek trả về key không chuẩn tắc -> vẫn phải bị từ chối, không được lọt xuống DB.
    deep = _DemDeepSeek(
        tra_ve=[tp.TruongSuyDoan(index=0, is_placeholder=True, field_key="Ngày họp", field_type="text")]
    )
    ket_qua = await _chay(monkeypatch, [_hit(), _hit()], [_tot(0), _hong(1)], deep)
    assert [f.field_key for f in ket_qua] == ["chu_tri"]


# --- 7. tắt cờ fallback: không gọi DeepSeek, lô vẫn KHÔNG sập ------------------------------
@pytest.mark.asyncio
async def test_tat_fallback_thi_khong_goi_deepseek_va_lo_khong_sap(monkeypatch):
    deep = _DemDeepSeek()
    ket_qua = await _chay(
        monkeypatch, [_hit(), _hit()], [_tot(0), _hong(1)], deep, fallback=False
    )
    assert deep.so_lan == 0
    assert [f.field_key for f in ket_qua] == ["chu_tri"]


# --- 8, 9, 10. hợp đồng field_type / field_key ---------------------------------------------
def test_alias_date_time_van_ve_date():
    from src.modal.templateparser_v5 import _FIELD_TYPE_ALIASES

    assert _FIELD_TYPE_ALIASES["date_time"] == "date"
    assert _FIELD_TYPE_ALIASES["integer"] == "number"


def test_kieu_khong_ho_tro_van_hong_ra_mat():
    from src.modal.templateparser_v5 import _FIELD_TYPE_ALIASES, _normalise_model_response

    assert "vo_nghia" not in _FIELD_TYPE_ALIASES
    with pytest.raises(ValueError):
        _normalise_model_response(
            {"is_placeholder": True, "field_key": "chu_tri", "field_type": "vo_nghia"}
        )


def test_khoa_ngoai_dang_chuan_tac_bi_danh_la_hong():
    xau = normalize_prediction(
        TemplatePrediction(is_placeholder=True, field_key="Ngày họp", field_type="text")
    )
    assert not kiem_tra_du_doan(xau)


def test_khoa_openworld_tieng_viet_van_hop_le():
    """Prompt lúc train CHO PHÉP tự sinh khoá ngoài taxonomy — không được coi là hỏng,
    nếu không DeepSeek sẽ bị gọi cho một hành vi đúng thiết kế."""
    ok = normalize_prediction(
        TemplatePrediction(is_placeholder=True, field_key="nguoi_lien_he", field_type="text")
    )
    assert kiem_tra_du_doan(ok)


# --- 11, 12. vai_goi_y ---------------------------------------------------------------------
@pytest.mark.asyncio
async def test_semantic_group_khong_duoc_gan_thang_vao_vai_goi_y(monkeypatch):
    """`person_information` là NHÓM PHÂN LOẠI, không phải VAI. Gán chéo là bug cũ."""
    parser = tp.TemplateFieldParser()

    async def gia_lap(_candidates):
        return [
            normalize_prediction(
                TemplatePrediction(
                    is_placeholder=True,
                    field_key="chu_tri",
                    field_type="text",
                    semantic_group="person_information",
                )
            )
        ]

    monkeypatch.setattr(
        "src.services.modal_templateparser_v5.predict_candidates", gia_lap, raising=False
    )
    import src.agents.nodes.template_parser as mod

    monkeypatch.setattr(mod, "get_settings", lambda: _settings())
    du_doan = await parser._qwen_predictions([_hit()])
    assert du_doan[0].vai_goi_y != "person_information"
    assert "information" not in du_doan[0].vai_goi_y


@pytest.mark.parametrize(
    ("khoa", "vai_mong_doi"),
    [("ngay_hop", "ngay_hop"), ("noi_dung_thao_luan", "noi_dung_thao_luan")],
)
def test_khoa_chinh_tac_ra_dung_vai(khoa, vai_mong_doi):
    from src.services.minutes_field_resolver import vai_cua_field_key

    vai = vai_cua_field_key(khoa)
    assert vai is not None and vai.value == vai_mong_doi


@pytest.mark.parametrize("khoa", ["chu_tri", "nguoi_lap_bien_ban"])
def test_khoa_chinh_tac_khong_bi_bia_ra_vai_gia(khoa):
    """`chu_tri`/`nguoi_lap_bien_ban` là khoá HỢP LỆ nhưng không nằm trong `VAI_HOP_LE`.
    Không có vai thì phải để trống, tuyệt đối không nặn ra một vai trông có vẻ đúng."""
    from src.services.minutes_field_resolver import vai_cua_field_key

    assert chuan_hoa_field_key(khoa) == khoa
    assert vai_cua_field_key(khoa) is None


def test_khoa_la_khong_sinh_ra_vai_gia():
    from src.services.minutes_field_resolver import vai_cua_field_key

    assert vai_cua_field_key("khoa_khong_ai_biet_la_gi") is None


# --- 13. person_role: enum đóng ------------------------------------------------------------
@pytest.mark.parametrize(
    ("vao", "ra"),
    [
        ("MEETING_CHAIR", "MEETING_CHAIR"),
        ("meeting_chair", "MEETING_CHAIR"),
        ("MEMBER", "UNKNOWN"),
        ("president", "UNKNOWN"),
        ("", ""),
        (None, ""),
    ],
)
def test_person_role_khong_nhan_vai_tuy_tien(vao, ra):
    assert chuan_hoa_person_role(vao) == ra


def test_person_role_la_khong_bi_nuot_thanh_none():
    """`NONE` là khẳng định "ô này không có vai"; `UNKNOWN` là "không biết". Giá trị lạ
    phải thành `UNKNOWN` — biến nó thành `NONE` là bịa thêm thông tin."""
    assert chuan_hoa_person_role("MEMBER") != "NONE"
