"""Kiểm `MinutesFieldResolver` — điền biên bản bằng dữ liệu có cấu trúc, KHÔNG gọi LLM.

Toàn bộ object (AudioJob/Fact/TranscriptSegment/SummaryItem/TemplateField) dựng tay, KHÔNG
đụng DB — resolver thuần tính toán trên object truyền vào, cùng cách `test_field_mapper.py` đã
làm cho `FieldMapper`.
"""

import uuid
from datetime import date, datetime

from src.db.enums import FactType
from src.db.enums import ClaimType, CitationSourceType
from src.db.models import (
    AudioJob,
    Citation,
    Fact,
    SummaryItem,
    TemplateField,
    TranscriptSegment,
)
from src.services.minutes_field_resolver import (
    MinutesFieldResolver,
    chuan_hoa_field_key,
    la_truong_danh_sach,
    vai_cua_field_key,
)


def _job(
    *,
    title: str = "Họp chốt dự án",
    duration_sec: int | None = 4320,
    overview: str | None = None,
) -> AudioJob:
    job = AudioJob(user_id=uuid.uuid4(), title=title, status="done", source_object_key="x")
    job.created_at = datetime(2026, 8, 16, 9, 0, 0)
    job.duration_sec = duration_sec
    job.overview = overview
    return job


def _fact(
    *,
    loai: FactType,
    content: str,
    needs_review: bool = False,
    owner_user_id: uuid.UUID | None = None,
    due_date: date | None = None,
) -> Fact:
    f = Fact(
        type=loai.value,
        content=content,
        source_type="audio_job",
        source_id=None,
        needs_review=needs_review,
        owner_user_id=owner_user_id,
        due_date=due_date,
    )
    f.id = uuid.uuid4()
    return f


def _segment(
    *, start_ms: int = 0, speaker_label: str | None = None, speaker_person_id=None
) -> TranscriptSegment:
    seg = TranscriptSegment(
        job_id=None,
        start_ms=start_ms,
        end_ms=start_ms + 1000,
        text_raw="",
        text_cleaned="",
        speaker_label=speaker_label,
        speaker_person_id=speaker_person_id,
    )
    # `Citation.source_id` trỏ tới đây, nên đoạn phải có id ngay cả khi không đụng DB.
    seg.id = uuid.uuid4()
    return seg


def _trich_dan(*, item: SummaryItem, seg: TranscriptSegment, start_ms: int | None = None) -> Citation:
    return Citation(
        claim_type=ClaimType.SUMMARY_ITEM.value,
        claim_id=item.id,
        source_type=CitationSourceType.TRANSCRIPT_SEGMENT.value,
        source_id=seg.id,
        quote="",
        start_ms=start_ms if start_ms is not None else seg.start_ms,
    )


def _field(key: str, *, vai_goi_y: str | None = None) -> TemplateField:
    field_type = "list" if la_truong_danh_sach(key) else "text"
    return TemplateField(
        field_key=key,
        label=key,
        field_type=field_type,
        order_index=0,
        vai_goi_y=vai_goi_y,
    )


def _summary_item(*, order_index: int, content: str, topic: str | None = None) -> SummaryItem:
    item = SummaryItem(job_id=None, order_index=order_index, topic=topic, content=content)
    item.id = uuid.uuid4()
    return item


def _resolver(
    *, job=None, facts=None, segments=None, summary_items=None, ten_nguoi=None, trich_dan=None
) -> MinutesFieldResolver:
    return MinutesFieldResolver(
        job=job or _job(),
        facts=facts or [],
        segments=segments or [],
        summary_items=summary_items or [],
        ten_nguoi=ten_nguoi or {},
        trich_dan=trich_dan or [],
    )


# ---------------------------------------------------------------- chuan_hoa_field_key


def test_chuan_hoa_bo_dau_va_ky_tu_ngan_cach():
    assert chuan_hoa_field_key("Ngày họp") == "ngay_hop"
    assert chuan_hoa_field_key("ngay-hop") == "ngay_hop"
    assert chuan_hoa_field_key("NGAY_HOP") == "ngay_hop"
    assert chuan_hoa_field_key("  ngay   hop  ") == "ngay_hop"


