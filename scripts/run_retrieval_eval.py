"""Đo Retrieval THẬT, có và không có QueryRewriter, trên Golden Retrieval Dataset.

Câu hỏi duy nhất script này trả lời:
    QueryRewriter có thực sự giúp Retrieval tìm đúng fact hơn không?

Hai metric cũ (`entity_recall`, `standalone_query_rate`) chỉ nói câu viết lại có RÕ hơn
không. Rõ hơn KHÔNG đồng nghĩa tìm đúng hơn. Script này gọi thẳng
`src.services.retrieval.retrieve_facts` — đúng hàm production dùng, đúng ACL, đúng bộ lọc
`needs_review`, đúng hybrid RRF — nên số đo ra là số của hệ thống thật, không phải mô phỏng.

CHẠY:
    python -m scripts.run_retrieval_eval \
        --gold data/evaluation/golden_retrieval.json \
        --output eval/results/retrieval_eval

Chưa có Golden Dataset -> in `BLOCKED / NO_GOLD_DATASET` và thoát mã 2. KHÔNG sinh số giả,
KHÔNG ghi Recall=0 như thể đã chạy được.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from src.agents.nodes.query_rewriter import rewrite_query
from src.config import get_settings
from src.db.session import SessionLocal
from src.evaluation.metrics import (
    aggregate_retrieval_metrics,
    retrieval_delta,
    retrieval_metrics,
)
from src.services.retrieval import FINAL_K, retrieve_facts

K_VALUES = (1, 3, 5, 10)

# Production cắt ở FINAL_K=8. Muốn có @10 thì phải xin thêm hàng.
# `ORDER BY score DESC LIMIT n` là phép lấy TIỀN TỐ, nên Top-8 của lần gọi limit=10 trùng
# đúng Top-8 mà production trả về. Vì vậy K<=8 là số production thật; K=10 là CỬA SỔ MỞ
# RỘNG, phải đọc kèm ghi chú này chứ không được coi là hành vi production.
RETRIEVE_LIMIT = max(K_VALUES)


class NoGoldDatasetError(RuntimeError):
    """Chưa có Golden Retrieval Dataset do người chuẩn bị."""


# ============================================================
# GOLDEN DATASET
# ============================================================


def _doc_gold(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not path.exists():
        raise NoGoldDatasetError(f"Không tìm thấy Golden Dataset: {path}")

    payload = json.loads(path.read_text(encoding="utf-8"))

    tier = str(payload.get("evidence_tier", "")).strip()
    if tier != "human_gold":
        raise NoGoldDatasetError(
            f'`evidence_tier` phải là "human_gold", đang là "{tier or "(trống)"}". '
            "gold_relevant_ids bắt buộc do người gán hoặc người xác nhận — "
            "không được để LLM tự sinh."
        )

    cases = payload.get("cases", [])
    if not cases:
        raise NoGoldDatasetError(f"Golden Dataset rỗng: {path}")

    return cases, payload.get("defaults", {})


def _uuid_hoac_none(value: Any) -> uuid.UUID | None:
    text = str(value or "").strip()
    return uuid.UUID(text) if text else None


def _pham_vi(case: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """Ghép scope của case với `defaults`, rồi ép đúng ràng buộc của production.

    `chat_service._handle_rag_chat` truyền `conversation_id` CHỈ khi không có `job_id`.
    Giữ nguyên luật đó ở đây, nếu không thì runner đo một hệ thống khác hệ thống thật.
    """
    scope = {**defaults, **(case.get("scope") or {})}

    user_id = _uuid_hoac_none(scope.get("user_id"))
    if user_id is None:
        raise ValueError(f"case {case.get('case_id')}: thiếu scope.user_id (bắt buộc cho ACL)")

    job_id = _uuid_hoac_none(scope.get("job_id"))
    conversation_id = _uuid_hoac_none(scope.get("conversation_id"))

    return {
        "user_id": user_id,
        "job_id": job_id,
        "conversation_id": conversation_id if job_id is None else None,
    }


def _che_do_pham_vi(pham_vi: dict[str, Any]) -> str:
    """Nhánh nào của `retrieve_facts` sẽ chạy — quyết định số đo có ý nghĩa hay không.

    `job_id` != None -> `_facts_cua_job`: trả TOÀN BỘ fact của file, xếp theo `created_at`
    giảm dần, và chỉ cộng điểm khi NGUYÊN câu hỏi là substring của fact (câu hỏi tự nhiên
    gần như không bao giờ thoả). Nghĩa là thứ hạng KHÔNG phụ thuộc câu truy vấn — đã kiểm
    chứng: hai nhánh trả về đúng cùng một danh sách, cùng thứ tự. Trong chế độ này
    QueryRewriter về mặt cấu trúc không thể thay đổi Retrieval, nên delta luôn bằng 0 và
    KHÔNG được đọc thành "QueryRewriter vô dụng".
    """
    if pham_vi["job_id"] is not None:
        return "job_all_facts"
    return "conversation" if pham_vi["conversation_id"] is not None else "global"


def _lich_su_chuoi(history: list[dict[str, Any]] | None) -> str:
    """Dựng chuỗi lịch sử ĐÚNG định dạng `chat_service._lich_su_ngan` sinh ra.

    Production ghép `"{vai}: {content}"` với vai là `user` hoặc `ai`, nối bằng xuống dòng,
    cũ trước mới sau. Sai định dạng ở đây là đo QueryRewriter trên một prompt khác prompt
    thật, kết quả vô nghĩa.
    """
    if not history:
        return ""

    dong: list[str] = []
    for luot in history:
        vai_raw = str(luot.get("role", "")).strip().casefold()
        vai = "user" if vai_raw == "user" else "ai"
        noi_dung = str(luot.get("content", "")).strip()
        if noi_dung:
            dong.append(f"{vai}: {noi_dung}")
    return "\n".join(dong)


# ============================================================
# HAI NHÁNH
# ============================================================


def _truy_hoi(db: Any, query: str, pham_vi: dict[str, Any]) -> tuple[list[str], float]:
    """Gọi retriever production. Trả (danh sách fact id dạng chuỗi, độ trễ ms)."""
    bat_dau = time.perf_counter()
    hits = retrieve_facts(
        db,
        pham_vi["user_id"],
        query,
        conversation_id=pham_vi["conversation_id"],
        job_id=pham_vi["job_id"],
        limit=RETRIEVE_LIMIT,
    )
    do_tre = (time.perf_counter() - bat_dau) * 1000.0
    return [str(h.id) for h in hits], do_tre


async def _chay_case(db: Any, case: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    case_id = str(case.get("case_id", "")) or "(không có case_id)"
    cau_goc = str(case.get("original_query", "")).strip()
    gold = [str(x) for x in case.get("gold_relevant_ids", [])]
    pham_vi = _pham_vi(case, defaults)

    # --- Nhánh A: KHÔNG viết lại ------------------------------------------
    ids_a, tre_a = _truy_hoi(db, cau_goc, pham_vi)

    # --- Nhánh B: có QueryRewriter ----------------------------------------
    history = _lich_su_chuoi(case.get("conversation_history"))
    bat_dau = time.perf_counter()
    cau_viet_lai = await rewrite_query(cau_goc, history)
    tre_rewrite = (time.perf_counter() - bat_dau) * 1000.0
    ids_b, tre_b = _truy_hoi(db, cau_viet_lai, pham_vi)

    do_a = retrieval_metrics(gold, ids_a, k_values=K_VALUES)
    do_b = retrieval_metrics(gold, ids_b, k_values=K_VALUES)

    return {
        "case_id": case_id,
        "original_query": cau_goc,
        "rewritten_query": cau_viet_lai,
        "gold_relevant_ids": gold,
        "note": case.get("note", ""),
        "scope_mode": _che_do_pham_vi(pham_vi),
        "scope": {
            "user_id": str(pham_vi["user_id"]),
            "conversation_id": str(pham_vi["conversation_id"]) if pham_vi["conversation_id"] else None,
            "job_id": str(pham_vi["job_id"]) if pham_vi["job_id"] else None,
        },
        "no_rewrite": {
            "retrieved_ids": ids_a,
            "latency_ms": tre_a,
            **do_a,
        },
        "with_rewrite": {
            "retrieved_ids": ids_b,
            "rewrite_latency_ms": tre_rewrite,
            "retrieve_latency_ms": tre_b,
            "latency_ms": tre_rewrite + tre_b,
            **do_b,
        },
    }


# ============================================================
# TỔNG HỢP + BÁO CÁO
# ============================================================


def _tb_do_tre(cases: list[dict[str, Any]], nhanh: str) -> float | None:
    values = [
        float(c[nhanh]["latency_ms"]) for c in cases if isinstance(c[nhanh].get("latency_ms"), float)
    ]
    return sum(values) / len(values) if values else None


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    return f"{float(value):.4f}"


def _fmt_ms(value: Any) -> str:
    return "—" if value is None else f"{float(value):.0f} ms"


def _fmt_delta(value: Any) -> str:
    if value is None:
        return "—"
    return f"{float(value):+.4f}"


def _bang(tong_hop: dict[str, Any]) -> str:
    a = tong_hop["no_rewrite"]
    b = tong_hop["with_rewrite"]
    delta = tong_hop["delta"]

    dong = [
        "# Retrieval Evaluation — QueryRewriter có giúp tìm đúng hơn không?",
        "",
        f"- Dataset: `{tong_hop['gold_path']}` (evidence_tier=`human_gold`)",
        f"- Case hợp lệ: {a.get('valid_case_count', 0)}/{a.get('case_count', 0)}",
        f"- Retriever: `src.services.retrieval.retrieve_facts` (production, limit={RETRIEVE_LIMIT})",
        "- ID đối chiếu: `facts.id` (UUID)",
        f"- Embedding backend lúc chạy: `{tong_hop['embedding_backend']}`",
        "",
        f"> Production cắt ở `FINAL_K={FINAL_K}`. Cột @1/@3/@5 là hành vi production thật;",
        "> cột @10 là cửa sổ mở rộng để so sánh, không phải thứ người dùng nhận được.",
        "",
        *(
            [
                "> ⚠️ Có {} case dùng `job_id` (chat theo file). Nhánh `_facts_cua_job` xếp hạng".format(
                    tong_hop["case_count_by_scope_mode"].get("job_all_facts", 0)
                ),
                "> theo `created_at`, KHÔNG theo câu truy vấn — delta ở các case đó luôn 0 vì lý do",
                "> cấu trúc, không phải vì QueryRewriter kém. Tách riêng khi kết luận.",
                "",
            ]
            if tong_hop["case_count_by_scope_mode"].get("job_all_facts")
            else []
        ),
        "| Mode | Hit@1 | Hit@5 | Recall@5 | Recall@10 | MRR | Latency |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        "| No Rewrite | {} | {} | {} | {} | {} | {} |".format(
            _fmt(a.get("hit_at_1")),
            _fmt(a.get("hit_at_5")),
            _fmt(a.get("recall_at_5")),
            _fmt(a.get("recall_at_10")),
            _fmt(a.get("mrr")),
            _fmt_ms(tong_hop["latency"]["no_rewrite_mean_ms"]),
        ),
        "| QueryRewriter | {} | {} | {} | {} | {} | {} |".format(
            _fmt(b.get("hit_at_1")),
            _fmt(b.get("hit_at_5")),
            _fmt(b.get("recall_at_5")),
            _fmt(b.get("recall_at_10")),
            _fmt(b.get("mrr")),
            _fmt_ms(tong_hop["latency"]["with_rewrite_mean_ms"]),
        ),
        "",
        "## Chênh lệch",
        "",
        "| Chỉ số | Delta |",
        "| --- | ---: |",
        f"| `delta_recall@5` | {_fmt_delta(delta.get('delta_recall_at_5'))} |",
        f"| `delta_mrr` | {_fmt_delta(delta.get('delta_mrr'))} |",
        f"| `delta_latency` | {_fmt_ms(tong_hop['latency']['delta_mean_ms'])} |",
        "",
    ]
    return "\n".join(dong)


def _in_ket_luan(tong_hop: dict[str, Any]) -> None:
    a = tong_hop["no_rewrite"]
    b = tong_hop["with_rewrite"]
    delta = tong_hop["delta"]

    print()
    print("No Rewrite:")
    print(f"  Recall@5 = {_fmt(a.get('recall_at_5'))}")
    print(f"  MRR      = {_fmt(a.get('mrr'))}")
    print()
    print("DeepSeek QueryRewriter:")
    print(f"  Recall@5 = {_fmt(b.get('recall_at_5'))}")
    print(f"  MRR      = {_fmt(b.get('mrr'))}")
    print()
    print("Improvement:")
    print(f"  Recall@5 = {_fmt_delta(delta.get('delta_recall_at_5'))}")
    print(f"  MRR      = {_fmt_delta(delta.get('delta_mrr'))}")
    print()


async def main_async(gold_path: Path, output_dir: Path) -> int:
    try:
        cases, defaults = _doc_gold(gold_path)
    except NoGoldDatasetError as exc:
        output_dir.mkdir(parents=True, exist_ok=True)
        chan = {
            "component": "Retrieval",
            "status": "BLOCKED",
            "reason": "NO_GOLD_DATASET",
            "detail": str(exc),
            "gold_path": str(gold_path),
        }
        (output_dir / "metrics.json").write_text(
            json.dumps(chan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("BLOCKED / NO_GOLD_DATASET")
        print(f"  {exc}")
        print()
        print("  Xem schema và ví dụ: eval/datasets/golden_retrieval.example.json")
        return 2

    print(f"[Retrieval Eval] {len(cases)} case, retriever production, limit={RETRIEVE_LIMIT}")
    print()

    db = SessionLocal()
    ket_qua: list[dict[str, Any]] = []
    try:
        for index, case in enumerate(cases, start=1):
            row = await _chay_case(db, case, defaults)
            ket_qua.append(row)
            print(f"[{index}/{len(cases)}] {row['case_id']}")
            print(f"  gốc      : {row['original_query']}")
            print(f"  viết lại : {row['rewritten_query']}")
            print(
                f"  recall@5 : {row['no_rewrite'].get('recall_at_5')} "
                f"-> {row['with_rewrite'].get('recall_at_5')}"
            )
            print()
    finally:
        db.close()

    a = aggregate_retrieval_metrics([r["no_rewrite"] for r in ket_qua], k_values=K_VALUES)
    b = aggregate_retrieval_metrics([r["with_rewrite"] for r in ket_qua], k_values=K_VALUES)

    tre_a = _tb_do_tre(ket_qua, "no_rewrite")
    tre_b = _tb_do_tre(ket_qua, "with_rewrite")

    theo_che_do: dict[str, int] = {}
    for row in ket_qua:
        theo_che_do[row["scope_mode"]] = theo_che_do.get(row["scope_mode"], 0) + 1

    tong_hop = {
        "component": "Retrieval",
        "case_count_by_scope_mode": theo_che_do,
        "evidence_tier": "human_gold",
        "result_tier": "retrieval_result",
        "gold_path": str(gold_path),
        "retriever": "src.services.retrieval.retrieve_facts",
        "id_type": "facts.id (uuid)",
        "production_final_k": FINAL_K,
        "retrieve_limit": RETRIEVE_LIMIT,
        "k_values": list(K_VALUES),
        "embedding_backend": get_settings().embedding_backend,
        "no_rewrite": a,
        "with_rewrite": b,
        "delta": retrieval_delta(a, b, k_values=K_VALUES),
        "latency": {
            "no_rewrite_mean_ms": tre_a,
            "with_rewrite_mean_ms": tre_b,
            "delta_mean_ms": (tre_b - tre_a) if (tre_a is not None and tre_b is not None) else None,
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "metrics.json").write_text(
        json.dumps(tong_hop, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "cases.json").write_text(
        json.dumps(
            {"component": "Retrieval", "case_count": len(ket_qua), "cases": ket_qua},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (output_dir / "BANG_RETRIEVAL.md").write_text(_bang(tong_hop), encoding="utf-8")

    _in_ket_luan(tong_hop)
    print(f"[OK] {output_dir}")

    return 0 if a.get("status") == "OK" else 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gold",
        type=Path,
        default=Path("data/evaluation/golden_retrieval.json"),
        help="Golden Retrieval Dataset do người gán nhãn (mặc định nằm ngoài git).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("eval/results/retrieval_eval"),
    )
    args = parser.parse_args()

    if not os.getenv("DATABASE_URL"):
        print("Thiếu DATABASE_URL — retriever production cần DB thật để đo.")
        return 2

    return asyncio.run(main_async(args.gold, args.output))


if __name__ == "__main__":
    raise SystemExit(main())
