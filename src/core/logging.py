"""Cấu hình logging tập trung.

Dùng ở mọi file thay cho `print()`:

    from src.core.logging import get_logger

    logger = get_logger(__name__)
    logger.info("Đã transcribe xong file %s", file_id)
"""

import logging
import sys

from src.config import get_settings

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"


def setup_logging() -> None:
    """Khởi tạo logging cho toàn app. Gọi 1 lần trong lifespan của `main.py`."""
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level,
        format=_LOG_FORMAT,
        stream=sys.stdout,
        force=True,
    )


def get_logger(name: str) -> logging.Logger:
    """Lấy logger cho 1 module. Luôn truyền `__name__`."""
    return logging.getLogger(name)
