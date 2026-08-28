"""Chuyển `.doc` (Word 97-2003) sang `.docx` để phần còn lại của hệ thống đọc được.

=== VÌ SAO CẦN ===

`.doc` là định dạng nhị phân OLE2 đời cũ, hoàn toàn khác `.docx` (một file zip chứa XML).
`python-docx`/`docxtpl` — thứ mà cả luồng quét mẫu lẫn luồng render dựa vào — chỉ đọc được
`.docx`. Trước đây upload `.doc` bị chặn thẳng ở `_kiem_tra_file` với lời nhắn "mở bằng Word
rồi lưu lại thành .docx", tức đẩy việc thủ công sang người dùng.

Nhưng mẫu biên bản của các phòng hành chính rất hay còn ở `.doc` — mẫu soạn từ lâu, chuyền tay
nhau qua nhiều năm. Bắt họ tự chuyển từng file là rào cản không đáng có, trong khi hệ thống đã
sẵn LibreOffice cho việc xuất PDF: chính nó chuyển `.doc` -> `.docx` được, cùng một hạ tầng.

=== CHUYỂN MỘT LẦN LÚC UPLOAD, KHÔNG CHUYỂN MỖI LẦN DÙNG ===

Bản `.docx` sau khi chuyển là thứ được lưu lên R2 và dùng cho mọi bước sau (quét mục, chèn
biến Jinja, render, xuất). Chuyển đi chuyển lại mỗi lần đọc thì vừa chậm vừa rủi ro: mỗi lần
LibreOffice dàn lại trang là một lần kết quả có thể xê dịch, mà biên bản thì cần bản đã duyệt
giữ nguyên. `original_filename` vẫn giữ tên `.doc` gốc để người dùng nhận ra file mình đã tải.

=== BA NHÁNH, GIỐNG `docx_to_pdf` ===

Cố ý dùng lại đúng thứ tự ưu tiên và đúng các hàm dò nhánh của `docx_to_pdf`, thay vì viết bản
sao thứ hai: hai module chuyển đổi mà dò LibreOffice theo hai cách khác nhau thì sớm muộn cũng
lệch nhau, và lệch ở đây nghĩa là bản in ở máy dev khác production.

Khác một điểm quan trọng so với `docx_to_pdf`: ở đó chuyển hụt chỉ làm mất tab xem trước PDF,
người dùng vẫn lùi về `docx-preview` được. Ở đây chuyển hụt nghĩa là **không nhận được file**,
nên người gọi phải báo lỗi rõ ràng chứ không im lặng bỏ qua.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from src.config import get_settings
from src.core.logging import get_logger
from src.services.docx_to_pdf import (
    _HAN_GIO_GIAY,
    _co_modal,
    _co_word,
    _tim_soffice,
)

logger = get_logger(__name__)

# Chữ ký OLE2 Compound File — đầu mọi file Office nhị phân đời cũ (.doc/.xls/.ppt).
_CHU_KY_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# `wdFormatXMLDocument` — hằng số của Word COM cho `.docx`.
_WD_FORMAT_DOCX = 12


def la_doc_doi_cu(data: bytes) -> bool:
    """File có phải `.doc` nhị phân đời cũ không — nhận theo NỘI DUNG, không theo đuôi tên.

    Đuôi tên là thứ người dùng đổi được (và hay đổi nhầm — chính là ca lỗi "đổi tên một file
    khác thành .docx" mà thông báo cũ nói tới). Chữ ký OLE2 thì nằm trong file.

    Lưu ý phạm vi: `.xls`/`.ppt` cũng mang đúng chữ ký này. Không cố phân biệt ở đây — cứ để
    LibreOffice thử chuyển, nó thất bại thì người gọi báo lỗi. Tự đoán loại con của OLE2 cần
    đọc cả cây thư mục trong file, đắt hơn nhiều so với cái nó tiết kiệm được.
    """
    return data[:8] == _CHU_KY_OLE2


def bo_chuyen_kha_dung() -> str | None:
    """Tên nhánh sẽ dùng (`"modal"` | `"libreoffice"` | `"word"`), hoặc `None`.

    Không dùng lại `docx_to_pdf.bo_chuyen_kha_dung()`: ở đó `pdf_backend="off"` nghĩa là "tắt
    tab xem trước PDF", một lựa chọn về GIAO DIỆN. Tắt tab đó mà kéo theo việc không nhận được
    file `.doc` nữa là hai chuyện chẳng liên quan bị buộc vào nhau.
    """
    if _co_modal():
        return "modal"
    if _tim_soffice() is not None:
        return "libreoffice"
    if sys.platform == "win32" and _co_word():
        return "word"
    return None


def chuyen_doc_sang_docx(doc_bytes: bytes) -> bytes | None:
    """`.doc` -> `.docx`. `None` khi không có bộ chuyển nào hoặc chuyển thất bại.

    KHÔNG đệm kết quả, khác `docx_to_pdf`: ở đó cùng một bản nháp bị xem đi xem lại trong lúc
    người dùng sửa từng trường, nên đệm ăn ngay. Ở đây mỗi file chỉ chuyển đúng một lần trong
    đời nó — đệm chỉ tổ giữ mấy chục MB vô ích.
    """
    nhanh = bo_chuyen_kha_dung()
    if nhanh == "modal":
        ket_qua = _bang_modal(doc_bytes)
        if ket_qua is not None:
            return ket_qua
        logger.warning("Modal chuyển .doc thất bại — thử bộ chuyển cục bộ")

    soffice = _tim_soffice()
    if soffice is not None:
        return _bang_libreoffice(soffice, doc_bytes)
    if sys.platform == "win32" and _co_word():
        return _bang_word(doc_bytes)
    logger.warning("Không có LibreOffice lẫn Word — không chuyển được .doc")
    return None


# --------------------------------------------------------------------- nhánh


def _bang_modal(doc_bytes: bytes) -> bytes | None:
    import modal

    settings = get_settings()
    try:
        ham = modal.Function.from_name(
            settings.modal_pdf_app_name,
            settings.modal_doc_convert_function_name,
            environment_name=settings.modal_environment,
        )
        return ham.remote(doc_bytes)
    except Exception as exc:
        logger.warning(
            "Modal '%s.%s' chuyển .doc thất bại (%s). Deploy trước bằng: "
            "modal deploy src/modal/modal_libreoffice.py",
            settings.modal_pdf_app_name,
            settings.modal_doc_convert_function_name,
            exc,
        )
        return None


def _bang_libreoffice(soffice: str, doc_bytes: bytes) -> bytes | None:
    with tempfile.TemporaryDirectory(prefix="p034_doc_") as thu_muc:
        nguon = Path(thu_muc) / "vao.doc"
        nguon.write_bytes(doc_bytes)
        try:
            subprocess.run(
                [
                    soffice,
                    "--headless",
                    "--norestore",
                    # Profile riêng mỗi lần chạy — xem `docx_to_pdf._bang_libreoffice`.
                    f"-env:UserInstallation=file:///{Path(thu_muc).as_posix()}/profile",
                    "--convert-to",
                    # `docx:MS Word 2007 XML` chỉ rõ bộ lọc đầu ra. Để trống chữ sau dấu hai
                    # chấm thì LibreOffice tự chọn, và với nguồn `.doc` nó có thể ra
                    # `.docx` kiểu cũ mà `python-docx` đọc thiếu phần.
                    "docx:MS Word 2007 XML",
                    "--outdir",
                    thu_muc,
                    str(nguon),
                ],
                check=True,
                timeout=_HAN_GIO_GIAY,
                capture_output=True,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            logger.warning("LibreOffice chuyển .doc thất bại: %s", exc)
            return None

        ra = Path(thu_muc) / "vao.docx"
        return ra.read_bytes() if ra.is_file() else None


def _bang_word(doc_bytes: bytes) -> bytes | None:
    """Nhờ chính Word chuyển. CHỈ dùng ở máy dev — xem docstring `docx_to_pdf`."""
    try:
        import pythoncom
        import win32com.client as wc
    except ImportError:
        return None

    with tempfile.TemporaryDirectory(prefix="p034_doc_") as thu_muc:
        nguon = Path(thu_muc) / "vao.doc"
        dich = Path(thu_muc) / "vao.docx"
        nguon.write_bytes(doc_bytes)

        # Endpoint FastAPI dạng `def` chạy trong threadpool chứ không phải luồng chính; COM
        # bắt buộc khởi tạo trên đúng luồng đang gọi.
        pythoncom.CoInitialize()
        word = None
        try:
            word = wc.gencache.EnsureDispatch("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            # `ConfirmConversions=False`: với `.doc` lạ Word đôi khi hỏi "mở bằng bộ chuyển
            # nào" — hộp thoại đó treo vô hạn khi không có ai bấm.
            tai_lieu = word.Documents.Open(str(nguon), ConfirmConversions=False)
            tai_lieu.SaveAs2(str(dich), FileFormat=_WD_FORMAT_DOCX)
            tai_lieu.Close()
        except Exception as exc:
            logger.warning("Word chuyển .doc thất bại: %s", exc)
            return None
        finally:
            if word is not None:
                try:
                    word.Quit()
                except Exception:
                    # Word đã chết sẵn thì `Quit()` cũng ném — nuốt, vì lúc này đang dọn dẹp.
                    pass
            pythoncom.CoUninitialize()

        return dich.read_bytes() if dich.is_file() else None
