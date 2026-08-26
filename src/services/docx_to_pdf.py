"""Chuyển `.docx` -> PDF để xem bản in ĐÚNG như Word dựng.

=== VÌ SAO CẦN, KHI ĐÃ CÓ `docx-preview` ===

`docx-preview` (frontend) đọc OOXML rồi vẽ lại bằng HTML/CSS. Nó bám khá sát nhưng KHÔNG phải
bộ dàn trang của Word: ngắt dòng, giãn chữ khi căn đều, khoảng cách đoạn tự động
(`beforeAutospacing`), thay thế font khi máy thiếu font — mỗi thứ lệch một chút, cộng lại thì
trang nhìn khác file thật. Với biên bản sắp trình ký, "gần giống" là chưa đủ.

PDF thì khác: nó là kết quả dàn trang THẬT, chỉ việc hiển thị lại.

=== HAI NHÁNH, ƯU TIÊN LIBREOFFICE ===

`soffice` (LibreOffice headless)
    Chạy được trên Linux nên là nhánh DUY NHẤT dùng được khi deploy (Render). Cần cài thêm vào
    image — xem ghi chú ở `_BANG_LIBREOFFICE`.

Word COM (`win32com`)
    Chính Word dàn trang, nên chuẩn tuyệt đối. CHỈ dùng cho máy dev Windows có Office:
    Microsoft không hỗ trợ tự động hoá Office phía máy chủ (đơn luồng, cần phiên desktop, rớt
    giữa chừng là để lại tiến trình treo). Không bao giờ dựa vào nhánh này ở production.

Không có nhánh nào chạy được -> trả `None`, người gọi báo lỗi rõ ràng và giao diện tự lùi về
tab `docx-preview`. KHÔNG tự dựng một bản PDF "gần đúng" nào khác: cả module này tồn tại chỉ
vì cần bản chuẩn, một bản gần đúng thứ hai là vô nghĩa.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from src.config import get_settings
from src.core.logging import get_logger

logger = get_logger(__name__)

# Đường dẫn cài mặc định trên Windows — `soffice` hiếm khi nằm trong PATH ở đó.
_DUONG_DAN_SOFFICE = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)

# Chuyển một file văn bản chỉ tốn vài giây; quá ngưỡng này nghĩa là tiến trình treo (LibreOffice
# hay kẹt ở lần chạy đầu khi chưa có profile, Word thì kẹt ở hộp thoại).
_HAN_GIO_GIAY = 90

_WD_FORMAT_PDF = 17

# Đệm PDF theo NỘI DUNG file `.docx` (không phải theo id tài liệu): đo được 3,5-7 giây mỗi lần
# chuyển, mà bản `.docx` chỉ đổi khi người dùng sửa một trường. Băm nội dung là cách chính xác
# nhất để biết "có gì đổi không" — rẻ hơn nhiều so với lần chuyển mà nó tiết kiệm được.
#
# Đệm trong TIẾN TRÌNH, cố ý: bản xem trước là thứ dùng xong bỏ, không đáng để đưa lên Redis
# hay R2. Mất đệm khi restart chỉ là một lần chuyển lại.
_SO_BAN_DEM = 8
_dem_pdf: dict[str, bytes] = {}


def bo_chuyen_kha_dung() -> str | None:
    """Tên nhánh sẽ được dùng (`"libreoffice"` | `"word"`), hoặc `None`.

    Tách riêng để tầng API trả được thông báo đúng nguyên nhân thay vì chỉ "không chuyển được".
    """
    che_do = get_settings().pdf_backend
    if che_do == "off":
        return None
    if che_do in ("auto", "modal") and _co_modal():
        return "modal"
    if che_do == "modal":
        # Người vận hành đã CHỌN modal — im lặng lùi về máy cục bộ thì bản in ở dev khác hẳn
        # production mà không ai biết. Báo None để giao diện nói rõ là chưa cấu hình được.
        return None
    if _tim_soffice() is not None:
        return "libreoffice"
    if sys.platform == "win32" and _co_word():
        return "word"
    return None


def chuyen_sang_pdf(docx_bytes: bytes) -> bytes | None:
    """`.docx` -> PDF, có đệm theo nội dung. `None` khi máy không có bộ chuyển nào."""
    khoa = hashlib.sha256(docx_bytes).hexdigest()
    da_co = _dem_pdf.get(khoa)
    if da_co is not None:
        return da_co

    ket_qua = _chuyen(docx_bytes)
    if ket_qua is not None:
        if len(_dem_pdf) >= _SO_BAN_DEM:
            # Bỏ bản CŨ NHẤT (dict giữ thứ tự chèn) — người dùng đang sửa tới đâu thì bản mới
            # nhất mới là bản họ nhìn.
            _dem_pdf.pop(next(iter(_dem_pdf)))
        _dem_pdf[khoa] = ket_qua
    return ket_qua


def _chuyen(docx_bytes: bytes) -> bytes | None:
    nhanh = bo_chuyen_kha_dung()
    if nhanh == "modal":
        ket_qua = _bang_modal(docx_bytes)
        if ket_qua is not None:
            return ket_qua
        if get_settings().pdf_backend == "modal":
            return None
        # `auto`: Modal lỗi tạm thời -> thử tiếp máy cục bộ thay vì bỏ trắng tab PDF.
        logger.warning("Modal chuyển PDF lỗi — thử bộ chuyển cục bộ")

    soffice = _tim_soffice()
    if soffice is not None:
        return _bang_libreoffice(soffice, docx_bytes)
    if sys.platform == "win32" and _co_word():
        return _bang_word(docx_bytes)
    logger.warning("Không có LibreOffice lẫn Word — bỏ qua bản xem trước PDF")
    return None


# --------------------------------------------------------------------- nhánh


def _tim_soffice() -> str | None:
    duong_dan = shutil.which("soffice") or shutil.which("libreoffice")
    if duong_dan:
        return duong_dan
    for ung_vien in _DUONG_DAN_SOFFICE:
        if os.path.isfile(ung_vien):
            return ung_vien
    return None


def _co_modal() -> bool:
    """Có đủ điều kiện gọi Modal không — chỉ kiểm cấu hình, KHÔNG gọi mạng.

    Gọi mạng ở đây thì mỗi lần mở màn duyệt lại tốn một vòng đi Modal chỉ để trả lời câu
    "tab PDF có bật được không".
    """
    if get_settings().pdf_backend == "local":
        return False
    try:
        import modal  # noqa: F401
    except ImportError:
        return False
    return True


def _bang_modal(docx_bytes: bytes) -> bytes | None:
    """Gọi app `p034-libreoffice` trên Modal. `None` khi lỗi — người gọi tự quyết định lùi."""
    import modal

    settings = get_settings()
    try:
        ham = modal.Function.from_name(
            settings.modal_pdf_app_name,
            settings.modal_pdf_function_name,
            environment_name=settings.modal_environment,
        )
        return ham.remote(docx_bytes)
    except Exception as exc:
        logger.warning(
            "Modal '%s' chuyển PDF thất bại (%s). Deploy trước bằng: "
            "modal deploy src/modal/modal_libreoffice.py",
            settings.modal_pdf_app_name,
            exc,
        )
        return None


def _bang_libreoffice(soffice: str, docx_bytes: bytes) -> bytes | None:
    with tempfile.TemporaryDirectory(prefix="p034_pdf_") as thu_muc:
        nguon = Path(thu_muc) / "ban-nhap.docx"
        nguon.write_bytes(docx_bytes)
        try:
            subprocess.run(
                [
                    soffice,
                    "--headless",
                    "--norestore",
                    # Profile RIÊNG cho mỗi lần chạy: dùng chung profile thì hai request cùng
                    # lúc sẽ tranh nhau khoá và một cái treo cho tới hết hạn giờ.
                    f"-env:UserInstallation=file:///{Path(thu_muc).as_posix()}/profile",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    thu_muc,
                    str(nguon),
                ],
                check=True,
                timeout=_HAN_GIO_GIAY,
                capture_output=True,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            logger.warning("LibreOffice chuyển PDF thất bại: %s", exc)
            return None

        ra = Path(thu_muc) / "ban-nhap.pdf"
        return ra.read_bytes() if ra.is_file() else None


def _co_word() -> bool:
    try:
        import winreg
    except ImportError:
        return False
    try:
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Word.Application").Close()
        return True
    except OSError:
        return False


def _bang_word(docx_bytes: bytes) -> bytes | None:
    """Nhờ chính Word xuất PDF. CHỈ dùng ở máy dev — xem docstring đầu file."""
    try:
        import pythoncom
        import win32com.client as wc
    except ImportError:
        return None

    with tempfile.TemporaryDirectory(prefix="p034_pdf_") as thu_muc:
        nguon = Path(thu_muc) / "ban-nhap.docx"
        dich = Path(thu_muc) / "ban-nhap.pdf"
        nguon.write_bytes(docx_bytes)

        # Endpoint FastAPI dạng `def` chạy trong threadpool, KHÔNG phải luồng chính. COM bắt
        # buộc khởi tạo trên đúng luồng đang gọi, thiếu bước này thì `Dispatch` ném
        # CoInitialize error ngay request đầu tiên.
        pythoncom.CoInitialize()
        word = None
        doc = None
        try:
            word = wc.Dispatch("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            doc = word.Documents.Open(str(nguon), ReadOnly=True, ConfirmConversions=False)
            doc.SaveAs2(str(dich), FileFormat=_WD_FORMAT_PDF)
        except Exception as exc:
            logger.warning("Word chuyển PDF thất bại: %s", exc)
            return None
        finally:
            # Đóng theo đúng thứ tự và nuốt lỗi: sót một tiến trình WINWORD.EXE ẩn là nó giữ
            # file, giữ RAM, và lần sau Word mở lên sẽ hỏi "khôi phục tài liệu?" rồi treo luôn.
            try:
                if doc is not None:
                    doc.Close(False)
            except Exception:
                logger.exception("Không đóng được document Word")
            try:
                if word is not None:
                    word.Quit()
            except Exception:
                logger.exception("Không thoát được Word")
            pythoncom.CoUninitialize()

        return dich.read_bytes() if dich.is_file() else None
