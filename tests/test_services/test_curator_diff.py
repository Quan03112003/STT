"""Căn RAW ↔ CLEANED theo từ — nguồn của màu VÀNG và của mốc bấm-nghe."""

from __future__ import annotations

from src.services.curator_diff import (
    STATUS_CORRECTED,
    STATUS_UNCHANGED,
    build_correction_spans,
    count_corrected,
)

WORDS = [
    {"text": "em", "start_ms": 100, "end_ms": 200, "p": 0.95},
    {"text": "đang", "start_ms": 200, "end_ms": 300, "p": 0.93},
    {"text": "dùng", "start_ms": 300, "end_ms": 400, "p": 0.91},
    {"text": "me", "start_ms": 12100, "end_ms": 12250, "p": 0.31},
    {"text": "mô", "start_ms": 12250, "end_ms": 12420, "p": 0.22},
    {"text": "ri", "start_ms": 12420, "end_ms": 12680, "p": 0.44},
    {"text": "cho", "start_ms": 12700, "end_ms": 12800, "p": 0.90},
    {"text": "ai", "start_ms": 12800, "end_ms": 12900, "p": 0.30},
    {"text": "dần", "start_ms": 12900, "end_ms": 13000, "p": 0.33},
]
RAW = "em đang dùng me mô ri cho ai dần"


def test_chi_to_dung_chu_bi_sua():
    spans = build_correction_spans(RAW, "em đang dùng memory cho agent", WORDS)
    sua = [s for s in spans if s["status"] == STATUS_CORRECTED]

    assert [s["text"] for s in sua] == ["memory", "agent"]
    assert [s["raw_text"] for s in sua] == ["me mô ri", "ai dần"]
    assert [s["text"] for s in spans if s["status"] == STATUS_UNCHANGED] == [
        "em", "đang", "dùng", "cho",
    ]


def test_nhieu_tu_tho_thanh_mot_tu_sach_lay_hop_moc():
    spans = build_correction_spans(RAW, "em đang dùng memory cho agent", WORDS)
    memory = next(s for s in spans if s["text"] == "memory")

    assert (memory["start_ms"], memory["end_ms"]) == (12100, 12680), "hợp mốc 'me mô ri'"
    assert memory["p"] == 0.22, "xác suất thấp nhất trong các từ thô bị thay"


def test_mot_tu_tho_thanh_nhieu_tu_sach():
    words = [{"text": "kubơnêtít", "start_ms": 5000, "end_ms": 5600, "p": 0.2}]
    spans = build_correction_spans("kubơnêtít", "Kubernetes cluster", words)

    assert len(spans) == 1
    assert spans[0]["status"] == STATUS_CORRECTED
    assert spans[0]["text"] == "Kubernetes cluster"
    assert (spans[0]["start_ms"], spans[0]["end_ms"]) == (5000, 5600)


def test_khong_sua_gi_thi_khong_co_span_vang():
    spans = build_correction_spans(RAW, RAW, WORDS)

    assert count_corrected(spans) == 0
    assert all(s["status"] == STATUS_UNCHANGED for s in spans)
    # Vẫn giữ p/mốc từng từ để logic tô ĐỎ chạy y như trước.
    assert spans[4]["p"] == 0.22


def test_dau_cau_va_viet_hoa_khong_bi_tinh_la_sua():
    """Nếu tính, gần như MỌI chữ cuối câu sẽ vàng và màu vàng mất hết ý nghĩa."""
    spans = build_correction_spans("hôm nay chúng ta họp", "Hôm nay chúng ta họp.", None)

    assert count_corrected(spans) == 0
    assert spans[0]["text"] == "Hôm" and spans[0]["raw_text"] == "hôm"


def test_xoa_tu_khong_sinh_span_va_khong_lam_hong_can():
    spans = build_correction_spans("à à mình họp nhé", "mình họp nhé", None)

    assert [s["text"] for s in spans] == ["mình", "họp", "nhé"]
    assert count_corrected(spans) == 0


def test_khong_khoi_phuc_duoc_moc_tung_tu_thi_lui_ve_moc_ca_doan():
    """`words` lệch với `text_raw` (người dùng đã sửa tay) -> KHÔNG bịa mốc."""
    spans = build_correction_spans(
        "me mô ri", "memory", [{"text": "khác hẳn", "start_ms": 1, "end_ms": 2, "p": 0.5}],
        segment_start_ms=7000, segment_end_ms=9000,
    )

    assert spans[0]["status"] == STATUS_CORRECTED
    assert (spans[0]["start_ms"], spans[0]["end_ms"]) == (7000, 9000), "bấm-nghe không được chết"


def test_chua_co_ban_sach_thi_khong_co_span():
    assert build_correction_spans(RAW, None, WORDS) == []
    assert build_correction_spans(RAW, "", WORDS) == []


# ---------------------------------------------------------------------------
# Ba trạng thái mã hoá bằng hai cột: vàng / đỏ / không tô
# ---------------------------------------------------------------------------

from src.services.curator_diff import is_curator_authored, is_curator_unresolved  # noqa: E402


def test_deepseek_sua_duoc_thi_la_vang_khong_phai_do():
    assert is_curator_authored("me mô ri", "memory", "curator") is True
    assert is_curator_unresolved("me mô ri", "memory", "curator") is False


def test_deepseek_khong_sua_duoc_thi_la_do_khong_phai_vang():
    """Đã trả tiền một lượt DeepSeek mà chữ y nguyên -> rủi ro còn nguyên -> ĐỎ."""
    assert is_curator_unresolved("me mô ri", "me mô ri", "curator") is True
    assert is_curator_authored("me mô ri", "me mô ri", "curator") is False


def test_chua_qua_router_thi_khong_do_khong_vang():
    """Khác hẳn ca trên: đoạn dưới ngưỡng chưa từng được xét, không có gì để cảnh báo."""
    assert is_curator_unresolved("me mô ri", None, None) is False
    assert is_curator_authored("me mô ri", None, None) is False


def test_nguoi_dung_sua_khong_bao_gio_bi_tinh_la_curator():
    assert is_curator_unresolved("me mô ri", "me mô ri", "human") is False
    assert is_curator_authored("me mô ri", "bộ nhớ", "human") is False


def test_dong_lich_su_khong_ro_tac_gia_thi_im_lang():
    """`text_cleaned_by IS NULL` trên dòng đã cleaned -> không suy diễn theo hướng nào."""
    assert is_curator_unresolved("a b c", "a b c", None) is False
    assert is_curator_authored("a b c", "A b c.", None) is False