def test_vai_cua_field_key_bi_danh_khac_nhau_cung_ra_mot_vai():
    assert vai_cua_field_key("ds_quyet_dinh") == "quyet_dinh"
    assert vai_cua_field_key("Các quyết định") == "quyet_dinh"
    assert vai_cua_field_key("quyet-dinh") == "quyet_dinh"


def test_vai_cua_field_key_nhan_cac_thanh_vien_co_mat_la_nguoi_tham_du():
    assert vai_cua_field_key("cac_thanh_vien_co_mat") == "nguoi_tham_du"


def test_vai_cua_field_key_khong_khop_tra_none():
    assert vai_cua_field_key("dia_diem") is None
    assert vai_cua_field_key("nguoi_ky") is None
    assert vai_cua_field_key("so_phieu_tan_thanh") is None
    assert vai_cua_field_key("giu_chuc_vu") is None


def test_la_truong_danh_sach_dung_cho_cac_vai_nhieu_dong():
    assert la_truong_danh_sach("ds_quyet_dinh") is True
    assert la_truong_danh_sach("ngay_hop") is False
    assert la_truong_danh_sach("dia_diem") is False


# ---------------------------------------------------------------- giai_quyet — điều phối


def test_truong_khong_thuoc_bo_tu_khoa_duoc_tra_lai_cho_field_mapper():
    resolver = _resolver()
    da_dien, con_lai = resolver.giai_quyet([_field("dia_diem"), _field("ngay_hop")])

    assert [f.field_key for f in con_lai] == ["dia_diem"]
    assert [r.field_key for r in da_dien] == ["ngay_hop"]


def test_khong_co_truong_nao_khop_thi_tra_rong_va_giu_nguyen_danh_sach():
    resolver = _resolver()
    da_dien, con_lai = resolver.giai_quyet([_field("dia_diem"), _field("nguoi_ky")])

    assert da_dien == []
    assert len(con_lai) == 2


def test_vai_tat_dinh_thang_vai_goi_y_khi_xung_dot():
    segments = [_segment(speaker_label="SPEAKER_00")]
    field = _field("cac_thanh_vien_co_mat", vai_goi_y="quyet_dinh")

    da_dien, con_lai = _resolver(segments=segments).giai_quyet([field])

    assert con_lai == []
    assert da_dien[0].value == "- SPEAKER_00"


def test_vai_goi_y_hop_le_duoc_dung_khi_key_khong_khop():
    field = _field("chu_de_tu_do", vai_goi_y="muc_dich")

    da_dien, con_lai = _resolver(job=_job(overview="Chốt kế hoạch quý.")).giai_quyet(
        [field]
    )

    assert con_lai == []
    assert da_dien[0].value == "Chốt kế hoạch quý."


def test_vai_goi_y_ngoai_tap_bi_bo_va_roi_xuong_field_mapper():
    field = _field("chu_de_tu_do", vai_goi_y="vai_llm_tu_bia")

    da_dien, con_lai = _resolver().giai_quyet([field])

    assert da_dien == []
    assert con_lai == [field]


def test_ngay_cap_khong_nhan_goi_y_ngay_hop_de_lay_ngay_cuoc_hop():
    field = _field("ngay_cap", vai_goi_y="ngay_hop")

    da_dien, con_lai = _resolver().giai_quyet([field])

    assert da_dien == []
    assert con_lai == [field]


# ---------------------------------------------------------------- metadata


def test_dien_tieu_de_va_ngay_hop_va_thoi_luong():
    resolver = _resolver(job=_job(title="Họp Q3", duration_sec=4500))
    da_dien, _ = resolver.giai_quyet(
        [_field("tieu_de_cuoc_hop"), _field("ngay_hop"), _field("thoi_luong")]
    )

    theo_key = {r.field_key: r for r in da_dien}
    assert theo_key["tieu_de_cuoc_hop"].value == "Họp Q3"
    assert theo_key["ngay_hop"].value == "16/08/2026"
    assert theo_key["thoi_luong"].value == "1 giờ 15 phút"


