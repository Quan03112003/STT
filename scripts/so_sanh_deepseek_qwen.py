"""So kết quả DeepSeek vs Qwen 7B trên cùng transcript, cùng prompt — trả lời câu hỏi: lỗi đo
được ở Qwen (`viec_can_lam` 6/10 file trống) là do MODEL yếu, hay buổi họp thật sự không có?

CÁCH GHÉP: hai model diễn đạt cùng một ý bằng câu khác nhau, nên không so chuỗi chính xác
được. Ghép theo CHUNK (cả hai cùng chia file y hệt nhau) rồi fuzzy-match từng cặp ý trong
cùng chunk (`SequenceMatcher`, ngưỡng thấp hơn `_NGUONG_TRUNG` của khử trùng nội bộ vì đây là
hai NGƯỜI VIẾT khác nhau tả cùng một câu, không phải cùng model lặp ý).

BA LOẠI KẾT QUẢ cho mỗi cặp ghép được:
  - ĐỒNG THUẬN cùng mục  -> nhãn tin cậy cao, dùng làm dữ liệu train
  - ĐỒNG THUẬN khác mục  -> một trong hai model gán sai, cần trọng tài (đọc tay)
  - CHỈ MỘT BÊN CÓ       -> bên kia bỏ sót — đây là bằng chứng thực nghiệm, không phải suy
                            diễn, cho câu hỏi "Qwen bỏ sót hay buổi họp không có".
"""

from __future__ import annotations

import argparse
import glob
import json
from difflib import SequenceMatcher
from pathlib import Path

_NGUONG_GHEP = 0.42  # thấp hơn khử trùng nội bộ (0.72) vì đây là 2 người viết khác nhau


def chuan(s: str) -> str:
    return " ".join(s.lower().split())


def ghep_trong_chunk(qwen_y: list[dict], ds_y: list[dict]) -> tuple[list[tuple], list[dict], list[dict]]:
    """Trả (cặp_đã_ghép, chỉ_qwen, chỉ_deepseek)."""
    ds_con_lai = list(ds_y)
    cap, chi_qwen = [], []
    for qy in qwen_y:
        tot, vi_tri = 0.0, -1
        for i, dy in enumerate(ds_con_lai):
            r = SequenceMatcher(None, chuan(qy["noi_dung"]), chuan(dy["noi_dung"])).ratio()
            if r > tot:
                tot, vi_tri = r, i
        if tot >= _NGUONG_GHEP:
            cap.append((qy, ds_con_lai.pop(vi_tri), tot))
        else:
            chi_qwen.append(qy)
    return cap, chi_qwen, ds_con_lai


def so_mot_file(qwen_path: Path, ds_path: Path) -> dict:
    qwen = json.loads(qwen_path.read_text(encoding="utf-8"))["y"]
    ds = json.loads(ds_path.read_text(encoding="utf-8"))["y"]

    theo_chunk_q: dict[int, list[dict]] = {}
    theo_chunk_d: dict[int, list[dict]] = {}
    for y in qwen:
        theo_chunk_q.setdefault(y["chunk"], []).append(y)
    for y in ds:
        theo_chunk_d.setdefault(y["chunk"], []).append(y)

    dong_thuan, lech, chi_qwen_tong, chi_ds_tong = [], [], [], []
    for chunk_id in sorted(set(theo_chunk_q) | set(theo_chunk_d)):
        cap, cq, cd = ghep_trong_chunk(theo_chunk_q.get(chunk_id, []), theo_chunk_d.get(chunk_id, []))
        for qy, dy, diem in cap:
            (dong_thuan if qy["muc"] == dy["muc"] else lech).append((qy, dy, diem))
        chi_qwen_tong.extend(cq)
        chi_ds_tong.extend(cd)

    return {
        "qwen_tong": len(qwen), "ds_tong": len(ds),
        "dong_thuan": dong_thuan, "lech": lech,
        "chi_qwen": chi_qwen_tong, "chi_ds": chi_ds_tong,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--qwen-dir", type=Path, default=Path("D:/provin/ketqua"))
    p.add_argument("--ds-dir", type=Path, default=Path("D:/provin/ketqua-ds"))
    p.add_argument("--chi-tiet", action="store_true", help="in từng cặp lệch nhãn")
    a = p.parse_args()

    tong_dt = tong_lech = tong_cq = tong_cd = 0
    theo_muc_lech: dict[str, int] = {}

    for qwen_path in sorted(a.qwen_dir.glob("*.json")):
        ds_path = a.ds_dir / qwen_path.name
        if not ds_path.exists():
            continue
        kq = so_mot_file(qwen_path, ds_path)
        n_dt, n_lech = len(kq["dong_thuan"]), len(kq["lech"])
        n_cq, n_cd = len(kq["chi_qwen"]), len(kq["chi_ds"])
        tong_dt += n_dt; tong_lech += n_lech; tong_cq += n_cq; tong_cd += n_cd

        print(f"{qwen_path.stem:<22} Qwen={kq['qwen_tong']:>3} DS={kq['ds_tong']:>3}  "
              f"đồng thuận={n_dt:>3}  lệch={n_lech:>2}  chỉ-Qwen={n_cq:>2}  chỉ-DS={n_cd:>2}")

        for qy, dy, _ in kq["lech"]:
            theo_muc_lech[f"{qy['muc']}->{dy['muc']}"] = theo_muc_lech.get(f"{qy['muc']}->{dy['muc']}", 0) + 1
            if a.chi_tiet:
                print(f"    LỆCH [Qwen={qy['muc']} / DS={dy['muc']}]")
                print(f"      Qwen: {qy['noi_dung'][:90]}")
                print(f"      DS  : {dy['noi_dung'][:90]}")

    tong = tong_dt + tong_lech
    print(f"\n{'='*70}")
    print(f"TỔNG: {tong_dt} đồng thuận + {tong_lech} lệch nhãn "
          f"(trong {tong} cặp ghép được, đồng thuận = {tong_dt/tong*100:.0f}%)")
    print(f"Chỉ Qwen có: {tong_cq}  ·  Chỉ DeepSeek có: {tong_cd}")
    print("\nKiểu lệch (Qwen->DeepSeek), theo tần suất:")
    for kieu, n in sorted(theo_muc_lech.items(), key=lambda x: -x[1]):
        print(f"  {kieu:<40}{n}")


if __name__ == "__main__":
    main()
