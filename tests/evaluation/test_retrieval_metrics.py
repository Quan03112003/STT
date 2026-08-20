"""Hit@K / Recall@K / MRR trên dữ liệu tổng hợp nhỏ, kiểm được bằng tay.

Retrieval thật cần DB + ACL + embedding; ở đây chỉ kiểm CÔNG THỨC. Sai công thức thì mọi
so sánh No-Rewrite vs QueryRewriter đều vô nghĩa, nên phần này phải đúng tuyệt đối.
"""

import pytest

from src.evaluation.metrics import (
    aggregate_retrieval_metrics,
    retrieval_delta,
    retrieval_metrics,
)


def test_vi_du_chuan_cua_leader() -> None:
    """gold=[F2,F5], retrieved=[F1,F2,F9,F5] — con số leader chốt trong yêu cầu."""
    kq = retrieval_metrics(["F2", "F5"], ["F1", "F2", "F9", "F5"])

    assert kq["status"] == "OK"
    assert kq["hit_at_1"] == 0.0
    assert kq["hit_at_3"] == 1.0
    assert kq["recall_at_3"] == 0.5
    assert kq["recall_at_5"] == 1.0
    assert kq["mrr"] == 0.5
    assert kq["first_relevant_rank"] == 2


def test_khong_tim_thay_gi_lien_quan() -> None:
    kq = retrieval_metrics(["F7"], ["F1", "F2", "F3"])

    assert kq["mrr"] == 0.0
    assert kq["first_relevant_rank"] == 0
    assert all(kq[f"hit_at_{k}"] == 0.0 for k in (1, 3, 5, 10))
    assert all(kq[f"recall_at_{k}"] == 0.0 for k in (1, 3, 5, 10))


def test_lien_quan_ngay_rank_1() -> None:
    kq = retrieval_metrics(["F1"], ["F1", "F2", "F3"])

    assert kq["mrr"] == 1.0
    assert kq["hit_at_1"] == 1.0
    assert kq["recall_at_1"] == 1.0


def test_nhieu_gold_recall_tang_dan_theo_k() -> None:
    kq = retrieval_metrics(["F2", "F4", "F9"], ["F1", "F2", "F3", "F4", "F5", "F6", "F9"])

    assert kq["recall_at_1"] == 0.0
    assert kq["recall_at_3"] == pytest.approx(1 / 3)
    assert kq["recall_at_5"] == pytest.approx(2 / 3)
    assert kq["recall_at_10"] == 1.0
    assert kq["mrr"] == 0.5


def test_id_trung_lap_khong_an_mat_o_trong_top_k() -> None:
    """Retriever trả trùng ID -> khử trước khi cắt K.

    Nếu khử sau, 'F1' lặp 2 lần chiếm hết Top-2 và Recall@2 tụt xuống 0 một cách giả tạo.
    """
    kq = retrieval_metrics(["F5"], ["F1", "F1", "F5"], k_values=(1, 2, 3))

    assert kq["retrieved_count"] == 2
    assert kq["hit_at_2"] == 1.0
    assert kq["recall_at_2"] == 1.0
    assert kq["mrr"] == 0.5


def test_gold_rong_la_case_khong_hop_le_khong_chia_cho_0() -> None:
    kq = retrieval_metrics([], ["F1", "F2"])

    assert kq["status"] == "INVALID"
    assert kq["reason"] == "empty_gold"
    assert "recall_at_5" not in kq


def test_retrieved_rong_van_do_duoc() -> None:
    kq = retrieval_metrics(["F1"], [])

    assert kq["status"] == "OK"
    assert kq["mrr"] == 0.0
    assert kq["recall_at_5"] == 0.0


def test_k_khong_duong_bi_tu_choi() -> None:
    with pytest.raises(ValueError, match="nguyên dương"):
        retrieval_metrics(["F1"], ["F1"], k_values=(0, 5))


def test_tong_hop_bo_qua_case_khong_hop_le() -> None:
    cases = [
        retrieval_metrics(["F1"], ["F1"]),
        retrieval_metrics(["F2"], ["F9", "F2"]),
        retrieval_metrics([], ["F1"]),
    ]
    tong = aggregate_retrieval_metrics(cases)

    assert tong["status"] == "OK"
    assert tong["case_count"] == 3
    assert tong["valid_case_count"] == 2
    assert tong["invalid_case_count"] == 1
    assert tong["mrr"] == pytest.approx((1.0 + 0.5) / 2)
    assert tong["recall_at_5"] == 1.0


def test_khong_case_hop_le_nao_thi_blocked_chu_khong_phai_0() -> None:
    """Đúng lỗi đã xảy ra ở eval/results/current/: thiếu dữ liệu bị ghi thành 0.0."""
    tong = aggregate_retrieval_metrics([retrieval_metrics([], ["F1"])])

    assert tong["status"] == "BLOCKED"
    assert tong["reason"] == "no_valid_case"
    assert "recall_at_5" not in tong
    assert "mrr" not in tong


def test_tong_hop_rong_cung_blocked() -> None:
    assert aggregate_retrieval_metrics([])["status"] == "BLOCKED"


def test_delta_hai_nhanh() -> None:
    khong_viet_lai = aggregate_retrieval_metrics([retrieval_metrics(["F5"], ["F1", "F2", "F5"])])
    co_viet_lai = aggregate_retrieval_metrics([retrieval_metrics(["F5"], ["F5", "F1", "F2"])])
    delta = retrieval_delta(khong_viet_lai, co_viet_lai)

    assert delta["status"] == "OK"
    assert delta["delta_mrr"] == pytest.approx(1.0 - 1 / 3)
    assert delta["delta_hit_at_1"] == 1.0
    assert delta["delta_recall_at_5"] == 0.0


def test_delta_khi_mot_ben_blocked() -> None:
    chan = aggregate_retrieval_metrics([])
    on = aggregate_retrieval_metrics([retrieval_metrics(["F1"], ["F1"])])

    assert retrieval_delta(chan, on)["status"] == "BLOCKED"
    assert retrieval_delta(on, chan)["status"] == "BLOCKED"


def test_uuid_va_chuoi_so_khop_nhau() -> None:
    """gold ghi dạng chuỗi, retriever trả UUID — phải so được, vì runner ép str()."""
    import uuid

    fact_id = uuid.UUID("11111111-1111-1111-1111-111111111111")
    kq = retrieval_metrics([str(fact_id)], [fact_id])

    assert kq["hit_at_1"] == 1.0
