"""Router sản xuất: P(Need-Curator) của Risk Assessor V2.3 quyết định gọi DeepSeek Curator.

    PhoWhisper -> Diarization -> text_raw (+ ngữ cảnh trước/sau + confidence)
                                    |
                          Risk Assessor V2.3 (head `need_curator`)
                                    |
             P < T  -> giữ RAW            P >= T -> DeepSeek Curator

NGƯỠNG T ĐÃ ĐÓNG BĂNG = 0.29, đọc từ artifact benchmark
(`Finetune/RiskAssessor/configs/frozen_threshold.json`, khoá `frozen_threshold`), KHÔNG hằng số rời trong
code. 0.29 KHÔNG phải confidence PhoWhisper — nó là xác suất của head `need_curator`.

HAI HƯỚNG FAIL-SAFE KHÁC NHAU, CỐ Ý:
  * Router TẮT / thiếu artifact / artifact hỏng -> `RiskRouterConfig.enabled=False`, nơi gọi
    giữ NGUYÊN hành vi production hiện tại (router cũ theo confidence, hoặc thử toàn bộ).
    Không im lặng đổi sang "giữ RAW hết" — đó là hạ chất lượng transcript mà không ai yêu cầu.
  * Router BẬT nhưng suy luận LỖI trên một lô -> `score_segments` trả `{}`, nơi gọi cũng rơi
    về hành vi cũ. Không bao giờ bịa xác suất, không bao giờ mất đoạn.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from src.config import get_settings

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]

# Ngữ cảnh trước/sau bị cắt đúng như lúc train (`scripts/risk_assessor_model.build_prompt`).
CONTEXT_CHARS = 300


@dataclass(frozen=True)
class RiskRouterConfig:
    enabled: bool
    threshold: float | None
    model: str
    source: str
    reason: str = ""

    def routes(self, probability: float | None) -> bool:
        """True = đoạn này ĐƯỢC gọi DeepSeek Curator."""
        if not self.enabled or self.threshold is None or probability is None:
            return False
        return float(probability) >= self.threshold


DISABLED = RiskRouterConfig(False, None, "n/a", "n/a", "risk router disabled by configuration")


@lru_cache(maxsize=4)
def _load(path_str: str, enabled: bool) -> RiskRouterConfig:
    if not enabled:
        return DISABLED
    path = Path(path_str)
    if not path.is_absolute():
        path = REPO_ROOT / path
    if not path.is_file():
        logger.warning("Risk router bật nhưng thiếu artifact ngưỡng %s -> giữ hành vi cũ", path)
        return RiskRouterConfig(False, None, "n/a", str(path), "frozen threshold artifact not found")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Artifact ngưỡng hỏng (%s): %s -> giữ hành vi cũ", path, exc)
        return RiskRouterConfig(False, None, "n/a", str(path), f"artifact unreadable: {exc}")

    t = data.get("frozen_threshold", data.get("threshold"))
    if not isinstance(t, (int, float)) or not 0.0 <= float(t) <= 1.0:
        logger.warning("Ngưỡng không hợp lệ trong %s: %r -> giữ hành vi cũ", path, t)
        return RiskRouterConfig(False, None, "n/a", str(path), f"invalid threshold {t!r}")
    return RiskRouterConfig(True, float(t), str(data.get("model") or "unknown"), str(path))


def load_risk_router_config() -> RiskRouterConfig:
    """NGUỒN SỰ THẬT DUY NHẤT của ngưỡng. Không hard-code 0.29 ở bất kỳ chỗ nào khác."""
    s = get_settings()
    return _load(s.curator_risk_router_threshold_path, s.curator_risk_router_enabled)


def reset_cache() -> None:
    """Cho test: quên artifact đã parse."""
    _load.cache_clear()


def build_router_inputs(segments: list[Any]) -> list[dict]:
    """Hình dạng đầu vào ĐÚNG NHƯ LÚC TRAIN — chỉ những gì production có tại thời điểm định tuyến.

    Không bao giờ đưa Gold / bản DeepSeek / bản người sửa vào đây: model được train trên
    PhoWhisper RAW + hàng xóm + confidence, thêm thứ khác là đánh giá sai phân bố.

    `segments` phải theo ĐÚNG thứ tự thời gian — hàng xóm lấy từ chính danh sách này.
    """
    ket_qua: list[dict] = []
    for i, s in enumerate(segments):
        truoc = segments[i - 1].text_raw if i > 0 else None
        sau = segments[i + 1].text_raw if i + 1 < len(segments) else None
        ket_qua.append(
            {
                "id": s.id,
                "text_raw": s.text_raw or "",
                "prev_raw": (truoc or "")[:CONTEXT_CHARS] or None,
                "next_raw": (sau or "")[:CONTEXT_CHARS] or None,
                "confidence": getattr(s, "confidence", None),
            }
        )
    return ket_qua


async def score_segments(segments: list[Any]) -> dict[str, float]:
    """`{segment_id: P(Need-Curator)}`. Lỗi suy luận -> `{}` (nơi gọi rơi về hành vi cũ).

    KHÔNG bịa xác suất: đoạn nào model không trả về thì đơn giản là không có khoá.
    """
    if not segments:
        return {}
    from src.services.modal_risk_assessor import assess_batch_modal

    try:
        rows = await assess_batch_modal(build_router_inputs(segments))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Risk Assessor lỗi (%s) -> giữ hành vi định tuyến cũ", exc)
        return {}

    diem: dict[str, float] = {}
    for r in rows:
        sid = str(r.get("id") or "")
        p = r.get("need_curator_prob", r.get("need_curator_probability"))
        if sid and isinstance(p, (int, float)) and 0.0 <= float(p) <= 1.0:
            diem[sid] = float(p)
    if not diem:
        logger.warning("Risk Assessor trả về 0 xác suất hợp lệ -> giữ hành vi định tuyến cũ")
    return diem


# ---------------------------------------------------------------------------
# WARMUP — chỉ khi một lượt NHẬN DẠNG THẬT đã bắt đầu chạy
# ---------------------------------------------------------------------------
#
# Container Modal nguội mất ~30s nạp Qwen 3B 4-bit. Nếu đợi tới lúc PhoWhisper +
# diarization xong mới gọi thì 30s đó nằm THẲNG trên đường người dùng chờ. Hâm trước, song
# song với phần việc GPU/CPU đang chạy sẵn, thì tới lúc cần chấm rủi ro container đã ấm.
#
# ĐIỀU KIỆN KÍCH HOẠT RẤT HẸP, VÀ ĐÓ LÀ CHỦ Ý. Chỉ gọi từ THÂN của job RQ nhận dạng — tức là
# lượt chạy đã thực sự bắt đầu và chắc chắn sẽ cần tới Risk Assessor trong vài phút nữa.
# TUYỆT ĐỐI KHÔNG gọi từ: tải trang, mở màn transcript, poll trạng thái, healthcheck,
# startup backend, Docker health, cron. Đó chính là lỗi prewarm QueryRewriter đã phải tắt đi
# (xem `modal_query_rewriter.prewarm_modal` và hai chỗ gọi đã bị comment) — nó đốt GPU cho
# những phiên không bao giờ dùng tới model.
#
# MỘT LẦN MỖI LƯỢT, không phải "mỗi N giây". Khoá theo CHÍNH danh tính lượt chạy
# (`run_id` của operation, hoặc `job_id` khi chạy ngoài operation) nên poll lại lượt cũ
# không thể hâm thêm lần nữa, còn một lượt nhận dạng lại MỚI thì được hâm lại đúng một lần.
_da_warm: set[str] = set()
_khoa_warm = threading.Lock()


def reset_prewarm_state() -> None:
    """Cho test: quên các lượt đã hâm."""
    with _khoa_warm:
        _da_warm.clear()


def prewarm_risk_assessor(run_key: str | None) -> bool:
    """Hâm container Risk Assessor cho MỘT lượt nhận dạng. Trả True nếu lần này thật sự hâm.

    Không chặn (chạy trên thread nền) và KHÔNG BAO GIỜ ném lỗi ra ngoài: hâm máy là tối ưu
    độ trễ, hỏng thì cùng lắm là lần chấm đầu tiên chậm hơn — không được phép biến một lượt
    STT đang chạy tốt thành lượt lỗi.
    """
    if not get_settings().curator_risk_router_enabled:
        logger.info("RISK_ASSESSOR_PREWARM_SKIPPED run=%s reason=router_disabled", run_key)
        return False
    if not run_key:
        logger.info("RISK_ASSESSOR_PREWARM_SKIPPED run=%s reason=no_run_identity", run_key)
        return False

    with _khoa_warm:
        if run_key in _da_warm:
            logger.info(
                "RISK_ASSESSOR_PREWARM_SKIPPED run=%s reason=already_warmed_for_run", run_key
            )
            return False
        _da_warm.add(run_key)

    logger.info("RISK_ASSESSOR_PREWARM_REQUESTED run=%s", run_key)

    def _chay() -> None:
        import asyncio

        from src.services.modal_risk_assessor import health_modal

        try:
            asyncio.run(health_modal())
            logger.info("RISK_ASSESSOR_PREWARM_STARTED run=%s", run_key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("RISK_ASSESSOR_PREWARM_FAILED run=%s reason=%s", run_key, exc)

    threading.Thread(target=_chay, name="prewarm-risk-assessor", daemon=True).start()
    return True