def test_thoi_luong_none_khi_chua_biet():
    resolver = _resolver(job=_job(duration_sec=None))
    da_dien, _ = resolver.giai_quyet([_field("thoi_luong")])
    assert da_dien[0].value is None
    assert da_dien[0].needs_review is True


def test_thoi_luong_duoi_1_phut():
    resolver = _resolver(job=_job(duration_sec=30))
    da_dien, _ = resolver.giai_quyet([_field("thoi_luong")])
    assert da_dien[0].value == "dưới 1 phút"


def test_muc_dich_lay_overview_va_khong_bia_khi_overview_rong():
    co_overview, _ = _resolver(
        job=_job(overview="Thống nhất kế hoạch phát hành.")
    ).giai_quyet([_field("muc_dich")])
    khong_overview, _ = _resolver(job=_job(overview=None)).giai_quyet(
        [_field("muc_dich")]
    )

    assert co_overview[0].value == "Thống nhất kế hoạch phát hành."
    assert co_overview[0].needs_review is True
    assert co_overview[0].reason_code == "SYNTHESIZED_VALUE"
    assert khong_overview[0].value is None
    assert khong_overview[0].needs_review is True


# ---------------------------------------------------------------- người tham dự


def test_nguoi_tham_du_uu_tien_ten_that_theo_thu_tu_xuat_hien():
    p1, p2 = uuid.uuid4(), uuid.uuid4()
    segments = [
        _segment(start_ms=0, speaker_person_id=p1, speaker_label="SPEAKER_00"),
        _segment(start_ms=1000, speaker_person_id=p2, speaker_label="SPEAKER_01"),
        _segment(start_ms=2000, speaker_person_id=p1, speaker_label="SPEAKER_00"),
    ]
    resolver = _resolver(segments=segments, ten_nguoi={p1: "An", p2: "Bình"})
    da_dien, _ = resolver.giai_quyet([_field("ds_nguoi_tham_du")])

    assert da_dien[0].value == "- An\n- Bình"


def test_nguoi_tham_du_chua_dat_ten_dung_nhan_tho():
    segments = [_segment(start_ms=0, speaker_label="SPEAKER_00")]
    resolver = _resolver(segments=segments)
    da_dien, _ = resolver.giai_quyet([_field("ds_nguoi_tham_du")])
    assert da_dien[0].value == "- SPEAKER_00"
    assert da_dien[0].needs_review is True


def test_nguoi_tham_du_rong_khi_khong_co_segment():
    resolver = _resolver(segments=[])
    da_dien, _ = resolver.giai_quyet([_field("ds_nguoi_tham_du")])
    assert da_dien[0].value is None
    assert da_dien[0].needs_review is True


# ---------------------------------------------------------------- quyết định / việc cần làm


def test_dien_quyet_dinh_tu_fact_type_decision():
    facts = [
        _fact(loai=FactType.DECISION, content="Dùng Cloudflare R2"),
        _fact(loai=FactType.DECISION, content="Deadline 20/08"),
        _fact(loai=FactType.INFO, content="Không liên quan"),
    ]
    resolver = _resolver(facts=facts)
    da_dien, _ = resolver.giai_quyet([_field("ds_quyet_dinh")])
    assert da_dien[0].value == "- Dùng Cloudflare R2\n- Deadline 20/08"
    assert da_dien[0].needs_review is True


def test_viec_can_lam_co_du_nguoi_va_han():
    nguoi = uuid.uuid4()
    facts = [
        _fact(
            loai=FactType.COMMITMENT,
            content="Viết báo cáo",
            owner_user_id=nguoi,
            due_date=date(2026, 8, 20),
        )
    ]
    resolver = _resolver(facts=facts, ten_nguoi={nguoi: "Chi"})
    da_dien, _ = resolver.giai_quyet([_field("ds_viec_can_lam")])
    assert da_dien[0].value == "- Viết báo cáo (Người thực hiện: Chi — Hạn: 20/08/2026)"
    assert da_dien[0].needs_review is True


