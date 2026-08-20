"""Gắn A-móc + hồ sơ: thay binding `_handle_rag_chat`, không sửa thân hàm cũ."""

from __future__ import annotations

from src.core.logging import get_logger

logger = get_logger(__name__)

_installed = False
_routes_bound = False


def install_memory_hooks(chat_router=None) -> None:
    global _installed, _routes_bound
    if not _installed:
        from src.services import chat_service
        from src.services.memory_chat_service import handle_rag_chat_with_memory

        chat_service._handle_rag_chat = handle_rag_chat_with_memory
        _installed = True
        logger.info("A-moc memory hooks installed")
    if chat_router is not None and not _routes_bound:
        from src.services.memory_profile_routes import bind_profile_routes

        bind_profile_routes(chat_router)
        _routes_bound = True
        logger.info("A-moc profile routes bound")
