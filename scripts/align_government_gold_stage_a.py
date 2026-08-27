"""Government GOLD Stage A: monotonic lexical alignment of PhoWhisper RAW against
official prepared scripts.

Deterministic only - no LLM, no embeddings. Semantic similarity is deliberately NOT used:
a paraphrased official script can be semantically close to speech that was never uttered.

Alignment is token-level Ratcliff-Obershelp (difflib.SequenceMatcher), which is monotonic
by construction, producing anchor blocks that only move forward through the official text.

Produces CANDIDATE gold only. No `text_gold` field is created anywhere.
"""

from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
OUT = GOV / "gold_stage_a"

# ---------------------------------------------------------------- normalization
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_WS = re.compile(r"\s+")

UNITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def _under_hundred(n: int) -> list[str]:
    if n < 10:
        return [UNITS[n]]
    if n < 20:
        r = n % 10
        return ["mười"] + ([] if r == 0 else [{1: "một", 5: "lăm"}.get(r, UNITS[r])])
    t, r = divmod(n, 10)
    out = [UNITS[t], "mươi"]
    if r:
        out.append({1: "mốt", 4: "tư", 5: "lăm"}.get(r, UNITS[r]))
    return out


def _under_thousand(n: int) -> list[str]:
    h, r = divmod(n, 100)
    out = [UNITS[h], "trăm"] if h else []
    if r:
        if h and r < 10:
            out.append("lẻ")
        out += _under_hundred(r)
    return out


def num_to_words(n: int) -> list[str]:
    """Deterministic Vietnamese verbalisation, so official digits can align with spoken RAW."""
    if n == 0:
        return ["không"]
    if n > 10 ** 12:
        return [str(n)]
    parts, out = [], []
    for div, name in ((10 ** 9, "tỷ"), (10 ** 6, "triệu"), (10 ** 3, "nghìn")):
        q, n = divmod(n, div)
        if q:
            parts.append((q, name))
    for q, name in parts:
        out += _under_thousand(q) + [name]
    if n:
        out += _under_thousand(n)
    return out


def normalize(text: str, *, verbalize_numbers: bool) -> str:
    """Deterministic: NFC -> casefold -> punctuation -> whitespace (+ optional numerals)."""
    t = unicodedata.normalize("NFC", text).casefold()
    t = t.replace("%", " phần trăm ")
    if verbalize_numbers:
        def rep(m):
            s = m.group(0).replace(".", "").replace(",", "")
            try:
                return " " + " ".join(num_to_words(int(s))) + " "
            except ValueError:
                return " " + m.group(0) + " "
        t = re.sub(r"\d[\d.,]*", rep, t)
    t = _PUNCT.sub(" ", t)
    return _WS.sub(" ", t).strip()


def toks(text: str, *, verbalize_numbers: bool) -> list[str]:
    return normalize(text, verbalize_numbers=verbalize_numbers).split()


# ---------------------------------------------------------------- risk lexicons
DOC_CODE = re.compile(r"\b\d+\s*/\s*[A-ZĐ][A-ZĐ\-]*(?:\s*-\s*[A-ZĐ]+)?\b")
DOC_TYPE = ["nghị định", "nghị quyết", "thông tư", "quyết định", "công văn", "tờ trình",
            "chỉ thị", "luật", "pháp lệnh"]
ORG = ["ủy ban nhân dân", "hội đồng nhân dân", "ủy ban thường vụ quốc hội", "chính phủ",
       "quốc hội", "bộ chính trị", "ban chấp hành trung ương", "mặt trận tổ quốc",
       "kiểm toán nhà nước", "tòa án nhân dân", "viện kiểm sát nhân dân"]
TITLE = ["chủ tịch quốc hội", "thủ tướng", "phó thủ tướng", "tổng bí thư", "bộ trưởng",
         "chủ tịch nước", "phó chủ tịch quốc hội", "trưởng ngành", "chánh án", "viện trưởng"]
GOV_IT = ["chuyển đổi số", "kinh tế số", "xã hội số", "công dân số", "chính phủ điện tử",
          "chính phủ số", "dữ liệu quốc gia", "an ninh mạng", "không gian mạng",
          "công nghệ thông tin", "trí tuệ nhân tạo"]
MONEY = ["tỷ đồng", "triệu đồng", "nghìn tỷ", "tỷ usd", "ngân sách"]
DATE_RE = re.compile(r"\b(ngày|tháng|năm)\b")


def risk_flags(raw_n: str, off_orig: str, off_n: str) -> list[str]:
    """Flag high-risk Government fields present in OFFICIAL text but unsupported by RAW."""
    flags: list[str] = []

    if DOC_CODE.search(off_orig):
        flags.append("DOCUMENT_CODE")          # never auto-accept, per policy

    off_nums = set(re.findall(r"\d[\d.,]*", off_orig))
    for n in off_nums:
        spoken = " ".join(num_to_words(int(n.replace(".", "").replace(",", "")))) \
            if n.replace(".", "").replace(",", "").isdigit() else None
        if spoken and spoken not in raw_n:
            flags.append("NUMBER")
            break

    if "%" in off_orig and "phần trăm" not in raw_n:
        flags.append("PERCENT")
    if DATE_RE.search(off_n) and not DATE_RE.search(raw_n):
        flags.append("DATE")
    for kw, tag in ([(k, "ORGANIZATION") for k in ORG] + [(k, "TITLE_ROLE") for k in TITLE]
                    + [(k, "DOCUMENT_TYPE") for k in DOC_TYPE] + [(k, "GOV_IT_TERM") for k in GOV_IT]
                    + [(k, "MONEY_BUDGET") for k in MONEY]):
        if kw in off_n and kw not in raw_n and tag not in flags:
            flags.append(tag)
    return sorted(set(flags))


