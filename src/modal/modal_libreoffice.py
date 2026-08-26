"""Chuyển `.docx` -> PDF bằng LibreOffice headless, chạy trên Modal.

=== VÌ SAO ĐẨY LÊN MODAL THAY VÌ NHÉT VÀO IMAGE RENDER ===

Đo được 2026-08-26 trong đúng base image `python:3.11-slim` của dự án:

    image      134 MB -> 561 MB   (+427 MB)
    RAM đỉnh   225 MB mỗi lần chuyển
    thời gian  0,91 giây / file
    Java       KHÔNG cần

Render free tier chỉ có 512 MB RAM và `render.yaml` cho web + RQ worker chạy CHUNG một tiến
trình (`RUN_WORKER_IN_PROCESS=true`). Cộng thêm 225 MB vào đó là sát trần — dự án đã dính OOM
ở free tier trước đây. Modal thì chỉ tốn tiền lúc thật sự chuyển file, và Render không phải
gánh thêm gram RAM nào.

=== FONT LÀ BẮT BUỘC, KHÔNG PHẢI TUỲ CHỌN ===

Mẫu biên bản hành chính VN dùng Times New Roman — font của Microsoft, Linux không có.
`fonts-liberation` cung cấp Liberation Serif, khớp METRIC với Times New Roman (đúng bề rộng
từng ký tự) nên bố cục không xê dịch. Thiếu gói này LibreOffice thay bằng font bất kỳ và trang
bị vỡ dòng. Đã kiểm trong container: `fc-match "Times New Roman"` -> `Liberation Serif`, tiếng
Việt ra đủ dấu.

`libreoffice-writer` chứ không phải `libreoffice`: chỉ cần bộ dàn trang văn bản, gói đầy đủ kéo
theo Calc/Impress/Base vô ích ở đây.

=== DEPLOY ===

    modal deploy src/modal/modal_libreoffice.py

Rồi bật ở backend: `PDF_BACKEND=modal` trong `.env`.
"""

from __future__ import annotations

import modal

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(
        "libreoffice-writer",
        # Liberation Serif/Sans — thay thế metric-compatible cho Times New Roman/Arial.
        "fonts-liberation",
        # DejaVu phủ thêm ký tự hiếm mà Liberation thiếu (dấu gạch ngang dài, ký hiệu tiền tệ)
        # — rẻ, và tránh ô vuông giữa một văn bản sắp trình ký.
        "fonts-dejavu-core",
    )
)

app = modal.App("p034-libreoffice", image=image)


@app.function(
    cpu=1,
    # 1 GB: đo được đỉnh 225 MB, chừa khoảng gấp 4 cho file dài nhiều bảng/ảnh.
    memory=1024,
    # Giữ container ấm 5 phút: người dùng sửa một trường rồi xem lại bản in ngay, lần chuyển
    # thứ hai không phải chờ LibreOffice khởi động lại từ đầu.
    scaledown_window=300,
    # Chuyển một file mất ~1 giây; 120 giây nghĩa là tiến trình treo, cắt sớm còn hơn để job
    # nằm đó ăn tiền.
    timeout=120,
)
def chuyen_docx_sang_pdf(docx_bytes: bytes) -> bytes:
    """Trả bytes PDF. Ném lỗi nếu LibreOffice không sinh ra file — người gọi bắt và lùi về
    tab `docx-preview`, KHÔNG dựng một bản PDF "gần đúng" nào khác."""
    import subprocess
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as thu_muc:
        goc = Path(thu_muc) / "vao.docx"
        goc.write_bytes(docx_bytes)

        subprocess.run(
            [
                "soffice",
                "--headless",
                "--norestore",
                # Profile riêng mỗi lần chạy: container ấm dùng lại, mà LibreOffice để lại
                # lock file trong profile mặc định thì lần chạy sau treo im không báo gì.
                f"-env:UserInstallation=file://{thu_muc}/profile",
                "--convert-to",
                "pdf",
                "--outdir",
                thu_muc,
                str(goc),
            ],
            check=True,
            capture_output=True,
            timeout=100,
        )

        ra = Path(thu_muc) / "vao.pdf"
        if not ra.is_file():
            raise RuntimeError("LibreOffice chạy xong nhưng không sinh ra file PDF")
        return ra.read_bytes()


@app.function(
    cpu=1,
    memory=1024,
    # Ngắn hơn nhánh PDF (300s): chuyển `.doc` chỉ xảy ra ĐÚNG MỘT LẦN lúc upload một mẫu,
    # không có chuyện xem đi xem lại như bản in, nên giữ container ấm lâu là trả tiền cho một
    # lần dùng thứ hai gần như không bao giờ tới.
    scaledown_window=60,
    timeout=120,
)
def chuyen_doc_sang_docx(doc_bytes: bytes) -> bytes:
    """`.doc` (Word 97-2003, nhị phân OLE2) -> `.docx`. Ném lỗi nếu không sinh ra file.

    Ném chứ không trả `None`: người gọi coi upload là THẤT BẠI và báo lỗi cho người dùng, khác
    hẳn nhánh PDF nơi hụt chỉ làm mất một tab xem trước.
    """
    import subprocess
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as thu_muc:
        goc = Path(thu_muc) / "vao.doc"
        goc.write_bytes(doc_bytes)

        subprocess.run(
            [
                "soffice",
                "--headless",
                "--norestore",
                f"-env:UserInstallation=file://{thu_muc}/profile",
                "--convert-to",
                # Chỉ RÕ bộ lọc đầu ra. Để trống thì LibreOffice tự chọn, và với nguồn `.doc`
                # nó có thể ra biến thể mà `python-docx` đọc thiếu phần.
                "docx:MS Word 2007 XML",
                "--outdir",
                thu_muc,
                str(goc),
            ],
            check=True,
            capture_output=True,
            timeout=100,
        )

        ra = Path(thu_muc) / "vao.docx"
        if not ra.is_file():
            raise RuntimeError("LibreOffice chạy xong nhưng không sinh ra file .docx")
        return ra.read_bytes()


@app.local_entrypoint()
def thu(duong_dan: str = ""):
    """Chạy thử một file thật: `modal run src/modal/modal_libreoffice.py --duong-dan D:/...`"""
    from pathlib import Path

    if not duong_dan:
        print("Thiếu --duong-dan tới một file .docx")
        return

    goc = Path(duong_dan)
    pdf = chuyen_docx_sang_pdf.remote(goc.read_bytes())
    ra = goc.with_suffix(".modal.pdf")
    ra.write_bytes(pdf)
    print(f"{len(pdf):,} bytes -> {ra}")
