"""Deterministic Vietnamese spoken-numeral <-> digit normalisation.

Originally written for Government gold Stage C (`scripts/build_government_gold_stage_c.py`);
MOVED here unchanged because the production Curator guard needs the same folding to tell a
legitimate "một trăm chín mươi ba" -> "193" rewrite from an invented figure. Without it the
guard would reject every correct numeral correction the Curator is supposed to make.
`scripts/gov_vi_numerals.py` now re-exports this module, so the frozen Stage C / benchmark
scripts keep their import path and there is exactly ONE implementation.

Stage C may only auto-accept a Gemini edit when equivalence can be PROVEN. The single
largest class of flagged edits is verbalisation: PhoWhisper RAW writes "một trăm chín
mươi ba", Gemini writes "193". Proving those equal requires parsing Vietnamese number
words, not pattern-guessing.

Design rule: the parser is applied SYMMETRICALLY to both sides of every comparison. A
parse failure therefore biases toward "not proven" -> manual review, never toward a
false acceptance. Ambiguous words are deliberately NOT parsed:

  "năm"  - both the digit 5 and the noun "year". Parsed as 5 only when a scale word
           follows ("năm trăm", "năm nghìn"). "hai mươi năm" stays 20 + "năm", so a
           Gemini "25" there fails to match and goes to a human. That is correct.
  "tư"   - 4 only directly after "mươi"/"mười" ("hai mươi tư"); elsewhere it is a
           common noun/adjective.
  "mốt", "lăm", "nhăm" - unit forms that exist only in tens position.
"""

from __future__ import annotations

import re
import unicodedata

DIG = {"không": 0, "một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5,
       "sáu": 6, "bảy": 7, "bẩy": 7, "chín": 9, "tám": 8}
TENS_UNIT = {"mốt": 1, "lăm": 5, "nhăm": 5, "tư": 4}   # only valid after mươi/mười
BIG = {"nghìn": 1000, "ngàn": 1000, "triệu": 10 ** 6, "tỷ": 10 ** 9, "tỉ": 10 ** 9}
ZERO_FILL = {"linh", "lẻ"}
SCALE_AFTER_NAM = set(BIG) | {"trăm"}

_TOK = re.compile(r"\w+|%", re.UNICODE)


def _is_start(tok: str, prev: str | None, nxt: str | None) -> bool:
    if tok.isdigit() or tok == "mười":
        return True
    if tok == "năm":
        # "năm mươi" is unambiguously 50; "hai mươi năm" is left unparsed on purpose.
        return nxt in SCALE_AFTER_NAM or nxt == "mươi" or prev in ("phẩy", "chấm")
    return tok in DIG


def _is_cont(tok: str, prev: str, nxt: str | None) -> bool:
    if tok.isdigit():
        return prev in BIG or prev == "trăm"
    if tok in ("mươi", "trăm") or tok in BIG:
        return True
    if tok == "mười":
        return prev in BIG or prev in ZERO_FILL or prev == "trăm"
    if tok in ZERO_FILL:
        return prev == "trăm" or prev in BIG
    if tok in TENS_UNIT:
        return prev in ("mươi", "mười")
    if tok == "năm":
        return nxt in SCALE_AFTER_NAM
    return tok in DIG


def _parse(tokens: list[str]) -> int | None:
    """Fold a validated run of Vietnamese number words into an integer."""
    total = 0
    seg = 0
    num: int | None = None
    for t in tokens:
        if t in TENS_UNIT and num is None and seg % 100 != 0:
            num = TENS_UNIT[t]
        elif t in DIG or t.isdigit():
            if num is not None:
                return None          # two bare values in a row: ambiguous, refuse
            num = DIG[t] if t in DIG else int(t)
        elif t == "mười":
            if num is not None:
                return None
            seg += 10
        elif t == "mươi":
            seg += (num or 0) * 10
            num = None
        elif t == "trăm":
            seg += (num or 0) * 100
            num = None
        elif t in ZERO_FILL:
            num = None
        elif t in BIG:
            v = seg + (num or 0)
            if v == 0:
                # chained multiplier: "ba nghìn tỷ" == 3000 x 10^9
                if total == 0:
                    return None
                total *= BIG[t]
            else:
                total += v * BIG[t]
            seg, num = 0, None
        elif t in TENS_UNIT:
            num = TENS_UNIT[t]
        else:
            return None
    return total + seg + (num or 0)


def numeralize(text: str) -> str:
    """Replace every unambiguous run of Vietnamese number words with its digits."""
    toks = _TOK.findall(text)
    out: list[str] = []
    i = 0
    n = len(toks)
    while i < n:
        nxt = toks[i + 1] if i + 1 < n else None
        prev = toks[i - 1] if i else None
        if prev in ROMAN_CTX:
            rv = _roman(toks[i])
            if rv is not None:
                out.append(str(rv))
                i += 1
                continue
        if not _is_start(toks[i], prev, nxt):
            out.append(toks[i])
            i += 1
            continue
        j = i + 1
        while j < n and _is_cont(toks[j], toks[j - 1], toks[j + 1] if j + 1 < n else None):
            j += 1
        # a trailing scale-less dangler ("hai mươi" + nothing) is still a valid number
        # Longest parsing prefix, so an ambiguous tail cannot void the whole run.
        while j > i:
            val = _parse(toks[i:j])
            if val is not None:
                break
            j -= 1
        if j == i:
            out.append(toks[i])
            i += 1
        else:
            out.append(str(val))
            i = j
    return " ".join(out)


# Official Government text writes assembly/session ordinals in Roman numerals
# ("Quốc hội khóa XV") where PhoWhisper RAW writes them spoken ("khóa mười lăm").
# Only converted directly after an ordinal context word, so a stray token that merely
# looks Roman is left alone.
ROMAN_CTX = {"khóa", "kỳ", "thứ", "chương", "điều", "phần", "mục", "đại", "hội",
             "nhiệm", "quyển", "loại", "nhóm"}
_ROMAN = re.compile(r"^[ivxlcdm]{1,8}$")
_RVAL = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def _roman(tok: str) -> int | None:
    if not _ROMAN.match(tok) or len(tok) < 2:
        return None
    total, prev = 0, 0
    for ch in reversed(tok):
        v = _RVAL[ch]
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total or None


_THOUSAND_SEP = re.compile(r"(?<=\d)[.](?=\d{3}\b)")
_DEC_COMMA = re.compile(r"(?<=\d),(?=\d)")


def canon(text: str) -> str:
    """Comparison form: case/punctuation-free, digits canonical, % explicit.

    Keeps '%' and digits (unlike gov_stage_b_lib.norm) so that PERCENT and NUMBER
    divergence can still be measured AFTER verbalisation has been resolved.
    """
    t = unicodedata.normalize("NFC", text or "").casefold()
    t = _THOUSAND_SEP.sub("", t)
    t = _DEC_COMMA.sub(".", t)
    t = re.sub(r"(?<=\d)\s*%", " % ", t)
    t = t.replace("phần trăm", " % ")
    t = re.sub(r"[^\w\s%.]", " ", t)
    t = re.sub(r"(?<!\d)\.(?!\d)", " ", t)          # sentence dots go, decimal dots stay
    t = re.sub(r"\s+", " ", t).strip()
    t = numeralize(t)
    t = re.sub(r"(\d+)\s+(?:phẩy|chấm)\s+(\d+)", r"\1.\2", t)
    return re.sub(r"\s+", " ", t).strip()


def toks(text: str) -> list[str]:
    return canon(text).split()
