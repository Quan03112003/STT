import os
import win32com.client as wc

src = os.path.abspath(r"D:\provin\biên ban chung.doc")
dst = os.path.abspath(r"D:\provin\bien-ban-chung.docx")
print("src:", src)

word = wc.gencache.EnsureDispatch("Word.Application")
word.Visible = False
doc = word.Documents.Open(src)
doc.SaveAs2(dst, FileFormat=16)
doc.Close()
word.Quit()
print("OK ->", dst)
