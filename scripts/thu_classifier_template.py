"""Thử 3 classifier của Tiến (`D:/provin/tien_buoc3_4/models`) trên mẫu `.docx` thật, thay
cho `TemplateFieldParser` (1 lần gọi LLM/mẫu).

Mục đích duy nhất: xem classifier có LỌC được ứng viên rác mà `PlaceholderScanner` +
slugify thuần bỏ sót hay không (`bb`, `bien_ban_duoc_lap_xong_hoi`, `ĐƠN VỊ`...), đồng thời
có giữ lại đủ các trường có nghĩa hay không. CHƯA tích hợp vào luồng — chỉ đo.

Đặc trưng phải dựng GIỐNG HỆT `buoc4_train.py`, nếu lệch thì `chuan_hoa.npy` (mu/sd tính trên
TRAIN) áp vào sẽ sai và mọi con số đo được đều vô nghĩa:
    embedding(lam_cau(d))  ++  (dac_trung_tay(d) - mu) / sd
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import joblib
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agents.nodes.placeholder_scanner import PlaceholderScanner  # noqa: E402
from src.services.minutes_field_resolver import (  # noqa: E402
    chuan_hoa_field_key,
    vai_cua_field_key,
)

_EMB_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
_CHAM_LIEN_TIEP = re.compile(r"[.…_]{2,}")


def dac_trung_tay(d: dict) -> list[float]:
    """Bản sao nguyên văn từ `buoc4_train.py` — cố ý KHÔNG refactor gọn lại: lệch một đặc
    trưng là lệch cả vector, mà lỗi đó không báo gì, chỉ làm kết quả sai âm thầm.
    """
    raw = d.get("raw") or ""
    cb = d.get("context_before") or ""
    ca = d.get("context_after") or ""
    return [
        len(raw),
        len(raw.split()),
        float(bool(_CHAM_LIEN_TIEP.search(raw))),
        float(bool(_CHAM_LIEN_TIEP.search(ca))),
        float(bool(_CHAM_LIEN_TIEP.search(cb))),
        float(raw.strip().endswith(":")),
        float(cb.strip().endswith(":")),
        float(bool(re.search(r"\{\{.*?\}\}", raw))),
        float(raw.isupper()),
        len(cb),
        len(ca),
    ]


def lam_cau(d: dict) -> str:
    return (
        f"[DÒNG TRÊN] {d.get('previous_line') or ''} "
        f"[TRƯỚC] {d.get('context_before') or ''} "
        f"[THÔ] {d.get('raw') or ''} "
        f"[SAU] {d.get('context_after') or ''}"
    ).strip()


def hit_sang_dict(hit) -> dict:
    """`PlaceholderHit` -> 4 cột input mà model được train trên. Ánh xạ 1-1, không suy diễn."""
    return {
        "previous_line": hit.context_dong_truoc,
        "context_before": hit.context_truoc,
        "raw": hit.raw,
        "context_after": hit.context_sau,
    }


def ten_bien(hit) -> str:
    """Slugify nhãn ngay trước chỗ điền — cùng cách đã thử ở `demo_bien_ban_offline.py`."""
    tho = (hit.context_truoc or "").strip() or (hit.context_dong_truoc or "").strip()
    tho = tho.rstrip(":. ").split(":")[-1].lstrip("0123456789. ")
    return chuan_hoa_field_key(tho)[:40]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--mau", type=Path, required=True)
    p.add_argument("--models", type=Path, default=Path("D:/provin/tien_buoc3_4/models"))
    a = p.parse_args()

    hits = PlaceholderScanner().quet(a.mau.read_bytes())
    ban_ghi = [hit_sang_dict(h) for h in hits]
    print(f"PlaceholderScanner: {len(hits)} ứng viên\n")

    from sentence_transformers import SentenceTransformer

    enc = SentenceTransformer(_EMB_MODEL)
    emb = enc.encode([lam_cau(d) for d in ban_ghi], normalize_embeddings=True)

    mu, sd = np.load(a.models / "chuan_hoa.npy")
    tay = np.array([dac_trung_tay(d) for d in ban_ghi], dtype=float)
    X = np.hstack([emb, (tay - mu) / sd])
    print(f"Vector đặc trưng: {X.shape[1]} chiều ({emb.shape[1]} embedding + {tay.shape[1]} tay)\n")

    clf_is = joblib.load(a.models / "clf_is_placeholder.joblib")
    clf_type = joblib.load(a.models / "clf_field_type.joblib")
    clf_role = joblib.load(a.models / "clf_role.joblib")

    la_cho_dien = clf_is.predict(X)
    tin_cay = clf_is.predict_proba(X).max(axis=1)
    kieu = clf_type.predict(X)
    vai_loai = clf_role.predict(X)

    print(f"{'field_key (slugify)':<32}{'điền?':<7}{'tin':<6}{'field_type':<11}"
          f"{'role (loại tin)':<26}vai resolver")
    print("-" * 108)
    giu, loai = [], []
    for hit, la, tc, kt, vl in zip(hits, la_cho_dien, tin_cay, kieu, vai_loai, strict=True):
        key = ten_bien(hit) or "(rỗng)"
        vai = vai_cua_field_key(key)
        danh_dau = "GIỮ" if la else "loại"
        (giu if la else loai).append(key)
        print(f"{key[:31]:<32}{danh_dau:<7}{tc:.2f}  {str(kt):<11}{str(vl):<26}"
              f"{vai.value if vai else '-'}")

    khop_vai = sum(1 for k in giu if vai_cua_field_key(k))
    print(f"\nGIỮ {len(giu)}/{len(hits)} · loại {len(loai)}")
    print(f"Trong số GIỮ, {khop_vai} trường khớp bộ vai tất định của MinutesFieldResolver")
    print(f"Bị loại: {', '.join(loai) if loai else '(không có)'}")
    print("\nSố lần gọi LLM: 0")


if __name__ == "__main__":
    main()
