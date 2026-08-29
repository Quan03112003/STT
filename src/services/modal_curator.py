"""Client gọi Curator Qwen2.5-7B + Stage-1 LoRA tự host trên Modal.

App `p034-curator-qwen`, class `CuratorQwen`, deploy từ chính repo này:

    modal profile activate concainit452005
    .venv/bin/python scripts/upload_curator_qwen_modal.py
    modal deploy src/modal/curator_qwen.py

KHÔNG NUỐT LỖI Ở ĐÂY — giống `modal_query_rewriter.py`. Quyết định "Qwen hỏng thì vẫn chạy
tiếp bằng DeepSeek" là của `agents/nodes/curator.py`; gom về một chỗ để chế độ đối chiếu
không bao giờ hiện "ok" cho một backend đã chết.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from src.config import get_settings

logger = logging.getLogger(__name__)

MODEL_LABEL = "Qwen2.5-7B-Instruct + Curator Stage-1 LoRA (Modal L4)"

_lop_cache: Any = None


class ModalCuratorError(RuntimeError):
    """Không gọi được Curator Qwen trên Modal."""


def _lay_lop() -> Any:
    """Tra `modal.Cls` một lần rồi giữ lại — bước tra tên có đi mạng."""
    global _lop_cache
    if _lop_cache is not None:
        return _lop_cache

    import modal

    settings = get_settings()
    try:
        _lop_cache = modal.Cls.from_name(
            settings.modal_curator_app_name,
            settings.modal_curator_class_name,
            environment_name=settings.modal_environment,
        )
    except Exception as exc:
        raise ModalCuratorError(
            f"Không tìm thấy app '{settings.modal_curator_app_name}' "
            f"(env={settings.modal_environment}). Kiểm tra `modal profile list` rồi deploy: "
            "modal deploy src/modal/curator_qwen.py"
        ) from exc
    return _lop_cache


def reset_cache() -> None:
    """Cho test: quên `modal.Cls` đã tra, tránh rò trạng thái giữa các test."""
    global _lop_cache
    _lop_cache = None


async def curate_batch_modal(segments: list[dict]) -> dict:
    """Làm sạch một lô. Trả nguyên payload `{"segments": [...], "meta": {...}}`.

    `segments` là list `{"id", "start_ms", "text"}` — dựng ở `agents/nodes/curator.py`,
    KHÔNG chuẩn hoá lại ở đây (thêm một contract thứ hai là cách nhanh nhất để lệch với
    contract đã train).
    """
    settings = get_settings()
    lop = await asyncio.to_thread(_lay_lop)

    try:
        ket_qua = await asyncio.wait_for(
            lop().curate.remote.aio(segments),
            timeout=settings.curator_modal_timeout_sec,
        )
    except TimeoutError as exc:
        raise ModalCuratorError(
            f"Modal Curator quá {settings.curator_modal_timeout_sec:g}s chưa trả lời "
            "(container nguội mất ~60s nạp model 7B)"
        ) from exc
    except Exception as exc:
        raise ModalCuratorError(f"Gọi Modal Curator thất bại: {exc}") from exc

    if not isinstance(ket_qua, dict):
        raise ModalCuratorError(f"Modal trả về kiểu {type(ket_qua).__name__}, cần dict")

    meta = ket_qua.get("meta") or {}
    if meta.get("parse_error"):
        raise ModalCuratorError(f"Qwen sinh JSON hỏng: {meta['parse_error']}")
    return ket_qua


async def health_modal() -> dict:
    """Ping app đang deploy — dùng cho script/debug, không nằm trên đường pipeline."""
    lop = await asyncio.to_thread(_lay_lop)
    try:
        return await lop().health.remote.aio()
    except Exception as exc:
        raise ModalCuratorError(f"health() thất bại: {exc}") from exc
