"""Khoá ngưỡng gộp cụm diarization trong khoảng đã đo được là đúng cả hai chiều.

Ngưỡng này KHÔNG suy ra được từ lý thuyết — nó là kết quả quét thật 0,60-0,90 trên hai
file có đáp án biết trước (docs/architecture/17). Ra ngoài khoảng 0,78-0,84 là hỏng theo
một trong hai chiều, mà cả hai chiều đều làm biên bản họp sai:

  - quá thấp  -> tách 1 người thành nhiều, dựng ra người phát biểu không có thật
  - quá cao   -> dồn nhiều người thành một, mất hẳn việc ai nói câu nào

Test này tồn tại để lần sau ai chỉnh ngưỡng thì phải đo lại rồi mới sửa mốc ở đây, chứ
không chỉnh mò rồi để đó.
"""

from src.config import Settings

KHOANG_DUNG = (0.78, 0.84)


def test_nguong_nam_trong_khoang_da_do():
    thap, cao = KHOANG_DUNG
    assert thap <= Settings().diarization_cluster_threshold <= cao


def test_khong_quay_ve_muc_tach_thua_cu():
    """0,72 là mức cũ — đo thật cho thấy nó tách bài giảng 1 người thành 2."""
    assert Settings().diarization_cluster_threshold > 0.72


def test_khong_cao_toi_muc_gop_nham():
    """0,90 dồn hội thoại 4 người xuống còn 3."""
    assert Settings().diarization_cluster_threshold < 0.90
