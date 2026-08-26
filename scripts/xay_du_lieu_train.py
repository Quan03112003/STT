"""Dựng train.jsonl / test.jsonl từ nhãn DeepSeek (`D:/provin/ketqua-ds/*.json`) để LoRA
fine-tune Qwen2.5-3B.

NGUYÊN TẮC QUAN TRỌNG NHẤT: mỗi mẫu train dùng ĐÚNG prompt sẽ dùng lúc suy luận
(`PROMPT`/`PROMPT_Y_KIEN`/`PROMPT_MUC_DICH` trong `modal_qwen_chia.py`). Train trên một
prompt rồi suy luận bằng prompt khác thì LoRA học sai phân bố, không cải thiện được gì.

CHIA THEO FILE, KHÔNG THEO CHUNK: các chunk trong cùng transcript chia sẻ ngữ cảnh, giọng
nói, chủ đề. Chia theo chunk sẽ rò rỉ — model "nhìn thấy" một phần của chính cuộc họp nó
sắp bị test, kết quả test cao giả tạo. Đây là lỗi kinh điển, và đã được cả `buoc3_gop_v2.py`
của Tiến lẫn evaluation strategy của dự án nhấn mạnh (`eval/datasets/README_GOLDEN_RETRIEVAL.md`).
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.chia_noi_dung_qwen import chia_chunk, _hoi_thoai  # noqa: E402
from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402
from src.modal.modal_qwen_chia import LUAT_VIET, MUC, PROMPT, PROMPT_MUC_DICH, PROMPT_Y_KIEN  # noqa: E402

_SEED = 42  # cố định để chia train/test lặp lại được giữa các lần chạy


def _tim_transcript(ten_file: str) -> Path | None:
    for thu_muc in (Path("D:/provin/test"),):
        for ung_vien in thu_muc.glob("*.md"):
            b = ung_vien.stem.replace(" ", "_").replace("(", "_").replace(")", "_")
            if b == ten_file:
                return ung_vien
    return None


def mau_chia(hoi_thoai: str, y_dung: list[dict]) -> dict:
    danh_sach = "\n".join(f"- {ma}: {mo_ta}" for ma, mo_ta in MUC.items())
    prompt = PROMPT.format(hoi_thoai=hoi_thoai, danh_sach_muc=danh_sach, luat_viet=LUAT_VIET)
    dich = json.dumps(
        {"y": [{"muc": y["muc"], "chu_de": y.get("chu_de", ""), "noi_dung": y["noi_dung"]} for y in y_dung]},
        ensure_ascii=False,
    )
    return {"task": "chia", "prompt": prompt, "completion": dich}


def mau_y_kien(hoi_thoai: str, y_kien_dung: list[dict]) -> dict:
    prompt = PROMPT_Y_KIEN.format(hoi_thoai=hoi_thoai)
    dich = json.dumps({"y_kien": y_kien_dung}, ensure_ascii=False)
    return {"task": "y_kien", "prompt": prompt, "completion": dich}


def mau_muc_dich(cac_y: list[str], muc_dich_dung: str) -> dict:
    danh_sach = "\n".join(f"- {y}" for y in cac_y)
    prompt = PROMPT_MUC_DICH.format(danh_sach_y=danh_sach)
    return {"task": "muc_dich", "prompt": prompt, "completion": muc_dich_dung}


def dung_mau_cho_file(ten_file: str, data: dict) -> list[dict]:
    tr_path = _tim_transcript(ten_file)
    if tr_path is None:
        print(f"  ! bỏ qua {ten_file}: không tìm thấy transcript")
        return []

    tr = doc_transcript(tr_path)
    chunks = chia_chunk(tr.segments)
    hoi_thoai_theo_chunk = {i + 1: _hoi_thoai(c) for i, c in enumerate(chunks)}

    y_theo_chunk: dict[int, list[dict]] = {}
    for y in data.get("y", []):
        y_theo_chunk.setdefault(y["chunk"], []).append(y)

    mau: list[dict] = []
    for so_chunk, hoi_thoai in hoi_thoai_theo_chunk.items():
        mau.append(mau_chia(hoi_thoai, y_theo_chunk.get(so_chunk, [])))

    for so_chunk, hoi_thoai in hoi_thoai_theo_chunk.items():
        idx = so_chunk - 1
        y_kien_list = data.get("y_kien", [])
        if idx < len(y_kien_list):
            mau.append(mau_y_kien(hoi_thoai, y_kien_list[idx]))

    if data.get("muc_dich"):
        cac_y = [y["noi_dung"] for y in data.get("y", [])]
        if cac_y:
            mau.append(mau_muc_dich(cac_y, data["muc_dich"]))

    for m in mau:
        m["file"] = ten_file
    return mau


_NHAN_HIEM = {"quyet_dinh", "viec_can_lam", "van_de_ton_dong"}
_HE_SO_OVERSAMPLE = 5  # trở lại 5: hạ xuống 3 (chia-v2) làm sạch chữ Hán nhưng
# viec_can_lam/van_de_ton_dong sụp về 0 — mất đúng thứ oversample sinh ra để cứu. Nghi ngờ
# mới: thủ phạm rò rỉ chữ Hán là LEARNING RATE quá cao (2e-4), không phải SỐ MẪU — thử hạ
# learning rate, giữ nguyên độ phơi nhiễm nhãn hiếm.


def can_bang_lop(train_mau: list[dict]) -> list[dict]:
    """Nhân bản các mẫu task=`chia` có nhãn hiếm — sửa lỗi đo được ở LoRA lần trước: model
    sụp về gần như CHỈ còn gán `noi_dung_thao_luan` (104/105 ý qua 3 file test), bỏ sót gần
    hết `quyet_dinh`/`viec_can_lam`/`van_de_ton_dong` dù giáo viên có chúng.

    NGUYÊN NHÂN: đo được `noi_dung_thao_luan` chiếm 92% số Ý trong tập train (286/311), còn
    `quyet_dinh` chỉ có ĐÚNG 3 mẫu. Model học chiến lược an toàn nhất để giảm loss — phân vân
    thì cứ chọn nhãn đa số. Đây là hiện tượng "mode collapse" kinh điển của tập train lệch.

    CÁCH SỬA: nhân bản (không tổng hợp dữ liệu giả) các CHUNK có ít nhất một ý nhãn hiếm —
    tăng số LẦN model nhìn thấy các mẫu đó mỗi epoch, không tạo thông tin mới. Rủi ro đã biết:
    với chỉ 3 mẫu `quyet_dinh` gốc, oversample dạy model nhớ MẶT CHỮ của đúng 3 câu đó hơn là
    học khái niệm tổng quát "thế nào là một quyết định" — chấp nhận đánh đổi này vì lỗi
    0% recall (im lặng bỏ sót MỌI quyết định) nguy hiểm hơn nhiều so với hơi overfit vài câu.
    Chỉ áp dụng cho TẬP TRAIN — test giữ nguyên để đo trung thực.
    """
    ra: list[dict] = []
    so_nhan_ban = 0
    for m in train_mau:
        ra.append(m)
        if m["task"] != "chia":
            continue
        mucs = {y["muc"] for y in json.loads(m["completion"])["y"]}
        if mucs & _NHAN_HIEM:
            ra.extend([m] * (_HE_SO_OVERSAMPLE - 1))
            so_nhan_ban += 1
    print(f"Cân bằng lớp: nhân bản {so_nhan_ban} chunk có nhãn hiếm x{_HE_SO_OVERSAMPLE} "
          f"({len(train_mau)} -> {len(ra)} mẫu)")
    return ra


def main() -> None:
    ds_dir = Path("D:/provin/ketqua-ds")
    files = sorted(ds_dir.glob("*.json"))

    ten_file_list = [f.stem for f in files]
    rnd = random.Random(_SEED)
    rnd.shuffle(ten_file_list)
    n_test = 3
    test_files = set(ten_file_list[:n_test])
    train_files = set(ten_file_list[n_test:])

    print(f"Train ({len(train_files)} file): {sorted(train_files)}")
    print(f"Test  ({len(test_files)} file): {sorted(test_files)}\n")

    train_mau: list[dict] = []
    test_mau: list[dict] = []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        mau = dung_mau_cho_file(f.stem, data)
        (train_mau if f.stem in train_files else test_mau).extend(mau)
        print(f"  {f.stem:<22} {len(mau)} mẫu")

    train_mau = can_bang_lop(train_mau)

    out_dir = Path("D:/provin/train_data")
    out_dir.mkdir(parents=True, exist_ok=True)
    for ten, mau in (("train", train_mau), ("test", test_mau)):
        p = out_dir / f"{ten}.jsonl"
        p.write_text("\n".join(json.dumps(m, ensure_ascii=False) for m in mau), encoding="utf-8")

    (out_dir / "split.json").write_text(
        json.dumps({"train_files": sorted(train_files), "test_files": sorted(test_files), "seed": _SEED},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nTrain: {len(train_mau)} mẫu · Test: {len(test_mau)} mẫu")
    print(f"-> {out_dir}")


if __name__ == "__main__":
    main()
