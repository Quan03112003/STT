"""Opt-in Langfuse callback wiring that never blocks the production pipeline."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Load .env từ project root E:\AIVIN\P-034
PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(
    PROJECT_ROOT / ".env",
    override=False,
)


logger = logging.getLogger(__name__)


def with_langfuse_config(
    runnable: Any,
    *,
    component: str,
) -> Any:
    """Attach Langfuse callback nếu đã cấu hình credentials."""

    public_key = os.getenv(
        "LANGFUSE_PUBLIC_KEY",
        "",
    ).strip()

    secret_key = os.getenv(
        "LANGFUSE_SECRET_KEY",
        "",
    ).strip()

    if not public_key or not secret_key:
        logger.debug(
            "Langfuse disabled: thiếu PUBLIC_KEY hoặc SECRET_KEY"
        )
        return runnable

    try:
        from langfuse.langchain import CallbackHandler

        handler = CallbackHandler()

        return runnable.with_config(
            {
                "callbacks": [
                    handler
                ],
                "metadata": {
                    "langfuse_tags": [
                        "evaluation",
                        component,
                    ],
                    "evaluation_component": component,
                },
                "run_name": component,
            }
        )

    except Exception as exc:
        logger.warning(
            "Không thể bật Langfuse cho %s: %s",
            component,
            exc,
        )

        return runnable
