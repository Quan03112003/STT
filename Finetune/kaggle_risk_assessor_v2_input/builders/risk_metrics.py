#!/usr/bin/env python3
"""Objective RAW/DeepSeek/GOLD metrics shared by the Risk Assessor V2 tooling.

Why this module exists separately: Risk Assessor V1 decided `need_curator` from a single
normalised WER gain. `router_eval_core.norm_text` casefolds and strips punctuation, so the
Curator's most common contribution — sentence boundaries and capitalisation — scored exactly
0.0 and the label collapsed onto `asr_risk`. Every metric below is computed on BOTH a
normalised and an unnormalised view so no single blind spot can decide a label again.

Nothing here fabricates a threshold. Thresholds live in `audit_risk_metric_distribution.py`,
which reads them off the real distribution.
"""
from __future__ import annotations

import difflib
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import router_eval_core as EV  # noqa: E402

# Marks that carry sentence structure in Vietnamese transcripts. Quotes and brackets are
# included because the Curator adds them around quoted speech and product names.
PUNCT = set(".,;:!?…-–—()[]\"'/%")


def _nfc(t: str) -> str:
    return unicodedata.normalize("NFC", str(t or ""))


def similarity(a: str, b: str) -> float:
    """Unnormalised character similarity in [0,1]. Sees punctuation and capitalisation."""
    return difflib.SequenceMatcher(a=_nfc(a), b=_nfc(b), autojunk=False).ratio()


def punct_profile(t: str) -> str:
    """The structural skeleton of a text: punctuation marks in order, plus a marker for each
    capitalised word. Content words are erased, so comparing two profiles measures ONLY the
    punctuation and capitalisation work — which normalised WER cannot see at all.
    """
    out = []
    for tok in re.findall(r"\w+|[^\w\s]", _nfc(t), flags=re.UNICODE):
        if tok in PUNCT:
            out.append(tok)
        elif tok[:1].isupper():
            out.append("^")
    return "".join(out)


def content_tokens(t: str) -> list[str]:
    """Casefolded word tokens with punctuation removed — the content, ignoring structure."""
    return EV.norm_text(t).split()


def content_preserved(raw: str, cand: str) -> float:
    """Fraction of RAW's content tokens still present in the candidate.

    Guards the direction WER cannot distinguish: a candidate that deletes half the sentence
    and one that rewrites it score similarly, but only the first is a content-loss failure.
    """
    rw = content_tokens(raw)
    if not rw:
        return 1.0
    cd = content_tokens(cand)
    sm = difflib.SequenceMatcher(a=rw, b=cd, autojunk=False)
    kept = sum(blk.size for blk in sm.get_matching_blocks())
    return kept / len(rw)


def compare(raw: str, gold: str, deepseek: str | None) -> dict[str, Any]:
    """All fields section C of the task requires, plus the content-preservation check."""
    raw_wer = EV.rate([gold], [raw])
    raw_cer = EV.rate([gold], [raw], chars=True)
    raw_sim = similarity(raw, gold)
    g_prof = punct_profile(gold)
    raw_punct = similarity(punct_profile(raw), g_prof)

    m: dict[str, Any] = {
        "raw_to_gold_wer": round(raw_wer, 6),
        "raw_to_gold_cer": round(raw_cer, 6),
        "raw_to_gold_similarity": round(raw_sim, 6),
        "raw_to_gold_punct_similarity": round(raw_punct, 6),
        "deepseek_to_gold_wer": None,
        "deepseek_to_gold_cer": None,
        "deepseek_to_gold_similarity": None,
        "deepseek_to_gold_punct_similarity": None,
        "deepseek_gain_wer": None,
        "deepseek_gain_cer": None,
        "deepseek_gain_similarity": None,
        "punctuation_gain": None,
        "deepseek_content_preserved": None,
        "deepseek_identical_to_raw": None,
        "has_deepseek": False,
    }
    if not deepseek:
        return m

    ds_wer = EV.rate([gold], [deepseek])
    ds_cer = EV.rate([gold], [deepseek], chars=True)
    ds_sim = similarity(deepseek, gold)
    ds_punct = similarity(punct_profile(deepseek), g_prof)
    m.update(
        has_deepseek=True,
        deepseek_to_gold_wer=round(ds_wer, 6),
        deepseek_to_gold_cer=round(ds_cer, 6),
        deepseek_to_gold_similarity=round(ds_sim, 6),
        deepseek_to_gold_punct_similarity=round(ds_punct, 6),
        deepseek_gain_wer=round(raw_wer - ds_wer, 6),
        deepseek_gain_cer=round(raw_cer - ds_cer, 6),
        deepseek_gain_similarity=round(ds_sim - raw_sim, 6),
        punctuation_gain=round(ds_punct - raw_punct, 6),
        deepseek_content_preserved=round(content_preserved(raw, deepseek), 6),
        deepseek_identical_to_raw=_nfc(deepseek).strip() == _nfc(raw).strip(),
    )
    return m