def test_viec_can_lam_khong_co_nguoi_khong_co_han():
    facts = [_fact(loai=FactType.COMMITMENT, content="Xem lại hợp đồng")]
    resolver = _resolver(facts=facts)
    da_dien, _ = resolver.giai_quyet([_field("ds_viec_can_lam")])
    assert da_dien[0].value == "- Xem lại hợp đồng"


def test_viec_can_lam_co_han_khong_co_nguoi():
    facts = [
        _fact(loai=FactType.COMMITMENT, content="Gửi hợp đồng", due_date=date(2026, 9, 1))
    ]
    resolver = _resolver(facts=facts)
    da_dien, _ = resolver.giai_quyet([_field("ds_viec_can_lam")])
    assert da_dien[0].value == "- Gửi hợp đồng (Hạn: 01/09/2026)"


def test_van_de_ton_dong_gop_open_question_va_risk():
    facts = [
        _fact(loai=FactType.OPEN_QUESTION, content="Ai duyệt ngân sách?"),
        _fact(loai=FactType.RISK, content="Có thể trễ tiến độ"),
    ]
    resolver = _resolver(facts=facts)
    da_dien, _ = resolver.giai_quyet([_field("ds_van_de_ton_dong")])
    assert da_dien[0].value == (
        "- (Còn bỏ ngỏ) Ai duyệt ngân sách?\n- (Rủi ro) Có thể trễ tiến độ"
    )


def test_fact_needs_review_khong_lot_vao_bien_ban():
    """Hồi quy cổng dữ liệu: resolver KHÔNG tự lọc needs_review — nó tin fact truyền vào đã
    được `fill_document_job` lọc từ SQL. Test này giả lập fact chưa duyệt LỌT QUA (không nên
    xảy ra trong pipeline thật) để khẳng định resolver không có lớp lọc thứ hai gây nhầm lẫn
    logic — nếu behaviour đổi, test phải được cập nhật có chủ đích, không phải vô tình."""
    facts = [_fact(loai=FactType.DECISION, content="Chưa duyệt", needs_review=True)]
    resolver = _resolver(facts=facts)
    da_dien, _ = resolver.giai_quyet([_field("ds_quyet_dinh")])
    # `_loc_fact` chỉ lọc theo `type`, không theo `needs_review` — đúng thiết kế (§ file
    # header), vì tầng lọc needs_review thuộc về `fill_document_job` (một nguồn sự thật).
    assert da_dien[0].value == "- Chưa duyệt"


# ---------------------------------------------------------------- nội dung thảo luận


def test_noi_dung_thao_luan_dung_summary_items_theo_thu_tu():
    items = [
        _summary_item(order_index=1, topic="Ngân sách", content="Thống nhất 200 triệu"),
        _summary_item(order_index=0, topic=None, content="Mở đầu cuộc họp"),
    ]
    resolver = _resolver(summary_items=items)
    da_dien, _ = resolver.giai_quyet([_field("noi_dung_thao_luan")])
    assert da_dien[0].value == (
        "- Mở đầu cuộc họp\n- Ngân sách: Thống nhất 200 triệu"
    )
    assert da_dien[0].needs_review is True
    assert da_dien[0].reason_code == "SYNTHESIZED_VALUE"


# ---------------------------------------------------------------- kết quả trống là bình thường


def test_truong_khong_co_du_lieu_van_tra_ve_khong_bien_mat():
    resolver = _resolver()
    da_dien, con_lai = resolver.giai_quyet([_field("ds_quyet_dinh")])
    assert con_lai == []
    assert len(da_dien) == 1
    assert da_dien[0].value is None
    assert da_dien[0].needs_review is True
    assert da_dien[0].confidence == 0.0


def test_ket_qua_resolver_khong_bao_gio_co_candidates():
    facts = [_fact(loai=FactType.DECISION, content="A")]
    resolver = _resolver(facts=facts)
    da_dien, _ = resolver.giai_quyet([_field("ds_quyet_dinh")])
    assert da_dien[0].candidates == []


