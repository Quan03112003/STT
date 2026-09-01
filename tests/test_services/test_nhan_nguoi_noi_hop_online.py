"""Nhãn người nói trong họp ONLINE — mỗi người một track nên biết chắc ai đang nói.

Trước đây biên bản họp online mất hết danh tính: đo trên production có 43 đoạn ghi cứng
"Người nói" và 47 đoạn `speaker_label = NULL`, dù hệ thống biết thừa người gửi audio.
"""

from __future__ import annotations

import uuid

from src.services.meeting_end_transcription_service import _nhan_theo_moc


def test_doan_nam_gon_trong_mot_luot_nhan_dung_ten():
    u1, u2 = uuid.uuid4(), uuid.uuid4()
    cu = [(0, 5000, "Hùng", u1), (5000, 12000, "Thắng", u2)]

    assert _nhan_theo_moc(cu, 1000, 4000) == ("Hùng", u1)
    assert _nhan_theo_moc(cu, 6000, 9000) == ("Thắng", u2)


def test_doan_vat_qua_hai_luot_theo_ben_chong_lan_nhieu_hon():
    # Hai lần cắt đoạn (lúc họp và lúc chốt) không trùng ranh giới, nên phải chọn theo độ
    # chồng lấn thay vì đòi khớp chính xác.
    u1, u2 = uuid.uuid4(), uuid.uuid4()
    cu = [(0, 5000, "Hùng", u1), (5000, 12000, "Thắng", u2)]

    # 4000-7000: 1000ms thuộc Hùng, 2000ms thuộc Thắng.
    assert _nhan_theo_moc(cu, 4000, 7000) == ("Thắng", u2)


def test_khong_chong_lan_thi_de_trong_chu_khong_gan_bua():
    # Thà để trống còn hơn gán tên người không nói câu đó — biên bản sai danh tính còn tệ
    # hơn biên bản thiếu danh tính.
    cu = [(0, 5000, "Hùng", uuid.uuid4())]

    assert _nhan_theo_moc(cu, 20000, 25000) == (None, None)
    assert _nhan_theo_moc([], 0, 1000) == (None, None)
