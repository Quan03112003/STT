"""Gọi THẬT từng app Modal của P-034 trên một workspace, in kết quả + độ trễ.

    .venv/bin/python scripts/smoke_modal_all.py --profile concainit452005

Mỗi app được gọi bằng một request thật (không chỉ `health()`), vì `deploy` thành công
KHÔNG chứng minh container nạp được model: adapter thiếu / sha256 lệch / OOM chỉ lộ ra
lúc `@modal.enter()` chạy, tức là ở request đầu tiên.

Lần gọi đầu mỗi app là COLD START (Qwen 7B mất ~60s) — số liệu in ra phải đọc theo nghĩa đó.
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "data/meeting_recordings/211b1ef4-5aae-4bde-acef-fd815fffcf5f.mp3"
DOCX = ROOT / ".venv/lib/python3.13/site-packages/docx/templates/default.docx"

ket_qua: list[tuple[str, str, float, str]] = []


def chay(ten: str, fn, chi_chay: list[str] | None = None) -> None:
    if chi_chay and not any(x in ten.lower() for x in chi_chay):
        return
    print(f"\n{'=' * 70}\n>>> {ten}\n{'=' * 70}", flush=True)
    t0 = time.perf_counter()
    try:
        tom_tat = fn()
        dt = time.perf_counter() - t0
        print(f"OK  ({dt:.1f}s)  {tom_tat}", flush=True)
        ket_qua.append((ten, "OK", dt, str(tom_tat)[:200]))
    except Exception as exc:
        dt = time.perf_counter() - t0
        print(f"THẤT BẠI ({dt:.1f}s): {type(exc).__name__}: {exc}", flush=True)
        ket_qua.append((ten, "THẤT BẠI", dt, f"{type(exc).__name__}: {exc}"[:200]))


def main() -> int:
    ap = argparse.ArgumentParser(description="Smoke toàn bộ app Modal của P-034")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--skip-stt", action="store_true", help="Bỏ STT (chậm nhất)")
    ap.add_argument(
        "--only",
        default="",
        help="Chỉ chạy các bài có tên khớp (ngăn bằng dấu phẩy), vd: --only curator,embed. "
        "Dùng khi chỉ vừa deploy lại vài app và không muốn tốn GPU cho phần còn lại.",
    )
    args = ap.parse_args()
    chi_chay = [x.strip().lower() for x in args.only.split(",") if x.strip()]

    os.environ["MODAL_PROFILE"] = args.profile
    import modal

    env = "main"

    def cls(app: str, ten_lop: str):
        return modal.Cls.from_name(app, ten_lop, environment_name=env)

    # 1. Curator Qwen — health + một lô thật
    def curator():
        lop = cls("p034-curator-qwen", "CuratorQwen")
        h = lop().health.remote()
        r = lop().curate.remote(
            [
                {"id": "S0", "start_ms": 0, "text": "hôm nay mình họp về cái phô uýt pơ"},
                {"id": "S1", "start_ms": 5200, "text": "bên mình đang phai tiu con mô đen đấy"},
            ]
        )
        assert h.get("ok"), h
        segs = r.get("segments") or []
        assert len(segs) == 2, f"cần 2 đoạn, nhận {len(segs)}: {r}"
        assert {s["id"] for s in segs} == {"S0", "S1"}, f"sai id: {segs}"
        return f"adapter={h['adapter_sha256'][:12]}… ids giữ nguyên, out={segs[0]['text'][:40]!r}"

    # 2. TemplateParser V5 — health + 1 candidate thật
    def tpv5():
        lop = cls("p034-templateparser-v5", "TemplateParserV5")
        h = lop().health.remote()
        r = lop().predict_candidates.remote(
            [
                {
                    "raw": "……",
                    "context_before": "Hôm nay, hồi ",
                    "previous_line": "BIÊN BẢN HỌP",
                    "context_after": " giờ …… ngày …… tháng …… năm ……",
                }
            ]
        )
        assert h.get("ok"), h
        assert len(r) == 1, r
        return f"adapter={h.get('adapter')} → is_placeholder={r[0]['is_placeholder']} key={r[0]['field_key']!r}"

    # 3. QueryRewriter — health + rewrite thật
    def qr():
        lop = cls("p034-query-rewriter", "QueryRewriter")
        h = lop().health.remote()
        r = lop().rewrite.remote("vậy còn cái đó thì sao?", "user: AGENT TEAM dùng model gì?")
        return f"sha={str(h.get('adapter_sha256'))[:12]}… → {str(r.get('query'))[:70]!r}"

    # 4. Risk Assessor V2.3 — health + chấm một lô thật
    def risk():
        lop = cls("p034-risk-assessor-v23", "RiskAssessorV23")
        h = lop().health.remote()
        r = lop().assess.remote(
            [
                {"id": "S0", "text_raw": "bên mình đang phai tiu con mô đen đấy",
                 "prev_raw": "", "next_raw": "", "confidence": 0.42},
                {"id": "S1", "text_raw": "cảm ơn các đồng chí đã tham dự",
                 "prev_raw": "", "next_raw": "", "confidence": 0.95},
            ]
        )
        assert h.get("ok"), h
        assert len(r) == 2 and {x["id"] for x in r} == {"S0", "S1"}, r
        # Không khẳng định đoạn nào vượt ngưỡng: 0,29 đọc từ artifact, không chốt trong smoke.
        ps = ", ".join(f"{x['id']}={x['need_curator_prob']:.3f}" for x in r)
        return f"nguon={h.get('artifact_source')} max_len={h.get('train_max_len')} P(need_curator): {ps}"

    # 5. Embedding — encode thật, kiểm số chiều
    def embed():
        lop = cls("p034-embed", "VietnameseEmbedder")
        v = lop().encode.remote(["Nhóm chốt dùng DeepSeek cho P-034"])
        assert len(v) == 1 and len(v[0]) > 0, v
        return f"{len(v)} vector × {len(v[0])} chiều"

    # 6. LibreOffice — chuyển docx thật sang PDF
    def libre():
        if not DOCX.is_file():
            raise FileNotFoundError(f"không có {DOCX}")
        fn = modal.Function.from_name("p034-libreoffice", "chuyen_docx_sang_pdf", environment_name=env)
        pdf = fn.remote(DOCX.read_bytes())
        assert pdf[:4] == b"%PDF", f"không phải PDF: {pdf[:16]!r}"
        return f"{len(pdf):,} bytes PDF hợp lệ"

    # 7. PhoWhisper — transcribe audio thật
    def stt():
        if not AUDIO.is_file():
            raise FileNotFoundError(f"không có {AUDIO}")
        lop = cls("p034-stt-gpu", "PhoWhisperGPU")
        cuoi = None
        for buoc in lop().pipeline_stream.remote_gen(AUDIO.read_bytes(), beam_size=1):
            if buoc.get("loai") != "tien_do":
                cuoi = buoc
        assert cuoi is not None, "không có kết quả cuối"
        return f"{len(cuoi.get('turns') or [])} turn, text={str(cuoi.get('text'))[:70]!r}"

    chay("p034-curator-qwen (L4) — health + curate", curator, chi_chay)
    chay("p034-templateparser-v5 (T4) — health + predict", tpv5, chi_chay)
    chay("p034-query-rewriter (T4) — health + rewrite", qr, chi_chay)
    chay("p034-risk-assessor-v23 (L4) — health + assess", risk, chi_chay)
    chay("p034-embed — encode", embed, chi_chay)
    chay("p034-libreoffice — docx→pdf", libre, chi_chay)
    if not args.skip_stt:
        chay("p034-stt-gpu — transcribe", stt, chi_chay)

    print(f"\n{'=' * 70}\nTỔNG KẾT workspace '{args.profile}'\n{'=' * 70}")
    for ten, tt, dt, ghi_chu in ket_qua:
        print(f"{tt:<10} {dt:>7.1f}s  {ten}")
        print(f"{'':>19}{ghi_chu}")
    if not ket_qua:
        print("Không bài nào khớp --only")
        return 2
    hong = [x for x in ket_qua if x[1] != "OK"]
    print(f"\n{len(ket_qua) - len(hong)}/{len(ket_qua)} app OK")
    return 1 if hong else 0


if __name__ == "__main__":
    raise SystemExit(main())
