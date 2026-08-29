"""Embed `facts.content` — model tiếng Việt 1024 chiều.

DeepSeek không có API embedding nên self-host. `EMBEDDING_BACKEND=modal` gọi app
`p034-embed` trên workspace concainit452005 (environment main). Thiếu model / Modal lỗi
→ RAG chạy full-text (`embedding` NULL). Không được làm hỏng pipeline tóm tắt.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy.orm import Session

from src.config import get_settings
from src.db.models.ai_memory import EMBEDDING_DIM, Fact

logger = logging.getLogger(__name__)

MODEL_NAME = "AITeamVN/Vietnamese_Embedding"

_THAT_BAI = object()
_model: Any = None


class ModalEmbedError(RuntimeError):
    """Không gọi được embedding trên Modal."""


def embed_texts(texts: list[str]) -> list[list[float]] | None:
    """Trả None khi chưa có model — caller chạy tiếp bằng full-text."""
    if not texts:
        return []
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return _embed_local(texts)
    settings = get_settings()
    if settings.embedding_backend == "modal":
        try:
            return _embed_modal(texts)
        except Exception as exc:
            # KHONG fallback sang _embed_local() o day: _tai_model() tu tai
            # SentenceTransformer (model tieng Viet ~vai tram MB - 1GB+), da gay
            # OOM that tren Render free tier (512MB) dung luc job dang chay -
            # dung sap "graceful fallback" lai nang hon ca cai dang tranh. Nguoi
            # chon embedding_backend=modal la co chu dich (may khong kham noi
            # local) - Modal loi thi bo qua embedding luon (RAG chay full-text).
            logger.warning("Modal embedding lỗi, bỏ qua (RAG chạy full-text): %s", exc)
            return None
    return _embed_local(texts)


def embed_query(text: str) -> list[float] | None:
    """Vector cho CÂU TRUY VẤN, hoặc None nếu chưa sẵn sàng.

    Khác `embed_texts` ở đúng một điểm, và điểm đó là lý do hàm này tồn tại: nó KHÔNG BAO
    GIỜ nạp model local lần đầu. Model đã nằm sẵn trong RAM thì dùng, chưa có thì trả None.

    VÌ SAO: hàm này chạy trong TIẾN TRÌNH WEB, trên đường `POST /api/v1/chat`. Nạp
    `SentenceTransformer` ở đó nghĩa là tải ~1GB rồi giữ trong RAM của dyno — Render free
    có 512MB, nên kernel giết tiến trình. Và OOM kill KHÔNG phải exception Python: `try/except`
    trong `_tai_model()` không bắt được, không log được gì, web chết câm và Render trả 502 cho
    MỌI request đang bay (đúng triệu chứng "CORS" giả — trang lỗi 502 không có header CORS).

    Bỏ embedding chỉ làm truy hồi kém đi: `_hybrid_postgres` tự chạy nhánh full-text. Đánh
    đổi giữa "truy hồi kém hơn" và "sập cả service" thì không có gì để cân nhắc.

    Đường INDEX (`gan_embedding_facts`) vẫn dùng `embed_texts` như cũ — nó chạy ở RQ worker,
    nơi nạp model là hợp lệ.
    """
    if not text.strip():
        return None
    settings = get_settings()
    if settings.embedding_backend == "modal":
        try:
            vecs = _embed_modal([text])
        except Exception as exc:
            logger.warning("Modal embedding lỗi, truy hồi chạy full-text: %s", exc)
            return None
        return vecs[0] if vecs else None

    if _model is None or _model is _THAT_BAI:
        logger.info(
            "Chưa có model embedding trong RAM — truy hồi chạy full-text. "
            "Muốn có vector search trên web thì đặt EMBEDDING_BACKEND=modal."
        )
        return None
    vecs = _embed_local([text])
    return vecs[0] if vecs else None


def gan_embedding_facts(db: Session, facts: list[Fact]) -> None:
    """Gán vector vào các dòng Fact đã flush (có id). Lỗi → log, không raise."""
    hop_le = [f for f in facts if f.content.strip()]
    if not hop_le:
        return
    try:
        vecs = embed_texts([f.content for f in hop_le])
    except Exception as exc:
        logger.warning("Bỏ qua embedding: %s", exc)
        return
    if vecs is None:
        return
    for fact, vec in zip(hop_le, vecs, strict=True):
        fact.embedding = vec
    db.flush()


def _embed_modal(texts: list[str]) -> list[list[float]]:
    import modal

    settings = get_settings()
    try:
        lop = modal.Cls.from_name(
            settings.modal_embed_app_name,
            settings.modal_embed_class_name,
            environment_name=settings.modal_environment,
        )
    except Exception as exc:
        raise ModalEmbedError(
            f"Không tìm thấy app '{settings.modal_embed_app_name}' "
            f"(env={settings.modal_environment}) trên Modal. "
            "Đăng nhập workspace concainit452005 rồi: modal deploy modal_embed.py"
        ) from exc
    vecs = lop().encode.remote(texts)
    if not isinstance(vecs, list) or (vecs and len(vecs[0]) != EMBEDDING_DIM):
        raise ModalEmbedError("Modal trả embedding sai số chiều")
    return vecs


def _embed_local(texts: list[str]) -> list[list[float]] | None:
    model = _tai_model()
    if model is None:
        return None
    vecs = model.encode(texts, normalize_embeddings=True)
    out: list[list[float]] = []
    for v in vecs:
        row = v.tolist() if hasattr(v, "tolist") else list(v)
        if len(row) != EMBEDDING_DIM:
            logger.warning(
                "Embedding %d chiều, schema chờ %d — bỏ vector",
                len(row),
                EMBEDDING_DIM,
            )
            return None
        out.append(row)
    return out


def _tai_model() -> Any:
    global _model
    if _model is _THAT_BAI:
        return None
    if _model is not None:
        return _model
    try:
        from sentence_transformers import SentenceTransformer

        kwargs: dict[str, Any] = {}
        if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("HF_HUB_OFFLINE"):
            kwargs["local_files_only"] = True
        _model = SentenceTransformer(MODEL_NAME, **kwargs)
        return _model
    except Exception as exc:
        logger.info("Chưa có model embedding local (%s) — RAG chạy full-text.", exc)
        _model = _THAT_BAI
        return None
