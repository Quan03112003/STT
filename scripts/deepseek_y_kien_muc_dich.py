"""Sinh nốt 2 task còn thiếu bằng DeepSeek: `y_kien` (ý kiến phát biểu) và `muc_dich`.

`chia` (quyet_dinh/viec_can_lam/...) đã có sẵn trong `D:/provin/ketqua-ds/*.json` từ bước so
sánh trước — không chạy lại để khỏi tốn thêm tiền. Script này CHỈ bổ sung 2 field còn thiếu
vào đúng file đó, giữ nguyên `y` đã có.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.chia_noi_dung_qwen import chia_chunk, _hoi_thoai  # noqa: E402
from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402
from src.modal.modal_qwen_chia import PROMPT_MUC_DICH, PROMPT_Y_KIEN  # noqa: E402
from src.services.llm import ainvoke_ket_qua, get_llm, get_structured_llm  # noqa: E402

MAX_CONCURRENCY = 4


class YKienItem(BaseModel):
    nguoi: str
    y_kien: str


class YKienBatch(BaseModel):
    y_kien: list[YKienItem] = Field(default_factory=list)


async def _y_kien_mot_chunk(sem: asyncio.Semaphore, hoi_thoai: str) -> list[dict]:
    async with sem:
        llm = get_structured_llm(YKienBatch, temperature=0.0)
        try:
            kq: YKienBatch = await ainvoke_ket_qua(
                llm, PROMPT_Y_KIEN.format(hoi_thoai=hoi_thoai), ten="DeepSeekYKien"
            )
        except Exception as loi:
            print(f"  ! y_kien lỗi: {loi}", flush=True)
            return []
    return [{"nguoi": it.nguoi.strip(), "y_kien": it.y_kien.strip()} for it in kq.y_kien if it.y_kien.strip()]


async def bo_sung_mot_file(transcript_path: Path, ds_json_path: Path) -> None:
    data = json.loads(ds_json_path.read_text(encoding="utf-8"))
    if data.get("y_kien") and data.get("muc_dich"):
        print(f"  {ds_json_path.name}: đã có sẵn, bỏ qua")
        return

    tr = doc_transcript(transcript_path)
    chunks = chia_chunk(tr.segments)
    hoi_thoai_list = [_hoi_thoai(c) for c in chunks]

    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    data["y_kien"] = await asyncio.gather(*(_y_kien_mot_chunk(sem, h) for h in hoi_thoai_list))

    cac_y = [y["noi_dung"] for y in data.get("y", [])]
    if cac_y:
        danh_sach = "\n".join(f"- {y}" for y in cac_y)
        llm = get_llm(temperature=0.0)
        raw = await ainvoke_ket_qua(
            llm, PROMPT_MUC_DICH.format(danh_sach_y=danh_sach), ten="DeepSeekMucDich"
        )
        data["muc_dich"] = (raw.content if hasattr(raw, "content") else str(raw)).strip()
    else:
        data["muc_dich"] = ""

    ds_json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    yk = sum(len(x) for x in data["y_kien"])
    print(f"  {ds_json_path.name}: +{yk} ý kiến, mục đích {len(data['muc_dich'])} ký tự")


async def main_async() -> None:
    test_dir = Path("D:/provin/test")
    ds_dir = Path("D:/provin/ketqua-ds")
    files_map = {}
    for f in test_dir.glob("*.md"):
        b = f.stem.replace(" ", "_").replace("(", "_").replace(")", "_")
        files_map[b] = f
    # file gốc "text.md" nằm ngoài D:/provin/test

    for ds_json in sorted(ds_dir.glob("*.json")):
        tr_path = files_map.get(ds_json.stem)
        if tr_path is None or not tr_path.exists():
            print(f"  ! không tìm thấy transcript cho {ds_json.stem}")
            continue
        print(f"=== {ds_json.stem} ===")
        await bo_sung_mot_file(tr_path, ds_json)


if __name__ == "__main__":
    asyncio.run(main_async())
