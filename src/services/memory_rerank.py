"""BGE-Ranker sau hybrid retrieve — không sửa `retrieval.py`.

Lấy top-30 (vector + full-text + RRF), chấm lại cặp (câu hỏi, fact) bằng
`BAAI/bge-reranker-v2-m3` (cùng họ BGE-M3 với Vietnamese_Embedding), giữ top-8.

Thiếu model / pytest / lỗi → điểm từ vựng (bỏ dấu). Không chặn chat.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from collections.abc import Sequence
from typing import Any

from src.services.retrieval import FINAL_K, RetrievedFact

logger = logging.getLogger(__name__)

RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
LAY_TRUOC_RERANK = 30

_TSQUERY_BAD = re.compile(r"[^\w\s]", re.UNICODE)
_THAT_BAI = object()
_model: Any = None


def _bo_dau(text: str) -> str:
    tach = unicodedata.normalize("NFD", text.lower())
    ket_qua = "".join(ky_tu for ky_tu in tach if not unicodedata.combining(ky_tu))
    return ket_qua.replace("đ", "d").replace("Đ", "d")


def _tach_tu(query: str) -> list[str]:
    return [tu for tu in _TSQUERY_BAD.sub(" ", _bo_dau(query)).split() if len(tu) > 1]


def _diem_tu_vung(query: str, content: str) -> float:
    tu_q = set(_tach_tu(query))
    if not tu_q:
        return 0.0
    tu_c = set(_tach_tu(content))
    return len(tu_q & tu_c) / len(tu_q)


def _pytest_hoac_tat() -> bool:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    if os.environ.get("MEMORY_RERANK", "1").strip() in {"0", "false", "off"}:
        return True
    return False


def _tai_ranker() -> Any:
    global _model
    if _model is _THAT_BAI:
        return None
    if _model is not None:
        return _model
    if _pytest_hoac_tat():
        _model = _THAT_BAI
        return None
    try:
        from sentence_transformers import CrossEncoder

        kwargs: dict[str, Any] = {}
        if os.environ.get("HF_HUB_OFFLINE"):
            kwargs["local_files_only"] = True
        _model = CrossEncoder(RERANK_MODEL, **kwargs)
        return _model
    except Exception as exc:
        logger.info("Chưa có BGE-Ranker local (%s) — giữ thứ tự RRF.", exc)
        _model = _THAT_BAI
        return None


def cham_diem_cap(query: str, contents: Sequence[str]) -> tuple[list[float], str]:
    """Trả (điểm từng content, nguồn: bge | lexical)."""
    if not contents:
        return [], "skip"
    model = _tai_ranker()
    if model is None:
        return [_diem_tu_vung(query, c) for c in contents], "lexical"
    try:
        pairs = [(query, c) for c in contents]
        raw = model.predict(pairs, show_progress_bar=False)
        diem = [float(x) for x in raw]
        return diem, "bge"
    except Exception as exc:
        logger.warning("BGE-Ranker lỗi, fallback từ vựng: %s", exc)
        return [_diem_tu_vung(query, c) for c in contents], "lexical"


def rerank_facts(
    query: str,
    hits: Sequence[RetrievedFact],
    *,
    top_k: int = FINAL_K,
) -> tuple[list[RetrievedFact], str]:
    """Xếp lại hits, cắt `top_k`. Một phần tử hoặc rỗng → giữ nguyên."""
    if len(hits) <= 1:
        return list(hits), "skip"
    diem, nguon = cham_diem_cap(query, [h.content for h in hits])
    indexed = list(enumerate(hits))
    indexed.sort(key=lambda it: (-diem[it[0]], it[0]))
    return [h for _, h in indexed[:top_k]], nguon