# ---------------------------------------------------------------- alignment
def split_sentences(text: str) -> list[str]:
    """Official script -> alignable units, preserving the original wording exactly."""
    units: list[str] = []
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            continue
        pending = ""
        for s in re.split(r"(?<=[.;:!?])\s+", para):
            s = s.strip()
            if not s:
                continue
            # a bare enumerator ("1.", "a)") is not a sentence - attach it to its clause
            if re.fullmatch(r"\d+[.)]|[a-zđ][.)]", s):
                pending = s
                continue
            units.append(f"{pending} {s}".strip() if pending else s)
            pending = ""
        if pending:
            units.append(pending)
    return units


CAPTION = re.compile(
    r"^(toàn cảnh|quang cảnh|các đại biểu|các vị đại biểu|hình ảnh)\b"
    r"|phát biểu (khai mạc|bế mạc|mở đầu|kết thúc)[^.]*\.$"
    r"|\bvà các đại biểu\b",
    re.I)


def looks_like_caption(sent: str) -> bool:
    """Photo captions are embedded in official article pages but were never spoken."""
    return bool(len(sent) < 140 and CAPTION.search(sent.strip()))


def align_event(raw_words: list[dict], official: str) -> list[dict]:
    """Monotonic anchor alignment: official sentences -> RAW word spans."""
    r_tok, r_map = [], []
    for i, w in enumerate(raw_words):
        for t in toks(w["t"], verbalize_numbers=False):
            r_tok.append(t)
            r_map.append(i)

    sents = split_sentences(official)
    o_tok, o_own = [], []
    for si, s in enumerate(sents):
        for t in toks(s, verbalize_numbers=True):
            o_tok.append(t)
            o_own.append(si)

    sm = SequenceMatcher(a=r_tok, b=o_tok, autojunk=False)
    # official token index -> raw token index (monotonic anchors only)
    o2r: dict[int, int] = {}
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            o2r[blk.b + k] = blk.a + k

    out = []
    for si, sent in enumerate(sents):
        idxs = [i for i, o in enumerate(o_own) if o == si]
        if not idxs:
            continue
        anchors = [o2r[i] for i in idxs if i in o2r]
        n_tok = len(idxs)
        if not anchors:
            out.append({"official_index": si, "official_text_original": sent,
                        "n_official_tokens": n_tok, "matched_tokens": 0,
                        "coverage": 0.0, "raw_span": None})
            continue
        lo, hi = min(anchors), max(anchors)
        raw_slice = r_tok[lo:hi + 1]
        o_slice = [o_tok[i] for i in idxs]
        sim = SequenceMatcher(a=raw_slice, b=o_slice, autojunk=False).ratio()
        w_lo, w_hi = r_map[lo], r_map[hi]
        out.append({
            "official_index": si,
            "official_text_original": sent,
            "n_official_tokens": n_tok,
            "matched_tokens": len(anchors),
            "coverage": round(len(anchors) / n_tok, 4),
            "similarity": round(sim, 4),
            "length_ratio": round(len(raw_slice) / max(n_tok, 1), 3),
            "raw_span": [w_lo, w_hi],
            "raw_text": " ".join(w["t"] for w in raw_words[w_lo:w_hi + 1]),
            "start_ms": int(round(raw_words[w_lo]["s"] * 1000)),
            "end_ms": int(round(raw_words[w_hi]["e"] * 1000)),
        })
    return out


# ---------------------------------------------------------------- decision policy
SIM_ACCEPT, SIM_REJECT = 0.85, 0.55
COV_ACCEPT = 0.90
LEN_LO, LEN_HI = 0.80, 1.25


def decide(a: dict, flags: list[str]) -> tuple[str, str]:
    if not a.get("raw_span") or a.get("similarity") is None:
        return ("REJECT_ALIGNMENT",
                "No monotonic anchor found in RAW for this official sentence: the line was most "
                "likely not spoken, or was replaced by an ad-lib.")
    sim, cov, lr = a["similarity"], a["coverage"], a["length_ratio"]
    if sim < SIM_REJECT:
        return ("REJECT_ALIGNMENT",
                f"Similarity {sim:.2f} below {SIM_REJECT}: RAW does not support this official line. "
                "Not forced into alignment - false GOLD is worse than missing GOLD.")
    if "DOCUMENT_CODE" in flags:
        return ("REVIEW_REQUIRED",
                "Official text carries a document code. A code is never auto-accepted from the written "
                "script - it must be confirmed against audio before it can become GOLD.")
    if flags:
        return ("REVIEW_REQUIRED",
                "High-risk Government field(s) present in the official text but not evidenced in RAW: "
                + ", ".join(flags))
    if sim >= SIM_ACCEPT and cov >= COV_ACCEPT and LEN_LO <= lr <= LEN_HI:
        return ("AUTO_ACCEPT_CANDIDATE",
                f"Strong monotonic lexical support (similarity {sim:.2f}, coverage {cov:.2f}, "
                f"length ratio {lr:.2f}) with no high-risk field divergence.")
    reasons = []
    if sim < SIM_ACCEPT:
        reasons.append(f"similarity {sim:.2f} below {SIM_ACCEPT}")
    if cov < COV_ACCEPT:
        reasons.append(f"anchor coverage {cov:.2f} below {COV_ACCEPT}")
    if not (LEN_LO <= lr <= LEN_HI):
        reasons.append(f"length ratio {lr:.2f} outside [{LEN_LO}, {LEN_HI}] - insertion/deletion")
    return ("REVIEW_REQUIRED", "; ".join(reasons))
