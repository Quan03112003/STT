"""Convert `.md` sang `.docx` thật qua Word COM — Word tự parse Markdown khi mở file có
đuôi `.md` (tính năng có sẵn từ Word 2019+), nên không cần thư viện parser riêng.
"""

from __future__ import annotations

import os
import sys

import win32com.client as wc


def main() -> None:
    src = os.path.abspath(sys.argv[1])
    dst = os.path.abspath(sys.argv[2])
    print("src:", src)

    word = wc.gencache.EnsureDispatch("Word.Application")
    word.Visible = False
    # ConfirmConversions=False: Word đôi khi hỏi "bạn muốn mở dưới định dạng nào" cho .md
    word.DisplayAlerts = 0
    doc = word.Documents.Open(src, ConfirmConversions=False)
    doc.SaveAs2(dst, FileFormat=16)  # 16 = wdFormatDocumentDefault (.docx)
    doc.Close()
    word.Quit()
    print("OK ->", dst)


if __name__ == "__main__":
    main()
