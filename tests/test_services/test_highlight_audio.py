"""Kiểm thử cắt-ghép highlight audio bằng ffmpeg.

Tách hai tầng: `chuan_bi_doan` là logic thuần (đệm/gộp/cắt trần) — test nhanh, không cần
ffmpeg; `cat_highlight_bytes` mới thật sự gọi ffmpeg và được đánh dấu để bỏ qua khi thiếu
binary.
"""

from __future__ import annotations

import math
import struct
import wave
from io import BytesIO

import pytest

from src.services.highlight_audio_service import (
    GOP_KHI_CACH_DUOI_S,
    MAX_TONG_S,
    MIN_DOAN_S,
    PAD_SAU_S,
    PAD_TRUOC_S,
    cat_highlight_bytes,
    chuan_bi_doan,
)


class TestChuanBiDoan:
    def test_khong_co_highlight_thi_tra_rong(self) -> None:
        assert chuan_bi_doan([]) == []

    def test_them_dem_hai_dau(self) -> None:
        (doan,) = chuan_bi_doan([(10_000, 15_000)])
        assert doan.start_s == pytest.approx(10.0 - PAD_TRUOC_S)
        assert doan.end_s == pytest.approx(15.0 + PAD_SAU_S)

    def test_khong_de_start_am(self) -> None:
        """Highlight ngay đầu file: đệm không được đẩy mốc xuống dưới 0."""
        (doan,) = chuan_bi_doan([(100, 3_000)])
        assert doan.start_s == 0.0

    def test_khong_vuot_qua_thoi_luong_file(self) -> None:
        (doan,) = chuan_bi_doan([(5_000, 9_800)], tong_thoi_luong_s=10.0)
        assert doan.end_s == pytest.approx(10.0)

    def test_bo_doan_qua_ngan(self) -> None:
        """Đoạn ngắn hơn ngưỡng nghe như tiếng nhiễu — phải bị loại."""
        qua_ngan = int((MIN_DOAN_S - PAD_TRUOC_S - PAD_SAU_S) * 1000) - 200
        assert chuan_bi_doan([(0, max(qua_ngan, 1))], tong_thoi_luong_s=0.2) == []

    def test_gop_hai_doan_gan_nhau(self) -> None:
        ket_qua = chuan_bi_doan([(0, 3_000), (3_500, 6_000)])
        assert len(ket_qua) == 1
        assert ket_qua[0].end_s == pytest.approx(6.0 + PAD_SAU_S)

    def test_giu_rieng_hai_doan_cach_xa(self) -> None:
        cach_xa = int((GOP_KHI_CACH_DUOI_S + 2.0) * 1000)
        ket_qua = chuan_bi_doan([(0, 3_000), (3_000 + cach_xa, 6_000 + cach_xa)])
        assert len(ket_qua) == 2

    def test_sap_xep_theo_thoi_gian(self) -> None:
        """LLM có thể trả mốc không theo thứ tự — bản highlight vẫn phải đúng dòng thời gian."""
        ket_qua = chuan_bi_doan([(60_000, 65_000), (10_000, 15_000)])
        assert [round(d.start_s) for d in ket_qua] == [10, 60]

    def test_cat_bot_khi_vuot_tran(self) -> None:
        moc = [(i * 60_000, i * 60_000 + 50_000) for i in range(20)]
        tong = sum(d.duration_s for d in chuan_bi_doan(moc))
        assert tong <= MAX_TONG_S

    def test_luon_giu_it_nhat_mot_doan(self) -> None:
        """Một đoạn dài hơn cả trần: vẫn phải trả về, không được trả rỗng."""
        ket_qua = chuan_bi_doan([(0, int((MAX_TONG_S + 100) * 1000))])
        assert len(ket_qua) == 1


def _wav_thu(giay: float = 12.0, sr: int = 16000) -> bytes:
    """WAV sine để ffmpeg có đầu vào thật, không phụ thuộc file trong repo."""
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        frames = bytearray()
        for i in range(int(sr * giay)):
            v = int(12000 * math.sin(2 * math.pi * 440 * i / sr))
            frames += struct.pack("<h", v)
        w.writeframes(bytes(frames))
    return buf.getvalue()


def _co_ffmpeg() -> bool:
    from src.services.highlight_audio_service import HighlightAudioError, tim_ffmpeg

    try:
        tim_ffmpeg()
        return True
    except HighlightAudioError:
        return False


@pytest.mark.skipif(not _co_ffmpeg(), reason="cần ffmpeg")
class TestCatThat:
    def test_cat_ghep_ra_file_mp3(self) -> None:
        du_lieu = cat_highlight_bytes(
            _wav_thu(12.0),
            [(1_000, 3_000), (7_000, 9_000)],
            duoi_nguon=".wav",
            tong_thoi_luong_s=12.0,
        )
        assert du_lieu
        assert len(du_lieu) > 500
        # ID3 hoặc frame sync của MP3
        assert du_lieu[:3] == b"ID3" or du_lieu[0] == 0xFF

    def test_khong_co_moc_thi_tra_none(self) -> None:
        assert cat_highlight_bytes(_wav_thu(5.0), [], duoi_nguon=".wav") is None

    def test_ket_qua_ngan_hon_ban_goc(self) -> None:
        """Bản highlight phải NGẮN hơn file gốc — đó là mục đích của nó."""
        goc = _wav_thu(30.0)
        du_lieu = cat_highlight_bytes(
            goc, [(2_000, 5_000)], duoi_nguon=".wav", tong_thoi_luong_s=30.0
        )
        assert du_lieu is not None
        assert len(du_lieu) < len(goc)
