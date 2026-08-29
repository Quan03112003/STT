"""Client gọi Risk Assessor V2.3 (Qwen2.5-3B + QLoRA + multi-task heads) trên Modal.

App `p034-risk-assessor-v23`, class `RiskAssessorV23` — định nghĩa ở `src/modal/risk_assessor_v23.py`.

KHÔNG NUỐT LỖI Ở ĐÂY, giống `modal_curator.py`. Quyết định "router hỏng thì rơi về hành vi
cũ" là của `services/risk_assessor_router.py`; gom về một chỗ để không bao giờ có chuyện một
backend chết mà log vẫn báo "đã định tuyến".

TUYỆT ĐỐI KHÔNG sinh xác suất giả ở đây. Không gọi được model thì ném lỗi — router sẽ rơi về
hành vi production hiện tại, chứ không bịa `need_curator_probability`.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from src.config import get_settings

logger = logging.getLogger(__name__)

MODEL_LABEL = "Qwen2.5-3B-Instruct + Risk Assessor V2.3 QLoRA + heads (Modal)"

_lop_cache: Any = None


class ModalRiskAssessorError(RuntimeError):
    """Không gọi được Risk Assessor trên Modal."""


def _lay_lop() -> Any:
    global _lop_cache
    if _lop_cache is not None:
        return _lop_cache

    import modal

    settings = get_settings()
    try:
        _lop_cache = modal.Cls.from_name(
            settings.modal_risk_assessor_app_name,
            settings.modal_risk_assessor_class_name,
            environment_name=settings.modal_environment,
        )
    except Exception as exc:
        raise ModalRiskAssessorError(
            f"Không tìm thấy app '{settings.modal_risk_assessor_app_name}' "
            f"(env={settings.modal_environment}). Deploy: "
            "modal deploy src/modal/risk_assessor_v23.py"
        ) from exc
    return _lop_cache


def reset_cache() -> None:
    """Cho test: quên `modal.Cls` đã tra."""
    global _lop_cache
    _lop_cache = None


async def assess_batch_modal(records: list[dict]) -> list[dict]:
    """Chấm rủi ro một lô.

    `records`: `[{"id", "text_raw", "prev_raw", "next_raw", "confidence"}]` — dựng ở
    `services/risk_assessor_router.py` theo ĐÚNG hình dạng đầu vào lúc train
    (`scripts/risk_assessor_model.build_prompt`). KHÔNG chuẩn hoá lại ở đây.

    Trả `[{"id", "need_curator_prob", ...}]`.
    """
    settings = get_settings()
    lop = await asyncio.to_thread(_lay_lop)

    try:
        ket_qua = await asyncio.wait_for(
            lop().assess.remote.aio(records),
            timeout=settings.risk_assessor_modal_timeout_sec,
        )
    except TimeoutError as exc:
        raise ModalRiskAssessorError(
            f"Modal Risk Assessor quá {settings.risk_assessor_modal_timeout_sec:g}s chưa trả lời"
        ) from exc
    except Exception as exc:
        raise ModalRiskAssessorError(f"Gọi Modal Risk Assessor thất bại: {exc}") from exc

    if isinstance(ket_qua, dict):
        ket_qua = ket_qua.get("segments") or []
    if not isinstance(ket_qua, list):
        raise ModalRiskAssessorError(f"Modal trả về kiểu {type(ket_qua).__name__}, cần list")
    return [r for r in ket_qua if isinstance(r, dict)]


async def health_modal() -> dict:
    lop = await asyncio.to_thread(_lay_lop)
    try:
        return await lop().health.remote.aio()
    except Exception as exc:
        raise ModalRiskAssessorError(f"health() thất bại: {exc}") from exc
