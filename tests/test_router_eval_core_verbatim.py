"""`scripts/router_eval_core.py` phải là bản trích NGUYÊN VĂN từ notebook builder.

Nếu hai bên trôi khỏi nhau thì benchmark router đang chấm bằng một thước đo khác với thước
đã chấm Government V1/V2 và LR probe — và mọi so sánh giữa các thí nghiệm thành vô nghĩa
(task spec §22: không được dựng guard/evaluator riêng cho benchmark).
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_evaluator_core_is_verbatim_extract():
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import router_eval_core as E

    src = (ROOT / E.SOURCE_NOTEBOOK_BUILDER).read_text(encoding="utf-8").splitlines()
    extracted = (ROOT / "scripts/router_eval_core.py").read_text(encoding="utf-8")
    for start, end in E.SOURCE_LINE_SPANS:
        block = "\n".join(src[start - 1 : end]).rstrip()
        assert block in extracted, f"dòng {start}-{end} của notebook builder không còn khớp"
