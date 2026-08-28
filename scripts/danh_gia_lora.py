"""So 3B-gốc vs 3B-đã-LoRA trên 3 file TEST bị khoá lúc train (`train_data/split.json`),
đối chiếu với nhãn DeepSeek (giáo viên).

CẢ HAI chạy trên CÙNG base model đã nạp sẵn trong container (`QwenChiaLora`), chỉ khác cờ
`dung_adapter` — loại trừ khả năng chênh lệch do khác lần nạp model/khác điều kiện chạy.
"""

from __future__ import annotations

import collections
import json
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.chia_noi_dung_qwen import chia_chunk, _hoi_thoai  # noqa: E402
from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402

_NGUONG_GHEP = 0.42


def chuan(s: str) -> str:
    return " ".join(s.lower().split())


def dem_dong_thuan(mo_hinh_y: list[dict], giao_vien_y: list[dict]) -> tuple[int, int]:
    """Trả (số đồng thuận nhãn, số cặp ghép được) — cùng thuật toán `so_sanh_deepseek_qwen.py`."""
    theo_chunk_m: dict[int, list[dict]] = {}
    theo_chunk_g: dict[int, list[dict]] = {}
    for y in mo_hinh_y:
        theo_chunk_m.setdefault(y.get("chunk", 0), []).append(y)
    for i, y in enumerate(giao_vien_y):
        theo_chunk_g.setdefault(y.get("chunk", 0), []).append(y)

    dong_thuan = tong_ghep = 0
    for cid in set(theo_chunk_m) | set(theo_chunk_g):
        gv_con_lai = list(theo_chunk_g.get(cid, []))
        for my in theo_chunk_m.get(cid, []):
            tot, vt = 0.0, -1
            for i, gy in enumerate(gv_con_lai):
                r = SequenceMatcher(None, chuan(my["noi_dung"]), chuan(gy["noi_dung"])).ratio()
                if r > tot:
                    tot, vt = r, i
            if tot >= _NGUONG_GHEP:
                gy = gv_con_lai.pop(vt)
                tong_ghep += 1
                if my["muc"] == gy["muc"]:
                    dong_thuan += 1
    return dong_thuan, tong_ghep


def main() -> None:
    import modal

    split = json.loads(Path("D:/provin/train_data/split.json").read_text(encoding="utf-8"))
    test_files = split["test_files"]
    print(f"File test (khoá lúc train): {test_files}\n")

    test_dir = Path("D:/provin/test")
    ds_dir = Path("D:/provin/ketqua-ds")
    cls = modal.Cls.from_name("p034-qwen-train", "QwenChiaLora")
    obj = cls()

    tong = {
        "baseline": {"dt": 0, "ghep": 0, "muc": collections.Counter()},
        "lora": {"dt": 0, "ghep": 0, "muc": collections.Counter()},
        "gv": {"muc": collections.Counter()},
    }

    for ten_file in test_files:
        tr_path = None
        for f in test_dir.glob("*.md"):
            b = f.stem.replace(" ", "_").replace("(", "_").replace(")", "_")
            if b == ten_file:
                tr_path = f
                break
        if tr_path is None:
            print(f"! không tìm thấy transcript {ten_file}"); continue

        tr = doc_transcript(tr_path)
        chunks = chia_chunk(tr.segments)
        hoi_thoai = [_hoi_thoai(c) for c in chunks]

        giao_vien = json.loads((ds_dir / f"{ten_file}.json").read_text(encoding="utf-8"))["y"]

        print(f"=== {ten_file} ({len(chunks)} chunk) ===")
        ket_baseline = obj.chia.remote(hoi_thoai, dung_adapter=False)
        ket_lora = obj.chia.remote(hoi_thoai, dung_adapter=True)

        for nhan, ket in (("baseline", ket_baseline), ("lora", ket_lora)):
            y_phang = [{**y, "chunk": i + 1} for i, nhom in enumerate(ket) for y in nhom]
            dt, ghep = dem_dong_thuan(y_phang, giao_vien)
            tong[nhan]["dt"] += dt; tong[nhan]["ghep"] += ghep
            tong[nhan]["muc"].update(y["muc"] for y in y_phang)
            print(f"  {nhan:<10} {len(y_phang):>3} ý · đồng thuận {dt}/{ghep} với giáo viên "
                  f"({dt / ghep * 100:.0f}%)" if ghep else f"  {nhan:<10} {len(y_phang):>3} ý")

        tong["gv"]["muc"].update(y["muc"] for y in giao_vien)
        print(f"  {'giáo viên':<10} {len(giao_vien):>3} ý")
        print()

    print("=" * 60)
    for nhan in ("baseline", "lora"):
        dt, ghep = tong[nhan]["dt"], tong[nhan]["ghep"]
        print(f"{nhan:<10} đồng thuận với giáo viên: {dt}/{ghep} = {dt / ghep * 100:.0f}%" if ghep else nhan)
    print()
    print(f"{'mục':<20}{'baseline':>10}{'lora':>8}{'giáo viên':>11}")
    for m in ("quyet_dinh", "viec_can_lam", "van_de_ton_dong", "noi_dung_thao_luan"):
        print(f"{m:<20}{tong['baseline']['muc'][m]:>10}{tong['lora']['muc'][m]:>8}{tong['gv']['muc'][m]:>11}")


if __name__ == "__main__":
    main()
