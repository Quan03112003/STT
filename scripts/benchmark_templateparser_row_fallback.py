#!/usr/bin/env python3
"""Đo TemplateParser V5 với đường cứu hộ DeepSeek theo từng hàng.

Câu hỏi mà script này tồn tại để trả lời KHÔNG phải "lô có chạy trọn không" — mà là
**Qwen tự nó làm được bao nhiêu**. Một lô 100% thành công nhờ DeepSeek gánh nửa số hàng là
một lô ĐANG HỎNG. Vì thế mọi chỉ số đều in hai lần: `qwen_only` và `production`.

Hai phần:

  A. GOLDEN — 34 hàng đã đóng băng ở `Finetune/TemplateParser/benchmarks/golden_v1/`.
     Gọi Modal đúng kiểu production (một RPC cả lô), rồi chấm.
  B. DOCX THẬT — chạy TRỌN pipeline (`PlaceholderScanner` -> `TemplateFieldParser`) trên
     các mẫu biên bản Word thật, vì hàng golden một dòng không bộc lộ được lỗi ở tầng quét.

    .venv/bin/python scripts/benchmark_templateparser_row_fallback.py
    .venv/bin/python scripts/benchmark_templateparser_row_fallback.py --only golden
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

GOLDEN_DIR = ROOT / "Finetune/TemplateParser/benchmarks/golden_v1"
BENCH = GOLDEN_DIR / "templateparser_benchmark_v1.jsonl"
REGISTRY = ROOT / "Finetune/TemplateParser/configs/V5_FIELD_REGISTRY.csv"
OUT_DIR = ROOT / "Finetune/TemplateParser/benchmarks/row_fallback"

# Mẫu Word thật. Không nằm trong repo (bản quyền/nguồn ngoài) — đường dẫn tới workspace
# chuẩn bị dữ liệu, khai báo ở đây để lần chạy sau tìm lại được.
DOCX_ROOTS = [
    Path("/Users/hunggoodboy/Downloads/finetune-TemplatePraser/qwen_v5_prep/extra_docx"),
    Path(
        "/Users/hunggoodboy/Downloads/finetune-TemplatePraser"
        "/qwen_v5_prep_v4_controlled_contrast/extra_docx_web"
    ),
]


def known_keys() -> set[str]:
    if not REGISTRY.is_file():
        return set()
    with REGISTRY.open(encoding="utf-8") as fh:
        return {r["field_key"] for r in csv.DictReader(fh)}


def _bo_hau_to_khu_trung(field_key: str) -> str:
    """Bỏ hậu tố `_2`, `_3`… mà `_doi_chieu_voi_hit` thêm vào khi một khoá xuất hiện nhiều lần.

    Mẫu Word thật có rất nhiều ô ngày/tháng, nên `ngay_thang` -> `ngay_thang_2`, `_3`… Đếm
    những khoá đó là "ngoài từ vựng" là đếm nhầm hoàn toàn: đo lần đầu ra 32/87 ngoài
    registry, bỏ hậu tố xong còn 0/87.
    """
    return re.sub(r"_\d+$", "", field_key)


def _ty_le(dung: int, tong: int) -> float | None:
    return round(dung / tong, 4) if tong else None


async def phan_a_golden() -> dict:
    from src.agents.nodes.placeholder_scanner import PlaceholderHit, PlaceholderPosition
    from src.agents.nodes.template_parser import TemplateFieldParser
    from src.services.modal_templateparser_v5 import TemplateCandidate, predict_candidates
    from src.services.templateparser_contract import chuan_hoa_person_role, kiem_tra_du_doan

    rows = [json.loads(line) for line in BENCH.read_text(encoding="utf-8").splitlines() if line.strip()]
    cands = [TemplateCandidate(**r["input"]) for r in rows]

    batch_ok, batch_err = True, ""
    try:
        preds = await predict_candidates(cands)
    except Exception as exc:  # noqa: BLE001 — muốn ghi lại nguyên văn lỗi để so với lần trước
        batch_ok, batch_err, preds = False, str(exc), []
    if not batch_ok:
        return {"production_batch": {"succeeded": False, "error": batch_err, "returned": 0}}

    hop_le = [bool(kiem_tra_du_doan(p)) for p in preds]
    ly_do = [kiem_tra_du_doan(p).ly_do for p in preds]
    n_invalid = hop_le.count(False)

    # Chỉ những hàng KHÔNG hợp lệ mới được hỏi DeepSeek — đúng luồng production.
    parser = TemplateFieldParser()
    hits = [
        PlaceholderHit(
            r["input"]["raw"],
            r["input"]["context_before"],
            r["input"]["context_after"],
            PlaceholderPosition(para_index=i),
            context_dong_truoc=r["input"]["previous_line"],
        )
        for i, r in enumerate(rows)
    ]
    cuu_duoc: dict[int, str] = {}
    for i, ok in enumerate(hop_le):
        if ok:
            continue
        thay = await parser._cuu_mot_hang_bang_deepseek(hits, i)
        if thay is not None:
            cuu_duoc[i] = thay.field_key

    kk = known_keys()
    d = Counter()
    chi_tiet = []
    for r, p, ok, reason in zip(rows, preds, hop_le, ly_do, strict=True):
        gold = r["gold_canonical"]
        app = r["applicability"]
        d["rows"] += 1
        d["schema_valid"] += int(ok or not p.error)
        if gold["is_placeholder"] and p.is_placeholder:
            d["tp"] += 1
        elif not gold["is_placeholder"] and p.is_placeholder:
            d["fp"] += 1
        elif gold["is_placeholder"] and not p.is_placeholder:
            d["fn"] += 1
        else:
            d["tn"] += 1
        if app.get("field_key_scored") and p.is_placeholder:
            d["fk_scored"] += 1
            d["fk_exact"] += int((p.field_key or "") == gold["field_key"])
            d["fk_in_vocab"] += int((p.field_key or "") in kk)
        if app.get("field_type_scored") and p.is_placeholder:
            d["ft_scored"] += 1
            d["ft_exact"] += int((p.field_type or "") == gold["field_type"])
        if app.get("person_role_scored"):
            d["pr_scored"] += 1
            d["pr_exact"] += int(
                chuan_hoa_person_role(p.person_role) == gold["person_role"]
            )
        chi_tiet.append(
            {
                "sample_id": r["sample_id"],
                "gold_field_key": gold["field_key"],
                "qwen_field_key": p.field_key,
                "qwen_field_type": p.field_type,
                "qwen_person_role": p.person_role,
                "qwen_valid": ok,
                "invalid_reason": reason,
                "deepseek_attempted": (not ok),
                "deepseek_field_key": cuu_duoc.get(chi_tiet_index := len(chi_tiet)),
                "recovered": chi_tiet_index in cuu_duoc,
            }
        )

    tp_, fp_, fn_ = d["tp"], d["fp"], d["fn"]
    prec = _ty_le(tp_, tp_ + fp_) or 0.0
    rec = _ty_le(tp_, tp_ + fn_) or 0.0
    return {
        "total_rows": d["rows"],
        "qwen_only": {
            "valid_rows": d["rows"] - n_invalid,
            "invalid_rows": n_invalid,
            "schema_valid_rate": _ty_le(d["schema_valid"], d["rows"]),
            "placeholder_precision": prec,
            "placeholder_recall": rec,
            "placeholder_f1": round(2 * prec * rec / (prec + rec), 4) if prec + rec else 0.0,
            "field_key_exact": _ty_le(d["fk_exact"], d["fk_scored"]),
            "field_key_in_canonical_vocabulary": _ty_le(d["fk_in_vocab"], d["fk_scored"]),
            "field_type_accuracy": _ty_le(d["ft_exact"], d["ft_scored"]),
            "person_role_accuracy": _ty_le(d["pr_exact"], d["pr_scored"]),
            "person_role_scored_rows": d["pr_scored"],
        },
        "production_with_targeted_fallback": {
            "rows_kept_from_qwen": d["rows"] - n_invalid,
            "deepseek_attempted": n_invalid,
            "deepseek_recovered": len(cuu_duoc),
            "unrecovered": n_invalid - len(cuu_duoc),
            "final_usable_rows": d["rows"] - n_invalid + len(cuu_duoc),
            "fallback_rate": round(n_invalid / d["rows"], 4) if d["rows"] else 0.0,
        },
        "production_batch": {"succeeded": True, "returned": len(preds), "rows_lost": 0},
        "rows": chi_tiet,
    }


async def phan_b_docx(gioi_han: int) -> dict:
    """Chạy TemplateParser V5 trên mẫu Word thật.

    LƯU Ý VỀ LUỒNG — đo sai chỗ này rất dễ: `TemplateFieldParser.phan_tich` thử ba nhánh
    theo thứ tự (biến Jinja -> `MinutesSectionScanner` -> heuristic + Qwen). Với biên bản
    đời thật, nhánh QUÉT MỤC tất định thường bắt được trước, và Qwen KHÔNG hề chạy. Khoá
    nhánh đó sinh ra (`gio`, `ngay`, `ds_nguoi_tham_du`) thuộc từ vựng KHÁC
    (`KHOA_CHINH_TAC_THEO_VAI`), nên đem so với `V5_FIELD_REGISTRY` là so nhầm bảng.

    Vì thế ở đây đo HAI thứ tách bạch:
      * `duong_di_that`  — production thực sự dùng nhánh nào cho file này;
      * `qwen_path`      — ép chạy `PlaceholderScanner` + `_classify_hits` để biết chính
                           Qwen làm được gì trên cùng tài liệu đó.
    """
    from src.agents.nodes.placeholder_scanner import PlaceholderScanner
    from src.agents.nodes.template_parser import TemplateFieldParser
    from src.services.minutes_section_scanner import MinutesSectionScanner

    files: list[Path] = []
    for root in DOCX_ROOTS:
        if root.is_dir():
            files.extend(sorted(root.glob("*.docx")))
    files = files[:gioi_han]
    if not files:
        return {"error": "khong tim thay .docx that", "roots": [str(p) for p in DOCX_ROOTS]}

    kk = known_keys()
    ket_qua = []
    tong = Counter()
    for f in files:
        data = f.read_bytes()
        parser = TemplateFieldParser()
        duong_di = "heuristic_qwen"
        try:
            if parser._lay_bien_jinja(data):
                duong_di = "jinja"
            elif MinutesSectionScanner().quet(data):
                duong_di = "minutes_section_scanner"
        except Exception:  # noqa: BLE001
            duong_di = "?"

        hits = PlaceholderScanner().quet(data)
        loi = ""
        fields = []
        qwen_valid = qwen_invalid = 0
        if hits:
            try:
                preds = await parser._qwen_predictions(hits)
                qwen_invalid = sum(1 for x in preds if x.ly_do_hong)
                qwen_valid = len(preds) - qwen_invalid
                fields = await parser._classify_hits(hits)
            except Exception as exc:  # noqa: BLE001
                loi = str(exc)

        ngoai = [x.field_key for x in fields if _bo_hau_to_khu_trung(x.field_key) not in kk]
        # `list` là kiểu của TẦNG ỨNG DỤNG (`la_truong_danh_sach`), không phải kiểu model
        # sinh ra — không tính là "kiểu không hỗ trợ".
        kieu_la = sorted(
            {x.field_type for x in fields} - {"text", "date", "currency", "number", "list"}
        )
        tong["files"] += 1
        tong["files_ok"] += int(not loi)
        tong["candidates"] += len(hits)
        tong["qwen_valid"] += qwen_valid
        tong["qwen_invalid"] += qwen_invalid
        tong["fields"] += len(fields)
        tong["oov"] += len(ngoai)
        tong[f"path_{duong_di}"] += 1
        ket_qua.append(
            {
                "file": f.name,
                "duong_di_that": duong_di,
                "scanner_candidates": len(hits),
                "qwen_valid": qwen_valid,
                "qwen_invalid": qwen_invalid,
                "batch_error": loi,
                "fields_after_fallback": len(fields),
                "field_keys": [x.field_key for x in fields],
                "out_of_v5_registry": ngoai,
                "unsupported_field_types": kieu_la,
                "vai_goi_y_da_gan": sorted({x.vai_goi_y for x in fields if x.vai_goi_y}),
            }
        )
    tot = tong["candidates"]
    return {
        "files_total": tong["files"],
        "files_completed_without_batch_error": tong["files_ok"],
        "routing": {k[5:]: v for k, v in tong.items() if k.startswith("path_")},
        "qwen_path": {
            "scanner_candidates": tot,
            "qwen_valid": tong["qwen_valid"],
            "qwen_invalid": tong["qwen_invalid"],
            "fallback_rate": round(tong["qwen_invalid"] / tot, 4) if tot else 0.0,
            "fields_after_fallback": tong["fields"],
            "out_of_v5_registry_labels": tong["oov"],
        },
        "note": (
            "So lan goi DeepSeek tung hang xem log `[TP] batch ...`. `out_of_v5_registry` "
            "chi dem tren nhanh Qwen; nhanh quet-muc dung tu vung khac nen khong so o day."
        ),
        "files": ket_qua,
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["golden", "docx"], default=None)
    ap.add_argument("--max-docx", type=int, default=6)
    a = ap.parse_args()

    import logging

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    out: dict = {"created_at": datetime.now(UTC).isoformat(), "contract": "row_fallback_v1"}
    if a.only != "docx":
        out["golden"] = await phan_a_golden()
    if a.only != "golden":
        out["real_docx"] = await phan_b_docx(a.max_docx)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "row_fallback_result.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for k in ("golden", "real_docx"):
        if k in out:
            print(f"\n===== {k} =====")
            print(json.dumps({x: y for x, y in out[k].items() if x not in ("rows", "files")},
                             ensure_ascii=False, indent=2))
    print(f"\nghi: {OUT_DIR / 'row_fallback_result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
