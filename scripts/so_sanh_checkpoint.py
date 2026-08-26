"""So `chia-v1` (5x oversample, 4 epoch — đã đo rò rỉ chữ Hán) với `chia-v2` (3x, 2 epoch)
trên ĐÚNG 4 chunk đã lộ lỗi, cộng đánh giá tổng hợp trên cả 3 file test.

Cả hai adapter nạp trong CÙNG container (nhờ `_cache_adapter` theo tên đã vá) — loại trừ khác
biệt do điều kiện chạy, chỉ còn khác biệt do chính adapter.
"""

from __future__ import annotations

import collections
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.chia_noi_dung_qwen import chia_chunk, _hoi_thoai  # noqa: E402
from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402

_NGUONG_GHEP = 0.42
_CJK = re.compile(r"[\u4e00-\u9fff]")

# (tên file, chỉ số chunk 1-based) đã lộ chữ Hán ở `chia-v1`.
_CHUNK_LOI = [
    ("text_-_Copy__3_", 8),
    ("text_-_Copy__7_", 2),
    ("text_-_Copy__7_", 4),
    ("text_-_Copy__7_", 11),
]


def chuan(s: str) -> str:
    return " ".join(s.lower().split())


def dem_dong_thuan(mo_hinh_y, giao_vien_y) -> tuple[int, int]:
    theo_chunk_m, theo_chunk_g = {}, {}
    for y in mo_hinh_y:
        theo_chunk_m.setdefault(y.get("chunk", 0), []).append(y)
    for y in giao_vien_y:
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

    test_dir = Path("D:/provin/test")
    ds_dir = Path("D:/provin/ketqua-ds")
    split = json.loads(Path("D:/provin/train_data/split.json").read_text(encoding="utf-8"))
    cls = modal.Cls.from_name("p034-qwen-train", "QwenChiaLora")
    obj = cls()

    print("=" * 78)
    print("PHẦN 1 — 4 CHUNK ĐÃ LỘ CHỮ HÁN Ở chia-v1: so trực tiếp 2 checkpoint")
    print("=" * 78)
    for ten_file, so_chunk in _CHUNK_LOI:
        tr_path = next(f for f in test_dir.glob("*.md")
                        if f.stem.replace(" ", "_").replace("(", "_").replace(")", "_") == ten_file)
        tr = doc_transcript(tr_path)
        chunks = chia_chunk(tr.segments)
        hoi_thoai = _hoi_thoai(chunks[so_chunk - 1])

        print(f"\n--- {ten_file} chunk {so_chunk} ---")
        for ten_adapter in ("chia-v1", "chia-v2", "chia-v3"):
            ket = obj.chia.remote([hoi_thoai], dung_adapter=True, ten_adapter=ten_adapter)[0]
            co_han = any(_CJK.search(y["noi_dung"]) for y in ket)
            nhan = "❌ CÓ CHỮ HÁN" if co_han else "✅ sạch"
            print(f"  [{ten_adapter}] {nhan}")
            for y in ket:
                canh_bao = " <<<< CHỮ HÁN" if _CJK.search(y["noi_dung"]) else ""
                print(f"      ({y.get('chu_de','')}) {y['noi_dung']}{canh_bao}")

    print("\n" + "=" * 78)
    print("PHẦN 2 — đánh giá tổng hợp trên cả 3 file test")
    print("=" * 78)
    tong = {a: {"dt": 0, "ghep": 0, "muc": collections.Counter(), "han": 0}
            for a in ("chia-v1", "chia-v2", "chia-v3")}
    tong_gv = collections.Counter()

    for ten_file in split["test_files"]:
        tr_path = next(f for f in test_dir.glob("*.md")
                        if f.stem.replace(" ", "_").replace("(", "_").replace(")", "_") == ten_file)
        tr = doc_transcript(tr_path)
        chunks = chia_chunk(tr.segments)
        hoi_thoai = [_hoi_thoai(c) for c in chunks]
        giao_vien = json.loads((ds_dir / f"{ten_file}.json").read_text(encoding="utf-8"))["y"]
        tong_gv.update(y["muc"] for y in giao_vien)

        print(f"\n{ten_file}:")
        for ten_adapter in ("chia-v1", "chia-v2", "chia-v3"):
            ket = obj.chia.remote(hoi_thoai, dung_adapter=True, ten_adapter=ten_adapter)
            y_phang = [{**y, "chunk": i + 1} for i, nhom in enumerate(ket) for y in nhom]
            dt, ghep = dem_dong_thuan(y_phang, giao_vien)
            so_han = sum(1 for y in y_phang if _CJK.search(y["noi_dung"]))
            tong[ten_adapter]["dt"] += dt; tong[ten_adapter]["ghep"] += ghep
            tong[ten_adapter]["muc"].update(y["muc"] for y in y_phang)
            tong[ten_adapter]["han"] += so_han
            print(f"  {ten_adapter:<10} {len(y_phang):>3} ý · đồng thuận {dt}/{ghep} "
                  f"· chữ Hán: {so_han}")

    print("\n" + "=" * 78)
    for a in ("chia-v1", "chia-v2", "chia-v3"):
        dt, ghep = tong[a]["dt"], tong[a]["ghep"]
        print(f"{a:<10} đồng thuận {dt}/{ghep} = {dt/ghep*100:.0f}% · TỔNG CHỮ HÁN: {tong[a]['han']}")

    print(f"\n{'mục':<20}{'chia-v1':>10}{'chia-v2':>10}{'chia-v3':>10}{'giáo viên':>11}")
    for m in ("quyet_dinh", "viec_can_lam", "van_de_ton_dong", "noi_dung_thao_luan"):
        print(f"{m:<20}{tong['chia-v1']['muc'][m]:>10}{tong['chia-v2']['muc'][m]:>10}"
              f"{tong['chia-v3']['muc'][m]:>10}{tong_gv[m]:>11}")


if __name__ == "__main__":
    main()
