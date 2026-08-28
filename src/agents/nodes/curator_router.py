"""Confidence router: decide WHICH segments are allowed to try the Qwen Curator.

    text_raw
       |
    confidence < T ?
       |          \\
      NO           YES
       |            |
    keep RAW    Qwen candidate -> guard -> PASS: cleaned / FAIL: RAW

The rule is `confidence < T => ALLOW Qwen to try`, never `=> trust Qwen`. Everything the
model returns still has to survive `curator_guard`, so a wrong routing decision costs GPU
time, not transcript integrity.

FAIL-SAFE DIRECTION IS ASYMMETRIC AND DELIBERATE. Every degenerate case - router disabled,
manifest missing, manifest unparseable, threshold out of range, segment carrying no
confidence at all - resolves to KEEP RAW. The dangerous default is the other one: sending
unmeasured segments to a 7B model is exactly the situation the confidence signal exists to
avoid, and `confidence=None` already means "no signal" everywhere else in the codebase
(`services/confidence_scorer.py`), never "probably bad".
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.config import get_settings

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class RouterConfig:
    """Frozen routing policy. `enabled=False` means every segment keeps RAW."""

    enabled: bool
    threshold: float | None
    metric: str
    source: str
    reason: str = ""

    def routes(self, confidence: float | None) -> bool:
        """True when this segment is ALLOWED to try the Qwen Curator."""
        if not self.enabled or self.threshold is None:
            return False
        if confidence is None:
            return False  # no signal -> RAW, never speculative GPU work
        return float(confidence) < self.threshold


DISABLED = RouterConfig(False, None, "n/a", "n/a", "router disabled by configuration")


@lru_cache(maxsize=4)
def _load(path_str: str, enabled: bool) -> RouterConfig:
    if not enabled:
        return DISABLED
    path = Path(path_str)
    if not path.is_absolute():
        path = REPO_ROOT / path
    if not path.is_file():
        logger.warning("Curator router bật nhưng thiếu manifest %s -> giữ RAW", path)
        return RouterConfig(False, None, "n/a", str(path), "threshold manifest not found")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Manifest ngưỡng hỏng (%s): %s -> giữ RAW", path, exc)
        return RouterConfig(False, None, "n/a", str(path), f"manifest unreadable: {exc}")

    if data.get("verdict") == "DISABLE_QWEN_ROUTING":
        return RouterConfig(False, None, str(data.get("confidence_metric", "")), str(path),
                            "calibration verdict: DISABLE_QWEN_ROUTING")
    t = data.get("threshold")
    if not isinstance(t, (int, float)) or not 0.0 <= float(t) <= 1.0:
        logger.warning("Ngưỡng không hợp lệ trong %s: %r -> giữ RAW", path, t)
        return RouterConfig(False, None, "n/a", str(path), f"invalid threshold {t!r}")
    return RouterConfig(True, float(t), str(data.get("confidence_metric", "")), str(path))


def load_router_config() -> RouterConfig:
    """The single source of truth for T. Never hard-code the threshold anywhere else."""
    s = get_settings()
    return _load(s.curator_router_config_path, s.curator_router_enabled)


def reset_cache() -> None:
    """For tests: forget the parsed manifest."""
    _load.cache_clear()


def route_targets(segments, config: RouterConfig | None = None) -> set[str]:
    """Ids of the segments in one batch that may try Qwen. The rest stay RAW."""
    cfg = config or load_router_config()
    return {s.id for s in segments if cfg.routes(getattr(s, "confidence", None))}
