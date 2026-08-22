"""Client gọi Stage-1 QueryRewriter (Qwen2.5-7B-Instruct + LoRA) tự host trên Modal.

App `p034-query-rewriter`, class `QueryRewriter`, deploy từ repo FineTune-QueryRewriter:

    modal profile activate thangg05
    modal deploy deploy/modal_query_rewriter.py

VÌ SAO CÓ FILE NÀY THAY VÌ THÊM MỘT `get_structured_llm` NỮA: LoRA adapter KHÔNG phát được
tool call, mà `get_structured_llm(..., method="function_calling")` lại dựa hẳn vào tool call
để ép schema. Nên phía Modal trả thẳng dict `{"query": ...}` — đúng shape của `RewrittenQuery`
— và ở đây chỉ cần bóc `query` ra, không cần contract mới.

KHÔNG NUỐT LỖI Ở ĐÂY. Việc "rewriter hỏng thì dùng câu gốc" là quyết định của
`agents/nodes/query_rewriter.py`; gom về đúng một chỗ để không có hai tầng cùng degrade rồi
che mất nhau (mỗi backend tự nuốt lỗi thì chế độ so sánh sẽ hiện "ok" cho cả hai kể cả khi
Modal chết, đúng thứ làm hỏng phép đối chiếu).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from src.config import get_settings

logger = logging.getLogger(__name__)

# Nhãn hiện lên UI đối chiếu. Bám theo docs/MODAL_DEPLOYMENT.md của repo fine-tune.
MODEL_LABEL = "Qwen2.5-7B-Instruct + Stage-1 LoRA (Modal L4)"

_lop_cache: Any = None


class ModalRewriterError(RuntimeError):
    """Không gọi được QueryRewriter trên Modal."""


def _lay_lop_rewriter() -> Any:
    """Tra `modal.Cls` một lần rồi giữ lại — bước tra tên có đi mạng, đừng lặp mỗi câu hỏi."""
    global _lop_cache
    if _lop_cache is not None:
        return _lop_cache

    import modal

    settings = get_settings()
    try:
        _lop_cache = modal.Cls.from_name(
            settings.modal_rewriter_app_name,
            settings.modal_rewriter_class_name,
            environment_name=settings.modal_environment,
        )
    except Exception as exc:
        raise ModalRewriterError(
            f"Không tìm thấy app '{settings.modal_rewriter_app_name}' "
            f"(env={settings.modal_environment}) trên Modal. Kiểm tra đang ở đúng workspace "
            "(`modal profile list`) rồi deploy: modal deploy deploy/modal_query_rewriter.py"
        ) from exc
    return _lop_cache


async def rewrite_query_modal(message: str, history: str = "") -> str:
    """Câu viết lại từ Qwen trên Modal. Lỗi/timeout → raise `ModalRewriterError`.

    `history` truyền thẳng chuỗi mà `_lich_su_ngan()` đã dựng: phía Modal nhận cả chuỗi
    dựng sẵn lẫn list `{"role", "content"}`, và tự render lại theo đúng contract mà
    Stage-1 được huấn luyện (nhãn `user:`/`ai:`, `(không có)` khi trống, tối đa 3 lượt).
    Không tự chuẩn hoá lại ở đây — làm thế là tạo ra một contract thứ hai lệch với contract
    đã train.
    """
    settings = get_settings()
    lop = await asyncio.to_thread(_lay_lop_rewriter)

    try:
        ket_qua = await asyncio.wait_for(
            lop().rewrite.remote.aio(message, history or None),
            timeout=settings.query_rewriter_timeout_sec,
        )
    except TimeoutError as exc:
        raise ModalRewriterError(
            f"Modal QueryRewriter quá {settings.query_rewriter_timeout_sec:g}s chưa trả lời "
            "(container nguội mất ~20s nạp model)"
        ) from exc
    except Exception as exc:
        raise ModalRewriterError(f"Gọi Modal QueryRewriter thất bại: {exc}") from exc

    if not isinstance(ket_qua, dict):
        raise ModalRewriterError(f"Modal trả về kiểu {type(ket_qua).__name__}, cần dict")
    return str(ket_qua.get("query") or "").strip()


async def health_modal() -> dict:
    """Ping app đang deploy — dùng cho `scripts/`/debug, không nằm trên đường chat."""
    lop = await asyncio.to_thread(_lay_lop_rewriter)
    try:
        return await lop().health.remote.aio()
    except Exception as exc:
        raise ModalRewriterError(f"health() thất bại: {exc}") from exc
