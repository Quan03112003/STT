"""Backwards-compatible shim: the implementation now lives in `src/services/vi_numerals.py`.

Moved so production code (the Curator guard) can use the same numeral folding without
importing from `scripts/`. Frozen Government Stage C and benchmark scripts import
`gov_vi_numerals` by name and must keep working byte-identically, so everything is
re-exported here rather than the call sites being rewritten.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.services.vi_numerals import *  # noqa: F401,F403
from src.services.vi_numerals import (  # noqa: F401
    BIG, DIG, ROMAN_CTX, SCALE_AFTER_NAM, TENS_UNIT, ZERO_FILL,
    canon, numeralize, toks,
)
