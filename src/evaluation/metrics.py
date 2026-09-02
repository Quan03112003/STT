"""Deterministic metrics for PhoWhisper, agents, and RAG."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher
from typing import Any

import jiwer

_NORMALIZE = jiwer.Compose(
    [jiwer.ToLowerCase(), jiwer.RemovePunctuation(), jiwer.RemoveMultipleSpaces(), jiwer.Strip()]
)
_CITATION_RE = re.compile(r"\[([FM]\d+)\]")
_AMBIGUOUS_PRONOUNS = {"nó", "họ", "đó", "này", "kia", "anh ấy", "chị ấy", "bên đó"}


def normalize_text(text: str) -> str:
    return _NORMALIZE(text or "")


def stt_curator_metrics(reference: str, text_raw: str, text_cleaned: str) -> dict[str, float]:
    ref, raw, cleaned = map(normalize_text, (reference, text_raw, text_cleaned))
    raw_wer = float(jiwer.wer(ref, raw))
    cleaned_wer = float(jiwer.wer(ref, cleaned))
    return {
        "raw_wer": raw_wer,
        "cleaned_wer": cleaned_wer,
        "wer_absolute_improvement": raw_wer - cleaned_wer,
        "wer_relative_improvement": (raw_wer - cleaned_wer) / raw_wer if raw_wer else 0.0,
    }


def curator_structure(before: list[dict], after: list[dict]) -> dict[str, float | int]:
    before_ids = [str(item["segment_id"]) for item in before]
    after_ids = [str(item["segment_id"]) for item in after]
    after_by_id = {str(item["segment_id"]): item for item in after}
    timestamp_errors = sum(
        1
        for item in before
        if str(item["segment_id"]) in after_by_id
        and (item["start_ms"], item["end_ms"])
        != (
            after_by_id[str(item["segment_id"])]["start_ms"],
            after_by_id[str(item["segment_id"])]["end_ms"],
        )
    )
    return {
        "one_to_one_mapping": float(before_ids == after_ids),
        "segment_count_match": float(len(before) == len(after)),
        "timestamp_error_count": timestamp_errors,
        "timestamp_integrity": float(timestamp_errors == 0),
    }


def _latin_tokens(text: str) -> set[str]:
    result: set[str] = set()
    for token in re.findall(r"[A-Za-zÀ-ỹ][\w.\-]*", text or ""):
        token = token.rstrip(".-").casefold()
        unmarked = "".join(
            char
            for char in unicodedata.normalize("NFD", token)
            if not unicodedata.combining(char)
        )
        if token and token == unmarked and re.fullmatch(r"[a-z][\w.\-]*", token):
            result.add(token)
    return result


def terminology_hallucination_metrics(
    segments: list[dict], allowed_terms: Iterable[str]
) -> dict[str, float | int | list[str]]:
    allowed = {token for term in allowed_terms for token in _latin_tokens(term)}
    invented: list[str] = []
    cleaned_tokens = 0
    for segment in segments:
        raw = _latin_tokens(str(segment.get("text_raw", "")))
        cleaned = _latin_tokens(str(segment.get("text_cleaned", "")))
        cleaned_tokens += len(cleaned)
        invented.extend(sorted(cleaned - raw - allowed))
    return {
        "invented_term_count": len(invented),
        "terminology_hallucination_rate": len(invented) / cleaned_tokens if cleaned_tokens else 0.0,
        "invented_terms": sorted(set(invented)),
    }


def evidence_metrics(cases: list[dict], segments: list[dict]) -> dict[str, float | int]:
    by_id = {str(item["segment_id"]): normalize_text(str(item.get("text_cleaned", ""))) for item in segments}
    ids_valid = quote_valid = 0
    for case in cases:
        segment_id = str(case.get("segment_id", ""))
        if segment_id in by_id:
            ids_valid += 1
            quote = normalize_text(str(case.get("quote", "")))
            quote_valid += bool(quote and quote in by_id[segment_id])
    count = len(cases)
    return {
        "case_count": count,
        "segment_id_accuracy": ids_valid / count if count else 0.0,
        "verbatim_quote_accuracy": quote_valid / count if count else 0.0,
    }


def classification_metrics(expected: list[str], predicted: list[str]) -> dict[str, object]:
    if len(expected) != len(predicted):
        raise ValueError("expected and predicted must have equal length")
    labels = sorted(set(expected) | set(predicted))
    matrix = {label: {other: 0 for other in labels} for label in labels}
    for gold, output in zip(expected, predicted, strict=True):
        matrix[gold][output] += 1
    per_label: dict[str, dict[str, float]] = {}
    for label in labels:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in labels if other != label)
        fn = sum(matrix[label][other] for other in labels if other != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        per_label[label] = {
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        }
    return {
        "case_count": len(expected),
        "accuracy": sum(a == b for a, b in zip(expected, predicted, strict=True)) / len(expected)
        if expected
        else 0.0,
        "macro_f1": sum(row["f1"] for row in per_label.values()) / len(labels) if labels else 0.0,
        "confusion_matrix": matrix,
        "per_label": per_label,
    }


def field_mapper_metrics(cases: list[dict], threshold: float = 0.8) -> dict[str, float | int]:
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1")
    verbatim = normalized = 0
    for case in cases:
        quote = normalize_text(str(case.get("predicted_raw_quote", "")))
        source = normalize_text(str(case.get("source_text", "")))
        matched = bool(quote and quote in source)
        if not matched and quote and source:
            size = len(quote.split())
            words = source.split()
            matched = any(
                SequenceMatcher(None, quote, " ".join(words[i : i + size]), autojunk=False).ratio()
                >= threshold
                for i in range(max(1, len(words) - size + 1))
            )
        verbatim += matched
        normalized += normalize_text(str(case.get("predicted_normalized_value", ""))) == normalize_text(
            str(case.get("expected_normalized_value", ""))
        )
    count = len(cases)
    return {
        "case_count": count,
        "verbatim_match_rate": verbatim / count if count else 0.0,
        "normalization_accuracy": normalized / count if count else 0.0,
    }


def template_parser_metrics(cases: list[dict]) -> dict[str, float | int]:
    count = len(cases)
    labels = sum(
        normalize_text(str(case.get("expected_label", "")))
        == normalize_text(str(case.get("predicted_label", "")))
        for case in cases
    )
    types = sum(
        str(case.get("expected_type", "")).casefold()
        == str(case.get("predicted_type", "")).casefold()
        for case in cases
    )
    return {
        "case_count": count,
        "labeling_accuracy": labels / count if count else 0.0,
        "type_classification_accuracy": types / count if count else 0.0,
    }


def highlighter_metrics(
    cases: list[dict],
    source_duration_ms: int,
) -> dict[str, float | int]:
    """
    Đánh giá Highlighter theo đúng budget production.

    Production highlighter (`src/agents/nodes/highlighter.py`):
        MAX_TY_LE = 0.12
        MIN_TONG_MS = 30_000
        MAX_TONG_MS = 8 * 60_000

    Vì vậy evaluator phải dùng cùng công thức.
    """

    max_ty_le = 0.12
    min_tong_ms = 30_000
    max_tong_ms = 8 * 60_000

    selected_duration_ms = sum(
        max(
            0,
            int(case["end_ms"]) - int(case["start_ms"]),
        )
        for case in cases
    )

    labeled = [
        case
        for case in cases
        if "human_semantically_complete" in case
    ]

    complete = sum(
        bool(case["human_semantically_complete"])
        for case in labeled
    )

    if source_duration_ms > 0:
        budget_ms = int(
            min(
                max(
                    source_duration_ms * max_ty_le,
                    min_tong_ms,
                ),
                max_tong_ms,
            )
        )
    else:
        budget_ms = 0

    return {
        "case_count": len(cases),

        "human_label_count": len(labeled),

        "human_label_coverage": (
            len(labeled) / len(cases)
            if cases
            else 0.0
        ),

        "semantic_independence_rate": (
            complete / len(labeled)
            if labeled
            else 0.0
        ),

        "source_duration_ms": source_duration_ms,

        "selected_duration_ms": selected_duration_ms,

        "budget_ms": budget_ms,

        "selected_duration_ratio": (
            selected_duration_ms / source_duration_ms
            if source_duration_ms
            else 0.0
        ),

        "budget_usage_ratio": (
            selected_duration_ms / budget_ms
            if budget_ms
            else 0.0
        ),

        "budget_compliance": (
            float(
                selected_duration_ms <= budget_ms
            )
            if budget_ms
            else 0.0
        ),
    }


def query_rewriter_metrics(cases: list[dict]) -> dict[str, float | int]:
    entity_total = entity_found = standalone = 0
    for case in cases:
        rewritten = normalize_text(str(case.get("rewritten_query", "")))
        entities = [normalize_text(str(value)) for value in case.get("required_entities", [])]
        entity_total += len(entities)
        entity_found += sum(entity in rewritten for entity in entities)
        ambiguous = any(re.search(rf"\b{re.escape(term)}\b", rewritten) for term in _AMBIGUOUS_PRONOUNS)
        standalone += bool(rewritten and not ambiguous and all(entity in rewritten for entity in entities))
    return {
        "case_count": len(cases),
        "entity_recall": entity_found / entity_total if entity_total else 1.0,
        "standalone_query_rate": standalone / len(cases) if cases else 0.0,
    }


# LEGACY METRIC: ``allowed_fact_ids`` here contains request-local labels such as ``F1``.
# It is retained so historical leader reports remain reproducible. New RAG benchmarks must
# use ``rag_citations.parse_stable_citations`` + ``stable_citation_metrics`` (facts.id UUIDs).
def rag_citation_metrics(cases: list[dict]) -> dict[str, float | int]:
    cited = allowed_cited = claims = cited_claims = 0
    for case in cases:
        answer = str(case.get("answer", ""))
        allowed = {str(item) for item in case.get("allowed_fact_ids", [])}
        citations = _CITATION_RE.findall(answer)
        cited += len(citations)
        allowed_cited += sum(item in allowed for item in citations)
        statements = [item.strip() for item in re.split(r"(?<=[.!?])\s+|\n+", answer) if item.strip()]
        claims += len(statements)
        cited_claims += sum(bool(_CITATION_RE.search(item)) for item in statements)
    return {
        "case_count": len(cases),
        "citation_precision": allowed_cited / cited if cited else 0.0,
        "claim_citation_coverage": cited_claims / claims if claims else 0.0,
    }


# ============================================================
# RETRIEVAL EVALUATION
# ============================================================
#
# Hai metric cũ (`query_rewriter_metrics`) chỉ đo câu viết lại có RÕ hơn không.
# Rõ hơn không đồng nghĩa TÌM ĐÚNG hơn. Phần dưới đo thẳng vào kết quả Retrieval.
#
# ID dùng ở đây là `facts.id` (UUID) — đúng thứ `retrieve_facts()` trả về.
# KHÔNG dùng nhãn [F1]/[F2]: chúng chỉ là số thứ tự hiển thị gán lại theo từng
# request ở `chat_service.py`, không ổn định giữa hai lần chạy.


def _khu_trung_lap(ids: Iterable[Any]) -> list[str]:
    """Bỏ ID trùng, giữ lần xuất hiện ĐẦU tiên.

    Phải khử TRƯỚC khi cắt Top-K. Nếu không, một ID lặp lại chiếm mất một ô trong K
    và làm Recall@K tụt xuống một cách giả tạo — lỗi đo, không phải lỗi model.
    """
    da_thay: set[str] = set()
    ket_qua: list[str] = []
    for item in ids:
        khoa = str(item)
        if khoa not in da_thay:
            da_thay.add(khoa)
            ket_qua.append(khoa)
    return ket_qua


def retrieval_metrics(
    gold_relevant_ids: Iterable[Any],
    retrieved_ids: Iterable[Any],
    *,
    k_values: Iterable[int] = (1, 3, 5, 10),
) -> dict[str, Any]:
    """Hit@K / Recall@K / MRR cho MỘT case.

    - Hit@K   = 1 nếu Top-K chứa ít nhất một gold id, ngược lại 0.
    - Recall@K = (số gold id có mặt trong Top-K) / (tổng số gold id).
    - MRR      = 1 / thứ hạng của gold id ĐẦU TIÊN trong danh sách đã khử trùng lặp;
                 không tìm thấy gold nào -> 0.0. Tính trên TOÀN danh sách trả về,
                 không cắt theo K (đúng định nghĩa MRR chuẩn).

    `gold` rỗng -> case KHÔNG hợp lệ (`status="INVALID"`), không chia cho 0 và không
    được tính vào trung bình. Recall của case rỗng KHÔNG phải 0 — nó là "chưa đo được".
    """
    ks = sorted({int(k) for k in k_values})
    if any(k <= 0 for k in ks):
        raise ValueError("k_values phải là số nguyên dương")

    gold = {str(item) for item in gold_relevant_ids if str(item).strip()}
    xep_hang = _khu_trung_lap(retrieved_ids)

    if not gold:
        return {
            "status": "INVALID",
            "reason": "empty_gold",
            "gold_count": 0,
            "retrieved_count": len(xep_hang),
        }

    thu_hang = next((i for i, item in enumerate(xep_hang, start=1) if item in gold), 0)
    ket_qua: dict[str, Any] = {
        "status": "OK",
        "gold_count": len(gold),
        "retrieved_count": len(xep_hang),
        "first_relevant_rank": thu_hang,
        "mrr": 1.0 / thu_hang if thu_hang else 0.0,
    }
    for k in ks:
        top_k = xep_hang[:k]
        so_trung = sum(1 for item in top_k if item in gold)
        ket_qua[f"hit_at_{k}"] = float(so_trung > 0)
        ket_qua[f"recall_at_{k}"] = so_trung / len(gold)
    return ket_qua


def aggregate_retrieval_metrics(
    case_metrics: list[dict[str, Any]],
    *,
    k_values: Iterable[int] = (1, 3, 5, 10),
) -> dict[str, Any]:
    """Trung bình theo case. KHÔNG có case hợp lệ nào -> `BLOCKED`, không phải 0.0.

    Đây là điểm khác biệt cố ý so với `eval/results/current/`: một lần chạy thiếu dữ
    liệu phải nói là thiếu dữ liệu, không được ghi ra 0.0 rồi trông như model trượt.
    """
    ks = sorted({int(k) for k in k_values})
    hop_le = [m for m in case_metrics if m.get("status") == "OK"]
    khong_hop_le = [m for m in case_metrics if m.get("status") != "OK"]

    if not hop_le:
        return {
            "status": "BLOCKED",
            "reason": "no_valid_case",
            "case_count": len(case_metrics),
            "valid_case_count": 0,
            "invalid_case_count": len(khong_hop_le),
        }

    def _tb(khoa: str) -> float:
        return sum(float(m[khoa]) for m in hop_le) / len(hop_le)

    ket_qua: dict[str, Any] = {
        "status": "OK",
        "case_count": len(case_metrics),
        "valid_case_count": len(hop_le),
        "invalid_case_count": len(khong_hop_le),
        "mrr": _tb("mrr"),
    }
    for k in ks:
        ket_qua[f"hit_at_{k}"] = _tb(f"hit_at_{k}")
        ket_qua[f"recall_at_{k}"] = _tb(f"recall_at_{k}")
    return ket_qua


def retrieval_delta(
    baseline: dict[str, Any],
    treatment: dict[str, Any],
    *,
    k_values: Iterable[int] = (1, 3, 5, 10),
) -> dict[str, Any]:
    """`treatment - baseline` trên từng metric. Một bên BLOCKED -> delta cũng BLOCKED."""
    if baseline.get("status") != "OK" or treatment.get("status") != "OK":
        return {"status": "BLOCKED", "reason": "missing_side"}

    ket_qua: dict[str, Any] = {"status": "OK", "delta_mrr": treatment["mrr"] - baseline["mrr"]}
    for k in sorted({int(k) for k in k_values}):
        ket_qua[f"delta_hit_at_{k}"] = treatment[f"hit_at_{k}"] - baseline[f"hit_at_{k}"]
        ket_qua[f"delta_recall_at_{k}"] = treatment[f"recall_at_{k}"] - baseline[f"recall_at_{k}"]
    return ket_qua
