"""Chia nội dung cuộc họp vào các MỤC của biên bản bằng Qwen2.5-3B tự host.

=== PHẠM VI (đã chốt) ===
Chỉ làm MỘT việc: đọc transcript, chia nội dung vào các mục của biên bản. KHÔNG trích
`owner`/`due_date`, KHÔNG chấm confidence, KHÔNG tóm tắt tổng quan — thư ký là người kiểm
cuối, nên chỗ nào cần phán đoán tinh vi thì để người làm, máy không đoán thay.

=== VÌ SAO SCHEMA CHỈ CÓ 2 TRƯỜNG ===
Đo được ở `qwen_local.py`: bắt Qwen 3B trả `FactBatch` (8 trường, `evidence` lồng, bắt buộc
trích nguyên văn) thì nó bịa mã đoạn, copy luôn ví dụ trong prompt vào kết quả, và viết sai
số tiền 10 lần. Schema càng nhỏ, model nhỏ càng ít chỗ để hỏng — ở đây chỉ còn `{muc, noi_dung}`.

=== MÃ ĐOẠN DO PYTHON GÁN, KHÔNG DO MODEL SINH ===
Mỗi ý được gắn khoảng đoạn của CHUNK sinh ra nó (`S12-S20`, `04:10-07:32`). Model không được
hỏi "ý này ở đoạn nào" nên không có cửa bịa — đây là khác biệt then chốt so với FactExtractor,
nơi model tự trích `segment_id` và bịa ra `"S11|04:10"`. Truy vết thô hơn (mức chunk thay vì
mức đoạn) nhưng ĐÚNG 100%, và đủ để thư ký tua lại băng.

=== CHUNK NHỎ HƠN BLOCK ===
Block của pipeline là ~8 phút (~22 đoạn). Ở đây dùng ~9 đoạn: model 3B mất dấu khi input dài,
và mỗi lần gọi chỉ cần thấy đủ một mạch hội thoại chứ không cần cả cuộc họp.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field as dc_field
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.demo_bien_ban_offline import doc_transcript  # noqa: E402
from src.agents.formatting import Segment  # noqa: E402

_DOAN_MOI_CHUNK = 9
_NGUONG_TRUNG = 0.72

# Tập mục ĐÓNG. `bo` là nhãn hạng nhất, không phải nhãn rác: transcript họp thật đầy
# "Alo alo, thầy nghe rõ không ạ?" — không lọc thì chúng chiếm chỗ trong biên bản.
_MUC: dict[str, str] = {
    "quyet_dinh": "điều đã được CHỐT, thống nhất, quyết nghị",
    "viec_can_lam": "việc ai đó phải làm sau cuộc họp",
    "van_de_ton_dong": "câu hỏi chưa được trả lời, việc chưa chốt, rủi ro",
    "noi_dung_thao_luan": "nội dung được bàn bạc, giải đáp, trao đổi",
    "ghi_nhan": "thông tin, quy định, số liệu được nêu ra để mọi người biết",
    "bo": "chào hỏi, kiểm tra micro, nói chuyện ngoài lề, không có nội dung",
}

_PROMPT = """Dưới đây là một đoạn hội thoại trong cuộc họp tiếng Việt (transcript tự động,
có thể sai chính tả).

{hoi_thoai}

Nhiệm vụ: chia nội dung của đoạn hội thoại trên vào các mục của biên bản cuộc họp.

Các mục:
{danh_sach_muc}

QUY TẮC:
- Mỗi ý viết thành MỘT câu tiếng Việt hoàn chỉnh, văn phong biên bản, đủ tên riêng.
- CHỈ viết những gì thực sự có trong đoạn hội thoại trên. Cấm suy diễn, cấm thêm thông tin.
- Giữ nguyên con số như trong hội thoại, không làm tròn, không đổi đơn vị.
- Đoạn chỉ có chào hỏi hoặc kiểm tra micro thì không tạo ý nào.
- Không lặp lại cùng một ý hai lần.