# ------------------------------------------------ y_kien_phat_bieu (2026-08-26)


def _canh_y_kien():
    """Hai người nói, ba ý tóm tắt — dựng đúng đường `SummaryItem -> Citation -> Segment`."""
    an = _segment(start_ms=1_000, speaker_label="Nguyễn Văn A")
    binh = _segment(start_ms=5_000, speaker_label="Trần Thị B")
    y1 = _summary_item(order_index=0, content="Đề xuất tăng ngân sách")
    y2 = _summary_item(order_index=1, content="Lo ngại tiến độ tuần 5")
    y3 = _summary_item(order_index=2, content="Chốt dùng T4 thay vì L4")
    trich = [
        _trich_dan(item=y1, seg=an),
        _trich_dan(item=y2, seg=binh),
        _trich_dan(item=y3, seg=an, start_ms=9_000),
    ]
    return [an, binh], [y1, y2, y3], trich


def test_y_kien_phat_bieu_gom_theo_nguoi_noi():
    """Mục này gom theo NGƯỜI ("ai nói gì"), khác `noi_dung_thao_luan` gom theo CHỦ ĐỀ."""
    segments, items, trich = _canh_y_kien()
    resolver = _resolver(segments=segments, summary_items=items, trich_dan=trich)

    ket_qua, _ = resolver.giai_quyet([_field("y_kien_phat_bieu")])

    gia_tri = ket_qua[0].value
    assert "Nguyễn Văn A:" in gia_tri
    assert "Trần Thị B:" in gia_tri
    assert "   - Đề xuất tăng ngân sách" in gia_tri
    assert "   - Chốt dùng T4 thay vì L4" in gia_tri


def test_y_kien_phat_bieu_sap_nguoi_theo_luot_noi_dau_tien():
    """Biên bản đọc theo diễn biến, không theo bảng chữ cái."""
    segments, items, trich = _canh_y_kien()
    resolver = _resolver(segments=segments, summary_items=items, trich_dan=trich)

    gia_tri = resolver.giai_quyet([_field("y_kien_phat_bieu")])[0][0].value

    assert gia_tri.index("Nguyễn Văn A:") < gia_tri.index("Trần Thị B:")


def test_y_kien_phat_bieu_khong_co_trich_dan_thi_de_trong():
    """Thiếu trích dẫn là KHÔNG suy ra được ai nói gì — để trống cho thư ký, không đoán."""
    segments, items, _ = _canh_y_kien()
    resolver = _resolver(segments=segments, summary_items=items, trich_dan=[])

    ket_qua, _ = resolver.giai_quyet([_field("y_kien_phat_bieu")])

    assert ket_qua[0].value is None
    assert ket_qua[0].needs_review is True


def test_y_kien_phat_bieu_mot_y_nhieu_nguoi_tinh_cho_nguoi_noi_som_nhat():
    """Chia cho tất cả sẽ nhân bản cùng một câu dưới nhiều tên, đọc như mọi người phát biểu y
    hệt nhau."""
    an = _segment(start_ms=1_000, speaker_label="Nguyễn Văn A")
    binh = _segment(start_ms=5_000, speaker_label="Trần Thị B")
    y1 = _summary_item(order_index=0, content="Đề xuất tăng ngân sách")
    trich = [
        _trich_dan(item=y1, seg=binh, start_ms=5_000),
        _trich_dan(item=y1, seg=an, start_ms=1_000),
    ]

    gia_tri = _resolver(
        segments=[an, binh], summary_items=[y1], trich_dan=trich
    ).giai_quyet([_field("y_kien_phat_bieu")])[0][0].value

    assert "Nguyễn Văn A:" in gia_tri
    assert "Trần Thị B:" not in gia_tri


def test_y_kien_phat_bieu_bat_moi_bi_danh_trong_mau_that():
    """Nhãn mẫu thật dài hơn hẳn từ khoá ngắn."""
    assert vai_cua_field_key("Ý kiến phát biểu của từng thành viên dự họp") is not None
    assert vai_cua_field_key("y_kien_cac_thanh_vien") is not None
