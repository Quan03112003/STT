"""Xuất `.docx` biên bản từ kết quả chia nội dung của Qwen (`chia_noi_dung_qwen.py --modal`).

Nối hai nửa đã dựng riêng trong phiên làm việc:
    transcript -> [Qwen 7B trên Modal] -> ý theo mục (JSON)
                                       -> [module này] -> điền vào mẫu -> .docx

Tất cả bước ở đây là Python thuần — không gọi LLM lần nào. Qwen đã làm xong phần cần hiểu
ngôn ngữ; việc còn lại là gom theo mục và ghi vào đúng paragraph.

=== VÌ SAO Ý KIẾN PHÁT BIỂU LẤY ĐƯỢC MÀ KHÔNG CẦN GỌI THÊM ===
Qwen viết câu dạng "SPEAKER_00 giải thích rằng…", tức chủ ngữ CHÍNH LÀ người nói. Tách tên ở
đầu câu bằng regex là có ngay mục "Ý kiến phát biểu của từng thành viên" — không phải hỏi
model lần nữa, không phải JOIN evidence.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402

from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402
from scripts.dien_bien_ban_theo_muc import (  # noqa: E402
    _VAI_GHI_NHAN,
    _VAI_Y_KIEN,
    ghi_gia_tri,
    quet_muc,
)

# Mục do Qwen gán -> vai trong mẫu biên bản. Ánh xạ 1-1, chỉ đổi tên `ghi_nhan`.
_MUC_SANG_VAI: dict[str, str] = {
    "quyet_dinh": "quyet_dinh",
    "viec_can_lam": "viec_can_lam",
    "van_de_ton_dong": "van_de_ton_dong",
    "noi_dung_thao_luan": "noi_dung_thao_luan",
    "ghi_nhan": _VAI_GHI_NHAN,
}

_NGUOI_DAU_CAU = re.compile(r"^(SPEAKER_\d+|[A-ZĐÂÊÔƯĂ][\wÀ-ỹ]*(?:\s+[A-ZĐÂÊÔƯĂ][\wÀ-ỹ]*){0,3})\s")


_CO_SO = re.compile(
    r"\d|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|trăm|nghìn|triệu", re.IGNORECASE
)
_TU_QUY_DINH = (
    "quy định", "yêu cầu", "phải ", "hạn ", "thời gian", "tuần", "tháng", "ngày",
    "không được", "bắt buộc", "tối thiểu", "tối đa",
)


def _la_ghi_nhan(dong: str) -> bool:
    """Dòng này là thông tin/quy định được công bố hay là nội dung trao đổi?

    Hai điều kiện CÙNG lúc — chỉ có số thì chưa đủ (câu trao đổi cũng đầy số), chỉ có chữ quy
    định cũng chưa đủ. Giao của hai tập cho ra đúng nhóm "quy định có con số kèm theo", tức
    thứ một thư ký sẽ ghi vào mục "các nội dung được ghi nhận".
    """
    thap = dong.lower()
    return bool(_CO_SO.search(thap)) and any(t in thap for t in _TU_QUY_DINH)


def _thoi_luong(giay: int) -> str:
    tong_phut = giay // 60
    gio, phut = divmod(tong_phut, 60)
    if gio and phut:
        return f"{gio} giờ {phut} phút"
    return f"{gio} giờ" if gio else f"{phut} phút"


def dung_gia_tri(qwen_json: Path, transcript: Path, tieu_de: str) -> dict[str, str]:
    """Dựng `vai -> giá trị` từ JSON của Qwen + metadata transcript.

    Metadata (tiêu đề/ngày/thời lượng/người tham dự) KHÔNG hỏi model: chúng nằm sẵn trong
    transcript và trong tham số dòng lệnh. Hỏi model những thứ đã biết chắc chỉ thêm chỗ sai.
    """
    data = json.loads(qwen_json.read_text(encoding="utf-8"))
    tr = doc_transcript(transcript)

    theo_vai: dict[str, list[str]] = {}

    for y in data.get("y", []):
        vai = _MUC_SANG_VAI.get(y.get("muc", ""))
        if vai is None:
            continue
        noi_dung = (y.get("noi_dung") or "").strip()
        if not noi_dung:
            continue
        moc = y.get("thoi_diem", "")
        chu_de = (y.get("chu_de") or "").strip()
        theo_vai.setdefault(vai, []).append((chu_de, noi_dung, moc))

    # Gom theo `chu_de` trong từng mục: danh sách phẳng 52 dòng thì không ai đọc nổi, gom lại
    # thì biên bản đi theo mạch chủ đề. Chủ đề chỉ có MỘT ý thì không cần tiêu đề riêng —
    # để lại sẽ thành một rừng tiêu đề lẻ, khó đọc hơn cả danh sách phẳng.
    gia_tri: dict[str, str] = {}
    for vai, items in theo_vai.items():
        theo_chu_de: dict[str, list[str]] = {}
        for chu_de, noi_dung, moc in items:
            theo_chu_de.setdefault(chu_de or "", []).append(
                f"{noi_dung} ({moc})" if moc else noi_dung
            )
        nhieu = {cd: ds for cd, ds in theo_chu_de.items() if cd and len(ds) > 1}
        le = [x for cd, ds in theo_chu_de.items() if cd not in nhieu for x in ds]

        dong: list[str] = []
        for cd, ds in nhieu.items():
            dong.append(f"{cd}:")
            dong.extend(f"   - {x}" for x in ds)
        dong.extend(f"- {x}" for x in le)
        gia_tri[vai] = "\n".join(dong)

    # --- "Các nội dung được ghi nhận": tách bằng PYTHON, không hỏi model ---
    # Đã đo 3 lần (cả 3B lẫn 7B): model không dùng nhãn `ghi_nhan` lần nào, vì với buổi hỏi -
    # đáp thì mọi câu vừa là "trao đổi" vừa là "thông tin được nêu ra". Ranh giới dùng được
    # trong thực tế: ý mang CON SỐ kèm chữ mang tính quy định -> ghi nhận; còn lại là trao
    # đổi. Luật tất định, kiểm được bằng mắt, không tốn lượt gọi nào.
    tl = gia_tri.get("noi_dung_thao_luan", "")
    if tl:
        giu_tl, ghi_nhan = [], []
        for dong_tl in tl.splitlines():
            (ghi_nhan if _la_ghi_nhan(dong_tl) else giu_tl).append(dong_tl)
        if ghi_nhan:
            gia_tri["noi_dung_thao_luan"] = "\n".join(giu_tl)
            gia_tri[_VAI_GHI_NHAN] = "\n".join(ghi_nhan)

    # --- Mục đích + Ý kiến phát biểu: Qwen sinh ở hai lượt gọi RIÊNG ---
    # Prompt chia nội dung CẤM nêu ai nói (chính thứ sửa được văn phong), nên đầu ra của nó
    # không mang thông tin người phát biểu. Tách tên từ đó là tách bừa — bản trước làm vậy và
    # ra "Chương:" (từ "Chương trình kéo dài..."), "Hồ:" (từ "Hồ sơ phải nộp...").
    if data.get("muc_dich"):
        gia_tri["muc_dich"] = data["muc_dich"].strip()

    theo_nguoi: dict[str, list[str]] = {}
    for nhom in data.get("y_kien", []) or []:
        for it in nhom:
            ten, yk = (it.get("nguoi") or "").strip(), (it.get("y_kien") or "").strip()
            if ten and yk and yk not in theo_nguoi.get(ten, []):
                theo_nguoi.setdefault(ten, []).append(yk)
    if theo_nguoi:
        dong_yk: list[str] = []
        for ten in sorted(theo_nguoi):
            dong_yk.append(f"{ten}:")
            dong_yk.extend(f"   - {x}" for x in theo_nguoi[ten])
        gia_tri[_VAI_Y_KIEN] = "\n".join(dong_yk)

    # --- metadata, tất định ---
    nguoi = list(dict.fromkeys(s.speaker_label for s in tr.segments if s.speaker_label))
    if nguoi:
        gia_tri["nguoi_tham_du"] = "\n".join(f"- {n}" for n in nguoi)
    gia_tri["tieu_de"] = tieu_de
    gia_tri["ngay_hop"] = datetime.now().strftime("%d/%m/%Y")
    gia_tri["thoi_luong"] = _thoi_luong(tr.total_duration_sec)
    return gia_tri


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--qwen-json", type=Path, required=True)
    p.add_argument("--transcript", type=Path, required=True)
    p.add_argument("--mau", type=Path, required=True)
    p.add_argument("--ra", type=Path, required=True)
    p.add_argument("--tieu-de", default="Buổi giải đáp thắc mắc chương trình đào tạo thực chiến")
    a = p.parse_args()

    gia_tri = dung_gia_tri(a.qwen_json, a.transcript, a.tieu_de)
    document = Document(str(a.mau))
    muc = quet_muc(document)

    print(f"Mẫu có {len(muc)} mục · dữ liệu Qwen có {len(gia_tri)} vai\n")
    print(f"{'mục trong mẫu':<42}{'vai':<22}kết quả")
    print("-" * 92)

    dien = trong = 0
    for m in muc:
        gt = gia_tri.get(m.vai, "")
        if gt:
            ghi_gia_tri(document, m, gt)
            dien += 1
            print(f"{m.nhan[:41]:<42}{m.vai:<22}{len(gt):,} ký tự · {gt.count(chr(10)) + 1} dòng")
        else:
            trong += 1
            print(f"{m.nhan[:41]:<42}{m.vai:<22}TRỐNG")

    thua = [v for v in gia_tri if v not in {m.vai for m in muc}]
    if thua:
        print(f"\nCó dữ liệu nhưng mẫu KHÔNG có mục tương ứng: {', '.join(thua)}")

    a.ra.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(a.ra))
    print(f"\nĐiền {dien} mục, {trong} trống.\n-> {a.ra}")


if __name__ == "__main__":
    main()
