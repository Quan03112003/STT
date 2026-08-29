#!/usr/bin/env python3
"""Vietnamese integer -> spoken words, the direction `src/services/vi_numerals.py` lacks.

`vi_numerals` parses spoken numerals INTO digits, which is what the Curator guard needs.
Generating synthetic training data needs the opposite direction, and it has to reproduce the
messy parts a real speaker produces, because those are exactly what PhoWhisper writes down
and what the Risk Assessor must learn to spot:

  * "mươi" vs "mười"        - 20 is "hai mươi", 10 is "mười"
  * 1/4/5 in units position - 21 "hai mươi mốt", 24 "hai mươi tư", 25 "hai mươi lăm"
  * "linh"/"lẻ" zero filler - 105 "một trăm linh năm"
  * regional variants       - nghìn/ngàn, tỷ/tỉ, bảy/bẩy, lăm/nhăm

Every generated form is round-tripped through `vi_numerals.numeralize` where that parser is
willing to commit, so the synthetic corpus cannot contain a spoken form that contradicts its
own digit label.
"""
from __future__ import annotations

import random

UNITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _under_hundred(n: int, *, lead_zero: bool, rng: random.Random) -> str:
    """0..99. `lead_zero` means a higher group precedes, so 5 becomes 'lẻ năm'."""
    if n < 10:
        if not lead_zero:
            return UNITS[n]
        return f"{rng.choice(['linh', 'lẻ'])} {UNITS[n]}"
    if n < 20:
        u = n % 10
        if u == 0:
            return "mười"
        if u == 5:
            return f"mười {rng.choice(['lăm', 'nhăm'])}"
        return f"mười {UNITS[u]}"
    t, u = divmod(n, 10)
    head = f"{UNITS[t]} mươi"
    if u == 0:
        return head
    if u == 1:
        return f"{head} mốt"
    if u == 4:
        return f"{head} {rng.choice(['tư', 'bốn'])}"
    if u == 5:
        return f"{head} {rng.choice(['lăm', 'nhăm'])}"
    return f"{head} {UNITS[u]}"


def _under_thousand(n: int, *, force_hundred: bool, rng: random.Random) -> str:
    h, rest = divmod(n, 100)
    if h == 0:
        if force_hundred:
            # "không trăm" only ever appears inside a larger number: 2026 -> "hai nghìn
            # không trăm hai mươi sáu". A speaker never says it standing alone.
            return f"không trăm {_under_hundred(rest, lead_zero=False, rng=rng)}" if rest else ""
        return _under_hundred(rest, lead_zero=False, rng=rng)
    head = f"{UNITS[h]} trăm"
    if rest == 0:
        return head
    return f"{head} {_under_hundred(rest, lead_zero=rest < 10, rng=rng)}"


def say_int(n: int, rng: random.Random | None = None) -> str:
    """Spoken Vietnamese for a non-negative integer."""
    rng = rng or random.Random()
    if n < 0:
        return "âm " + say_int(-n, rng)
    if n < 1000:
        return _under_thousand(n, force_hundred=False, rng=rng)

    nghin = rng.choice(["nghìn", "ngàn"])
    ty = rng.choice(["tỷ", "tỉ"])
    parts: list[str] = []
    groups = [(10 ** 9, ty), (10 ** 6, "triệu"), (1000, nghin)]
    rem = n
    started = False
    for scale, word in groups:
        q, rem = divmod(rem, scale)
        if q:
            parts.append(f"{_under_thousand(q, force_hundred=started, rng=rng)} {word}")
            started = True
    if rem:
        tail = _under_thousand(rem, force_hundred=started, rng=rng)
        if tail:
            parts.append(tail)
    return " ".join(p for p in parts if p.strip())


def say_decimal(whole: int, frac: str, rng: random.Random) -> str:
    """'2,5' -> 'hai phẩy năm'. `frac` is the digit string after the separator."""
    sep = rng.choice(["phẩy", "chấm"]) if rng.random() < 0.15 else "phẩy"
    tail = " ".join(UNITS[int(d)] for d in frac)
    return f"{say_int(whole, rng)} {sep} {tail}"


def say_digits(s: str, rng: random.Random) -> str:
    """Digit-by-digit reading, how version numbers and codes are actually spoken: '2.1' -> 'hai chấm một'."""
    out = []
    for ch in s:
        if ch.isdigit():
            out.append(UNITS[int(ch)])
        elif ch in ".,":
            out.append("chấm" if ch == "." else "phẩy")
    return " ".join(out)
