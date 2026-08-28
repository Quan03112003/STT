"""Chạy DeepSeek với ĐÚNG prompt v6 đã tune cho Qwen 7B, trên cùng cách chunk — để kiểm
chứng xem lỗi đo được ở Qwen (viec_can_lam 6/10 file trống, quyet_dinh 4/10 file trống) là
do MODEL yếu, hay do buổi họp đó THẬT SỰ không có nội dung loại đó.

Vì sao dùng chung prompt thay vì prompt riêng cho DeepSeek (khác `FactExtractor` sản phẩm):
mục đích ở đây là cô lập đúng MỘT biến — đổi model, giữ nguyên mọi thứ khác — để so sánh có
ý nghĩa. Trộn cả đổi prompt lẫn đổi model thì không tách được nguyên nhân.

Dùng `get_structured_llm` sẵn có của dự án (`src/services/llm.py`) — đã xử lý sẵn quirk
DeepSeek không nhận `response_format: json_schema`, phải ép qua function-calling.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.chia_noi_dung_qwen import chia_chunk, _hoi_thoai, _mm_ss  # noqa: E402
from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402
from src.agents.formatting import Segment  # noqa: E402
from src.modal.modal_qwen_chia import LUAT_VIET, MUC, PROMPT  # noqa: E402
from src.services.llm import ainvoke_ket_qua, get_structured_llm  # noqa: E402

MUC_LITERAL = Literal["quyet_dinh", "viec_can_lam", "van_de_ton_dong", "noi_dung_thao_luan", "bo"]
MAX_CONCURRENCY = 4


class YItem(BaseModel):
    muc: MUC_LITERAL
    chu_de: str = Field(default="")
    noi_dung: str


class YBatch(BaseModel):
    y: list[YItem] = Field(default_factory=list)


async def _chia_mot_chunk(sem: asyncio.Semaphore, chunk: list[Segment], so: int) -> list[dict]:
    danh_sach = "\n".join(f"- {ma}: {mo_ta}" for ma, mo_ta in MUC.items())
    prompt = PROMPT.format(hoi_thoai=_hoi_thoai(chunk), danh_sach_muc=danh_sach, luat_viet=LUAT_VIET)
    async with sem:
        llm = get_structured_llm(YBatch, temperature=0.0)
        try:
            ket_qua: YBatch = await ainvoke_ket_qua(llm, prompt, ten=f"DeepSeekChia/chunk{so}")
        except Exception as loi:
            print(f"  ! chunk {so} lỗi: {loi}", flush=True)
            return []
    ra = []
    for it in ket_qua.y:
        if it.muc == "bo" or not it.noi_dung.strip():
            continue
        ra.append({
            "muc": it.muc,
            "chu_de": it.chu_de.strip(),
            "noi_dung": it.noi_dung.strip(),
            "doan_tu": chunk[0].id,
            "doan_den": chunk[-1].id,
            "thoi_diem": f"{_mm_ss(chunk[0].start_ms)}-{_mm_ss(chunk[-1].end_ms)}",
            "chunk": so,
        })
    return ra


async def chia_bang_deepseek(transcript_path: Path) -> list[dict]:
    tr = doc_transcript(transcript_path)
    chunks = chia_chunk(tr.segments)
    sem = asyncio.Semaphore(MAX_CONCURRENCY)
    ket_theo_chunk = await asyncio.gather(
        *(_chia_mot_chunk(sem, c, so) for so, c in enumerate(chunks, 1))
    )
    return [item for nhom in ket_theo_chunk for item in nhom]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--transcript", type=Path, required=True)
    p.add_argument("--ra", type=Path, required=True)
    a = p.parse_args()

    y = asyncio.run(chia_bang_deepseek(a.transcript))
    a.ra.parent.mkdir(parents=True, exist_ok=True)
    a.ra.write_text(json.dumps({"y": y}, ensure_ascii=False, indent=2), encoding="utf-8")

    import collections

    c = collections.Counter(x["muc"] for x in y)
    print(f"{len(y)} ý — {dict(c)}")
    print(f"-> {a.ra}")


if __name__ == "__main__":
    main()
