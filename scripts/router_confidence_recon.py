"""Reconstruct production segment confidence for Government DEV/BENCHMARK.

Production confidence (`services/diarize_stt.py::_do_tin_cay_toi_thieu`, documented in
`services/confidence_scorer.py`) is min(word.probability) over the words of one segment.
The Government gold rows do not store that field, but the SAME PhoWhisper run stored every
word's probability in `phowhisper_raw_v2/raw_segments.jsonl`, so the metric is RECOMPUTED
from the identical source, not invented. Every segment is required to reproduce its
`text_raw` word-for-word from the selected span, else it is reported as unmapped.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "Finetune/curator_finetune/data/government_v1/phowhisper_raw_v2/raw_segments.jsonl"
CANON = ROOT / "Finetune/curator_finetune/data/curator_government_v2_train"


def _raw_index() -> dict[str, list[dict]]:
    return {
        json.loads(l)["segment_id"]: json.loads(l)["words"]
        for l in RAW.read_text(encoding="utf-8").splitlines() if l.strip()
    }


def _raw_key(sample_id: str, source_id: str) -> str:
    m = re.search(r"_(P\d{2})_B\d", sample_id) or re.search(r"_(part\d)_B\d", sample_id)
    return f"{source_id}_{m.group(1)}" if m else source_id


def load_split(name: str) -> list[dict]:
    """Canonical rows with per-segment `confidence` attached. Raises on any unmapped segment."""
    words = _raw_index()
    rows = [json.loads(l) for l in (CANON / name).read_text(encoding="utf-8").splitlines() if l.strip()]
    bad: list[str] = []
    for x in rows:
        ws = words.get(_raw_key(x["sample_id"], x["source_id"]))
        if ws is None:
            bad.append(f"{x['sample_id']}: no raw audio part")
            continue
        for s in x["input_segments"]:
            s0, s1 = s["start_ms"] / 1000.0, s["end_ms"] / 1000.0
            sel = [w for w in ws if w["s"] >= s0 - 0.02 and w["e"] <= s1 + 0.02]
            if " ".join(w["t"] for w in sel).strip() != s["text"].strip():
                bad.append(f"{x['sample_id']}/{s['id']}: word span does not reproduce text_raw")
                continue
            probs = [w["c"] for w in sel if w.get("c") is not None]
            # min(): the production formula. None only if no word carried a probability.
            s["confidence"] = round(min(probs), 6) if probs else None
            s["n_words"] = len(sel)
    if bad:
        raise RuntimeError("confidence reconstruction failed:\n  " + "\n  ".join(bad))
    return rows
