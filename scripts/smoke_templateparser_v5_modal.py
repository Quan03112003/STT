"""Direct health + inference smoke test for the deployed V5 Modal service."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import get_settings
from src.services.modal_templateparser_v5 import (
    TemplateCandidate,
    health_modal,
    predict_candidates,
)


async def main() -> None:
    os.environ["TEMPLATE_PARSER_QWEN_V5_ENABLED"] = "true"
    get_settings.cache_clear()
    health = await health_modal()
    prediction = await predict_candidates(
        [
            TemplateCandidate(
                raw="..............",
                context_before="Chủ trì: ",
                previous_line="BIÊN BẢN CUỘC HỌP",
                context_after="",
            )
        ]
    )
    print(json.dumps({"health": health, "prediction": prediction[0].model_dump()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