Trả về JSON: {{"y": [{{"muc": "<mã mục>", "noi_dung": "<một câu>"}}]}}
Chỉ trả JSON, không giải thích."""


@dataclass
class YChia:
    """Một ý đã được chia vào mục, kèm nguồn ở mức chunk (Python gán)."""

    muc: str
    noi_dung: str
    chu_de: str = ""
    doan_tu: str = ""
    doan_den: str = ""
    thoi_diem: str = ""
    chunk: int = 0


@dataclass
class KetQuaChia:
    y: list[YChia] = dc_field(default_factory=list)
    so_chunk: int = 0
    so_lan_goi: int = 0
    giay: float = 0.0
    muc_dich: str = ""
    y_kien: list = dc_field(default_factory=list)


def chia_chunk(segments: list[Segment], moi_chunk: int = _DOAN_MOI_CHUNK) -> list[list[Segment]]:
    """Cắt đều theo số đoạn, KHÔNG vắt qua ranh giới block của pipeline.

    Tôn trọng block vì block do tầng STT cắt theo mạch hội thoại; cắt xuyên qua nó là ghép
    hai mạch không liên quan vào cùng một lần hỏi.
    """
    theo_block: dict[str, list[Segment]] = {}
    for s in segments:
        theo_block.setdefault(s.block_id or "B1", []).append(s)

    chunks: list[list[Segment]] = []
    for _, ds in theo_block.items():
        for i in range(0, len(ds), moi_chunk):
            chunks.append(ds[i : i + moi_chunk])
    return chunks


def _mm_ss(ms: int) -> str:
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}"


def _hoi_thoai(chunk: list[Segment]) -> str:
    """Có nhãn người nói để model phân biệt lượt lời, KHÔNG có mã đoạn.

    Cố ý giấu mã đoạn: đã đo được Qwen copy nguyên `"S11|04:10"` vào output khi nhìn thấy nó.
    Không cho thấy thì không copy được, mà mã đoạn thì Python tự biết.
    """
    return "\n".join(f"{s.speaker_label or 'Người nói'}: {s.text}" for s in chunk)


def chia_bang_qwen(
    chunks: list[list[Segment]], max_token: int = 700, model_id: str | None = None
) -> KetQuaChia:
    from scripts.qwen_local import _nap

    model, tok = _nap(bit4=True, model_id=model_id)
    danh_sach = "\n".join(f"- {ma}: {mo_ta}" for ma, mo_ta in _MUC.items())
    kq = KetQuaChia(so_chunk=len(chunks))
    t0 = time.time()

    import torch

    for so, chunk in enumerate(chunks, 1):
        prompt = _PROMPT.format(hoi_thoai=_hoi_thoai(chunk), danh_sach_muc=danh_sach)
        vao = tok.apply_chat_template(
            [{"role": "user", "content": prompt}],
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=True,
        ).to(model.device)
        so_vao = vao["input_ids"].shape[1]
        with torch.no_grad():
            ra = model.generate(
                **vao, max_new_tokens=max_token, do_sample=False, pad_token_id=tok.eos_token_id
            )
        kq.so_lan_goi += 1
        tho = tok.decode(ra[0][so_vao:], skip_special_tokens=True)

        for muc, noi_dung in _doc_json(tho):
            if muc == "bo" or not noi_dung.strip():
                continue
            kq.y.append(
                YChia(
                    muc=muc,
                    noi_dung=noi_dung.strip(),
                    doan_tu=chunk[0].id,
                    doan_den=chunk[-1].id,
                    thoi_diem=f"{_mm_ss(chunk[0].start_ms)}-{_mm_ss(chunk[-1].end_ms)}",
                    chunk=so,
                )
            )
        print(f"  chunk {so}/{len(chunks)} ({chunk[0].id}-{chunk[-1].id}): "
              f"{len(kq.y)} ý luỹ kế", flush=True)

    kq.giay = time.time() - t0
    return kq


def chia_bang_modal(
    chunks: list[list[Segment]], max_token: int = 700, kiem: bool = False
) -> KetQuaChia:
    """Gọi app `p034-qwen-chia` trên Modal (Qwen2.5-7B FP16, GPU L4).

    Gửi CẢ LÔ chunk trong một lời gọi `.remote()`: container Modal ngủ sau 300s, mà nạp lại
    15GB weights tốn cả tiền lẫn thời gian. Một lượt thì chỉ trả một lần khởi động.
    """
    import modal

    cls = modal.Cls.from_name("p034-qwen-chia", "QwenChia")
    kq = KetQuaChia(so_chunk=len(chunks))
    t0 = time.time()
    hoi_thoai = [_hoi_thoai(c) for c in chunks]
    ham = cls().chia_va_kiem if kiem else cls().chia
    ket = ham.remote(hoi_thoai, max_token)
    kq.so_lan_goi = 1

    # Hai mục còn lại, mỗi mục một lượt gọi RIÊNG trên cùng container (không nạp lại 15GB).
    kq.y_kien = cls().y_kien.remote(hoi_thoai)
    kq.so_lan_goi += 1

    for so, (chunk, ys) in enumerate(zip(chunks, ket, strict=True), 1):
        for y in ys:
            kq.y.append(
                YChia(
                    muc=y["muc"],
                    noi_dung=y["noi_dung"].strip(),
                    chu_de=(y.get("chu_de") or "").strip(),
                    doan_tu=chunk[0].id,
                    doan_den=chunk[-1].id,
                    thoi_diem=f"{_mm_ss(chunk[0].start_ms)}-{_mm_ss(chunk[-1].end_ms)}",
                    chunk=so,
                )
            )
    # "Mục đích cuộc họp" phải chạy SAU khi có đủ ý — nó tóm tắt chính các ý đó.
    cac_y = [y.noi_dung for y in kq.y]
    if cac_y:
        kq.muc_dich = cls().muc_dich.remote(cac_y)
        kq.so_lan_goi += 1

    kq.giay = time.time() - t0
    return kq


def _doc_json(tho: str) -> list[tuple[str, str]]:
    """Đọc JSON model trả về; hỏng thì trả rỗng chứ KHÔNG đoán.

    Mất một chunk còn hơn nhét nội dung sai vào biên bản — cùng nguyên tắc `_tang_3` của
    Critic: lỗi kỹ thuật không được biến thành nội dung.
    """
    khop = re.search(r"\{.*\}", tho, re.DOTALL)
    if khop is None:
        return []
    try:
        data = json.loads(khop.group(0))
    except json.JSONDecodeError:
        return []
    ra: list[tuple[str, str]] = []
    for item in data.get("y", []) or []:
        if not isinstance(item, dict):
            continue
        muc = str(item.get("muc", "")).strip().lower()
        if muc in _MUC:  # mã ngoài tập đóng -> bỏ, không cố sửa
            ra.append((muc, str(item.get("noi_dung", ""))))
    return ra


def khu_trung(y: list[YChia]) -> tuple[list[YChia], int]:
    """Khử trùng mờ trong cùng mục — chunk liền nhau hay nói lại cùng một ý."""
    giu: list[YChia] = []
    bo = 0
    for item in y:
        chuan = " ".join(item.noi_dung.lower().split())
        trung = False
        for da in giu:
            if da.muc != item.muc:
                continue
            if SequenceMatcher(None, chuan, " ".join(da.noi_dung.lower().split())).ratio() >= _NGUONG_TRUNG:
                trung = True
                break
        if trung:
            bo += 1
        else:
            giu.append(item)
    return giu, bo


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--transcript", type=Path, required=True)
    p.add_argument("--ra", type=Path, required=True)
    p.add_argument("--moi-chunk", type=int, default=_DOAN_MOI_CHUNK)
    p.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct")
    p.add_argument("--kiem", action="store_true",
                   help="Chạy thêm lượt Critic rà lại từng ý (tốn ~40% thời gian)")
    p.add_argument("--modal", action="store_true",
                   help="Chạy trên Modal (Qwen2.5-7B FP16, GPU L4) thay vì model local")
    a = p.parse_args()

    tr = doc_transcript(a.transcript)
    chunks = chia_chunk(tr.segments, a.moi_chunk)
    print(f"{len(tr.segments)} đoạn -> {len(chunks)} chunk (~{a.moi_chunk} đoạn/chunk)\n")

    if a.modal:
        print("Model: Qwen/Qwen2.5-7B-Instruct FP16 trên Modal (GPU L4)")
        kq = chia_bang_modal(chunks, kiem=a.kiem)
    else:
        print(f"Model: {a.model}")
        kq = chia_bang_qwen(chunks, model_id=a.model)
    y, so_trung = khu_trung(kq.y)

    print(f"\n{len(kq.y)} ý thô -> {len(y)} ý sau khử trùng ({so_trung} trùng) "
          f"| {kq.so_lan_goi} lần gọi | {kq.giay:.0f}s\n")
    for ma in _MUC:
        if ma == "bo":
            continue
        cua_muc = [i for i in y if i.muc == ma]
        print(f"=== {ma} ({len(cua_muc)} ý) ===")
        for i in cua_muc[:6]:
            print(f"  [{i.thoi_diem}] {i.noi_dung[:110]}")
        print()

    a.ra.parent.mkdir(parents=True, exist_ok=True)
    a.ra.write_text(
        json.dumps(
            {
                "so_chunk": kq.so_chunk,
                "so_lan_goi": kq.so_lan_goi,
                "giay": round(kq.giay, 1),
                "muc_dich": kq.muc_dich,
                "y_kien": kq.y_kien,
                "y": [i.__dict__ for i in y],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"-> {a.ra}")


if __name__ == "__main__":
    main()
