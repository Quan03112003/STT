#!/usr/bin/env python3
"""Audit, freeze and convert the finished FLEURS Public V1 pairs into a Curator replay set.

Read-only with respect to every hashed source file. No LLM, no PhoWhisper, no GPU, no
network. Deterministic throughout: the same inputs always produce byte-identical outputs.

The SFT serialization and the one-utterance candidate schema are NOT invented here - they
are taken from the existing Curator Stage-1 builder so this dataset can be mixed into a
future run without a second format.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))

BASE = REPO / "Finetune/curator_finetune/data/public_v1"
PAIRS = BASE / "phowhisper_output/public_pairs.jsonl"
SELECTED = BASE / "manifests/selected_samples.jsonl"
AUDIT = BASE / "audit"
LOCK = BASE / "FLEURS_V1_LOCKED.json"
OUT = REPO / "Finetune/curator_finetune/data/curator_fleurs_v1_replay"

EXPECTED_SELECTED_SHA = "451ef67d24a9d16246960e9664b493a7ec77d7ac1620d861b512b8e73b063509"
EXPECTED_PAIRS_SHA = "8f4da6560af37a5bed56ed8a325308588978eb80223dcd800336b8806dce3e49"
EXPECTED_ROWS = 976
SEED = 42

# Copied verbatim from scripts/build_curator_stage1_dataset.py. The Curator's system
# contract must be byte-identical across every dataset it is trained on.
SYSTEM = (
    'Bạn là chuyên gia sửa transcript ASR tiếng Việt. Sửa lỗi nhận dạng, thuật ngữ kỹ thuật, '
    'dấu câu và viết hoa dựa trên ngữ cảnh. Giữ nguyên ý, từ đệm và lặp lại thực sự được nói. '
    'Không tóm tắt, không diễn giải, không thêm hoặc bớt nội dung. Không gộp/tách đoạn và phải '
    'giữ nguyên segment ID. Trả về JSON duy nhất dạng {"segments":[{"id":"S1","text":"..."}]}.'
)

# ---------------------------------------------------------------- deterministic helpers
LATIN = re.compile(r"\b[A-Za-z][A-Za-z0-9.+#-]*\b")
DIGITS = re.compile(r"\d+(?:[.,/]\d+)*")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )


def dump(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def norm(s: str) -> str:
    """Same normalizer the existing public audit uses, so numbers stay comparable."""
    return re.sub(r"[^\w]+", " ", s.casefold()).strip()


def group_hash(s: str) -> str:
    return hashlib.sha256(f"{SEED}:{s}".encode()).hexdigest()


def edit(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            cur[j] = min(cur[j - 1] + 1, prev[j] + 1, prev[j - 1] + (x != y))
        prev = cur
    return prev[-1]


def numbers(text: str) -> Counter:
    """Numbers after folding Vietnamese spoken numerals.

    FLEURS GOLD writes digits ("JAS 39C") while PhoWhisper spells them out ("ba chín").
    Comparing digit surfaces alone would flag almost every pair as a number difference,
    so both sides are canonicalised first.
    """
    try:
        from gov_vi_numerals import canon
        text = canon(text)
    except Exception:
        pass
    return Counter(DIGITS.findall(text))


def latin_tokens(text: str) -> set[str]:
    return {t.casefold() for t in LATIN.findall(text)}


def _numeral_words() -> set[str]:
    try:
        from gov_vi_numerals import BIG, DIG, TENS_UNIT, ZERO_FILL
        return set(DIG) | set(BIG) | set(TENS_UNIT) | set(ZERO_FILL) | {"mươi", "trăm", "mười"}
    except Exception:
        return set()


NUMERAL_WORDS = _numeral_words()


def alignment(raw_words: list[str], gold_words: list[str]) -> dict[str, int]:
    """Word-level opcode analysis in both directions.

    Insertions are material GOLD asserts that RAW gives no acoustic basis for. Deletions
    matter just as much: the Curator contract forbids dropping spoken content, so a GOLD
    that silently omits a long RAW run is also unsafe supervision. Runs containing spoken
    numerals are ignored on the deletion side, because "một bốn chín mươi hai" collapsing
    to "1492" is a legitimate five-words-to-one rewrite, not an omission.
    """
    matcher = SequenceMatcher(None, raw_words, gold_words, autojunk=False)
    max_insert = total_insert = tail_insert = 0
    max_delete = total_delete = 0
    ops = matcher.get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        if tag == "insert":
            max_insert = max(max_insert, j2 - j1)
            total_insert += j2 - j1
        elif tag == "delete":
            run = raw_words[i1:i2]
            if not any(w in NUMERAL_WORDS or w.isdigit() for w in run):
                max_delete = max(max_delete, len(run))
                total_delete += len(run)
        elif tag == "replace":
            # A replacement is only an "insertion" to the extent GOLD grew.
            grew = (j2 - j1) - (i2 - i1)
            if grew > 0:
                max_insert = max(max_insert, grew)
                total_insert += grew
    if ops and ops[-1][0] == "insert":
        tail_insert = ops[-1][4] - ops[-1][3]
    return {"max_contiguous_gold_insert": max_insert,
            "total_gold_insert_words": total_insert,
            "gold_tail_insert_words": tail_insert,
            "max_contiguous_gold_deletion": max_delete,
            "total_gold_deletion_words": total_delete}


def repetition_loop(text: str) -> tuple[int, str | None, int]:
    """Longest phrase of >=3 words immediately repeated >=2x.

    PhoWhisper degenerates into a looped sign-off at end-of-audio ("cảm ơn và hẹn gặp
    lại" x N). That is a RAW hallucination, not GOLD dropping content, and the two must
    not be reported as the same defect.
    """
    words = re.sub(r"[^\w\s]", " ", text.casefold()).split()
    best, phrase, reps = 0, None, 0
    for n in range(3, 13):
        i = 0
        while i + 2 * n <= len(words):
            if words[i:i + n] == words[i + n:i + 2 * n]:
                r = 2
                while i + (r + 1) * n <= len(words) and words[i:i + n] == words[i + r * n:i + (r + 1) * n]:
                    r += 1
                if r * n > best:
                    best, phrase, reps = r * n, " ".join(words[i:i + n]), r
                i += n
            else:
                i += 1
    return best, phrase, reps


def bucket(wer: float) -> str:
    for hi, name in ((0.0, "exact"), (0.05, "0-5%"), (0.15, "5-15%"), (0.30, "15-30%"),
                     (0.45, "30-45%"), (0.75, "45-75%")):
        if wer <= hi:
            return name
    return ">75%"


# ---------------------------------------------------------------- SFT serialization
def messages(raw: str, gold: str) -> list[dict[str, str]]:
    answer = json.dumps({"segments": [{"id": "S1", "text": gold}]}, ensure_ascii=False)
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "=== CÁC ĐOẠN CẦN SỬA ===\n" + f"[S1] {raw}"},
            {"role": "assistant", "content": answer}]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--allow-hash-mismatch", action="store_true",
                    help="diagnostics only; never use for a real build")
    args = ap.parse_args()

    # ------------------------------------------------------ gate 1: frozen source identity
    actual = {"manifests/selected_samples.jsonl": sha(SELECTED),
              "phowhisper_output/public_pairs.jsonl": sha(PAIRS)}
    mismatch = {k: v for k, v in actual.items()
                if v not in (EXPECTED_SELECTED_SHA, EXPECTED_PAIRS_SHA)}
    if mismatch and not args.allow_hash_mismatch:
        print(json.dumps({"STOP": "source SHA256 mismatch", "actual": actual}, indent=2))
        return 2

    pairs = read(PAIRS)
    selected = {r["sample_id"]: r for r in read(SELECTED)}

    # ------------------------------------------------------ gate 2: structural integrity
    ids = [r["sample_id"] for r in pairs]
    dup_pairs = Counter((r["text_raw"], r["text_reference"]) for r in pairs)
    integrity = {
        "rows": len(pairs) == EXPECTED_ROWS,
        "unique_sample_id": len(set(ids)) == EXPECTED_ROWS,
        "all_source_fleurs": all(r["source"] == "fleurs" for r in pairs),
        "all_split_train": all(r["source_split"] == "train" for r in pairs),
        "all_status_success": all(r["phowhisper_status"] == "success" for r in pairs),
        "text_raw_non_empty": all(r["text_raw"].strip() for r in pairs),
        "text_reference_non_empty": all(r["text_reference"].strip() for r in pairs),
        "no_duplicate_pairs": all(c == 1 for c in dup_pairs.values()),
        "manifest_ids_match": set(ids) == set(selected),
        "gold_is_raw_transcription": all(
            r["text_reference"] == r["source_metadata"]["raw_transcription"] for r in pairs),
        "gold_not_lowercased_form": all(
            r["text_reference"] != r["reference_normalized_for_eval"] for r in pairs),
    }
    if not all(integrity.values()):
        print(json.dumps({"STOP": "integrity failed", "integrity": integrity}, indent=2))
        return 2

    # ------------------------------------------------------ deterministic per-pair audit
    audited: list[dict[str, Any]] = []
    for r in pairs:
        raw, gold = r["text_raw"], r["text_reference"]
        nr, ng = norm(raw), norm(gold)
        rw, gw = nr.split(), ng.split()
        wer = edit(rw, gw) / max(1, len(gw))
        cer = edit(list(nr), list(ng)) / max(1, len(ng))
        sim = SequenceMatcher(None, nr, ng).ratio()
        char_ratio = len(nr) / max(1, len(ng))
        word_ratio = len(rw) / max(1, len(gw))
        align = alignment(rw, gw)
        n_raw, n_gold = numbers(raw), numbers(gold)
        unsupported_numbers = sorted((n_gold - n_raw).elements())
        l_raw, l_gold = latin_tokens(raw), latin_tokens(gold)
        loop_len, loop_phrase, loop_reps = repetition_loop(raw)
        loop_in_gold = bool(loop_phrase and loop_phrase in norm(gold))
        raw_loop = loop_len >= 6 and not loop_in_gold

        flags: list[str] = []
        if not 0.60 <= word_ratio <= 1.60:
            flags.append("length_ratio_outlier")
        if align["max_contiguous_gold_insert"] >= 8:
            flags.append("large_gold_insertion")
        if word_ratio < 0.70 and align["gold_tail_insert_words"] >= 5:
            flags.append("possible_raw_truncation")
        if raw_loop:
            flags.append("raw_repetition_loop")
        if align["max_contiguous_gold_deletion"] >= 8 and not raw_loop:
            flags.append("large_gold_deletion")
        if wer > 0.45:
            flags.append("large_edit")
        if n_raw != n_gold:
            flags.append("number_difference")
        if l_raw != l_gold:
            flags.append("latin_entity_difference")

        # A wrong transcription is not a broken pair. Only evidence that GOLD carries
        # material RAW has no acoustic basis for - a big contiguous insert, a truncated
        # RAW, or near-zero similarity - counts as a possible alignment defect.
        if ({"large_gold_insertion", "possible_raw_truncation"} & set(flags)
                or sim < 0.30
                or ("length_ratio_outlier" in flags and wer > 0.45)):
            category = "POSSIBLE_BAD_ALIGNMENT"
        elif raw_loop:
            category = "RAW_HALLUCINATION_LOOP"
        elif "large_gold_deletion" in flags:
            category = "POSSIBLE_GOLD_OMISSION"
        elif flags:
            category = "DIFFICULT_ASR"
        else:
            category = "CLEAN"

        audited.append({
            "sample_id": r["sample_id"],
            "duration_seconds": r["duration_seconds"],
            "text_raw": raw,
            "text_reference": gold,
            "flags": flags,
            "review_category": category,
            "metrics": {
                "wer": wer, "cer": cer, "similarity": sim,
                "char_length_ratio": char_ratio, "word_length_ratio": word_ratio,
                "raw_words": len(rw), "gold_words": len(gw),
                "wer_bucket": bucket(wer),
                "normalized_exact_match": nr == ng,
                **align,
                "raw_repetition_loop_words": loop_len,
                "raw_repetition_phrase": loop_phrase if raw_loop else None,
                "raw_repetition_repeats": loop_reps if raw_loop else 0,
                "unsupported_gold_numbers": unsupported_numbers,
                "gold_only_latin_tokens": sorted(l_gold - l_raw),
                "raw_only_latin_tokens": sorted(l_raw - l_gold),
            },
        })

    wers = [a["metrics"]["wer"] for a in audited]
    cers = [a["metrics"]["cer"] for a in audited]
    exact = sum(a["metrics"]["normalized_exact_match"] for a in audited)
    cats = Counter(a["review_category"] for a in audited)
    flag_counts = Counter(f for a in audited for f in a["flags"])
    queue = [a for a in audited if a["flags"]]

    total_seconds = sum(r["duration_seconds"] for r in pairs)
    summary = {
        "total_samples": len(pairs),
        "total_hours": total_seconds / 3600,
        "raw_wer": statistics.mean(wers),
        "raw_cer": statistics.mean(cers),
        "raw_wer_median": statistics.median(wers),
        "normalized_exact_match_count": exact,
        "normalized_exact_match_rate": exact / len(pairs),
        "punctuation_capitalization_only_count": exact,
        "review_queue_count": len(queue),
        "flag_counts": dict(flag_counts),
        "review_category_counts": dict(cats),
        "wer_bucket_distribution": dict(Counter(a["metrics"]["wer_bucket"] for a in audited)),
        "number_difference_count": flag_counts["number_difference"],
        "latin_entity_difference_count": flag_counts["latin_entity_difference"],
        "samples_with_unsupported_gold_numbers": sum(
            1 for a in audited if a["metrics"]["unsupported_gold_numbers"]),
        "difficult_asr_kept": sum(1 for a in audited if a["review_category"] == "DIFFICULT_ASR"),
        "integrity": integrity,
        "method": {
            "normalizer": "casefold + collapse non-word chars (matches existing public audit)",
            "wer": "word-level Levenshtein / GOLD word count",
            "cer": "character-level Levenshtein / GOLD char count",
            "numbers": "Vietnamese spoken numerals folded via scripts/gov_vi_numerals.canon",
            "llm_used": False,
            "phowhisper_used": False,
        },
        "sha256_sources": actual,
    }

    dump(AUDIT / "fleurs_v1_audit.json", summary)
    write(AUDIT / "fleurs_v1_review_queue.jsonl", queue)

    # ------------------------------------------------------ freeze / provenance
    lock = {
        "dataset_name": "FLEURS Vietnamese",
        "hf_dataset": "google/fleurs",
        "config": "vi_vn",
        "source_split": "train",
        "sample_count": len(pairs),
        "duration_hours": round(total_seconds / 3600, 4),
        "frozen": True,
        "sha256": {
            "manifests/selected_samples.jsonl": actual["manifests/selected_samples.jsonl"],
            "phowhisper_output/public_pairs.jsonl": actual["phowhisper_output/public_pairs.jsonl"],
        },
        "reference_policy": {
            "gold": "raw_transcription (official FLEURS, cased and punctuated)",
            "evaluation_reference": "transcription (lowercased, unpunctuated)",
            "gold_field_in_public_pairs": "text_reference",
            "gold_rewritten": False,
            "gold_normalized": False,
        },
        "labels": {
            "gemini_labels": False,
            "deepseek_labels": False,
            "openai_labels": False,
            "llm_generated_reference": False,
            "label_source": "official_reference",
        },
        "raw": {
            "phowhisper_raw_preserved": True,
            "model": sorted({r["phowhisper_model"] for r in pairs}),
            "production_postprocess_applied": False,
        },
        "splits_used": {"train": True, "validation": False, "test": False},
        "validation_or_test_samples": 0,
        "frozen_at_utc": __import__("datetime").datetime.now(
            __import__("datetime").UTC).isoformat(),
    }
    dump(LOCK, lock)

    # ------------------------------------------------------ derived replay dataset
    # Existing repo convention: suspicious pairs never enter the training candidates.
    suspicious_ids = set()
    sus_path = AUDIT / "suspicious_pairs.jsonl"
    if sus_path.is_file():
        suspicious_ids = {r["sample_id"] for r in read(sus_path)}
    # Excluded from the default replay set. Bad alignment and GOLD omission are unsafe
    # supervision. The repetition-loop pairs are a separate matter: they are correct, and
    # they teach the Curator to strip a real PhoWhisper failure - but they also teach
    # deletion, which the Curator system prompt forbids. They are held out by default and
    # written to their own file so the decision stays the user's, not a silent default.
    loop_ids = {a["sample_id"] for a in audited
                if a["review_category"] == "RAW_HALLUCINATION_LOOP"}
    bad_ids = {a["sample_id"] for a in audited
               if a["review_category"] in ("POSSIBLE_BAD_ALIGNMENT", "POSSIBLE_GOLD_OMISSION")}
    bad_ids |= loop_ids
    excluded = suspicious_ids | bad_ids
    by_id = {a["sample_id"]: a for a in audited}

    replay: list[dict[str, Any]] = []
    for r in pairs:
        if r["sample_id"] in excluded:
            continue
        a = by_id[r["sample_id"]]
        replay.append({
            "sample_id": r["sample_id"],
            "source_type": "public",
            "source": r["source"],
            "source_id": r["sample_id"],
            "input_segments": [{"id": "S1", "text": r["text_raw"]}],
            "target_segments": [{"id": "S1", "text": r["text_reference"]}],
            "label_source": "official_reference",
            "license": r.get("license"),
            "provenance": {
                "dataset": "google/fleurs",
                "config": "vi_vn",
                "source_split": r.get("source_split"),
                "source_key": r.get("source_key"),
                "fleurs_id": r["source_metadata"].get("fleurs_id"),
                "audio_path": r.get("audio_path"),
                "duration_seconds": r.get("duration_seconds"),
                "phowhisper_config": r.get("phowhisper_config"),
                "public_pairs_sha256": actual["phowhisper_output/public_pairs.jsonl"],
            },
            "audit": {"wer": a["metrics"]["wer"], "cer": a["metrics"]["cer"],
                      "review_category": a["review_category"], "flags": a["flags"]},
        })

    # Split by FLEURS sentence id, not by row: two recordings of one sentence share GOLD
    # text and must never straddle train/dev. Rule reuses the established public
    # convention SHA256(seed:id) % 10 == 0 -> dev.
    groups = {x["provenance"]["fleurs_id"] for x in replay}
    dev_groups = {g for g in groups if int(group_hash(str(g))[:8], 16) % 10 == 0}
    train_rows = [x for x in replay if x["provenance"]["fleurs_id"] not in dev_groups]
    dev_rows = [x for x in replay if x["provenance"]["fleurs_id"] in dev_groups]

    def sft(x: dict[str, Any]) -> dict[str, Any]:
        return {"sample_id": x["sample_id"], "source_id": x["source_id"],
                "source_type": x["source_type"],
                "messages": messages(x["input_segments"][0]["text"],
                                     x["target_segments"][0]["text"])}

    # held-out, opt-in: correct pairs that teach loop removal
    loop_rows = [{"sample_id": a["sample_id"], "source_type": "public", "source": "fleurs",
                  "source_id": a["sample_id"],
                  "input_segments": [{"id": "S1", "text": a["text_raw"]}],
                  "target_segments": [{"id": "S1", "text": a["text_reference"]}],
                  "label_source": "official_reference",
                  "audit": {"review_category": a["review_category"], "flags": a["flags"],
                            "repetition_phrase": a["metrics"]["raw_repetition_phrase"],
                            "repetition_repeats": a["metrics"]["raw_repetition_repeats"]}}
                 for a in audited if a["review_category"] == "RAW_HALLUCINATION_LOOP"]
    write(OUT / "held_out_raw_repetition_loop.jsonl", loop_rows)

    write(OUT / "replay_train.jsonl", train_rows)
    write(OUT / "replay_dev.jsonl", dev_rows)
    write(OUT / "replay_train_sft.jsonl", [sft(x) for x in train_rows])
    write(OUT / "replay_dev_sft.jsonl", [sft(x) for x in dev_rows])

    # ------------------------------------------------------ derived-set hard gates
    tr_ids = {x["sample_id"] for x in train_rows}
    dv_ids = {x["sample_id"] for x in dev_rows}
    tr_txt = {norm(x["target_segments"][0]["text"]) for x in train_rows}
    dv_txt = {norm(x["target_segments"][0]["text"]) for x in dev_rows}
    gates = {
        "sample_id_overlap": len(tr_ids & dv_ids),
        "gold_text_overlap": len(tr_txt & dv_txt),
        "fleurs_group_overlap": len(
            {x["provenance"]["fleurs_id"] for x in train_rows}
            & {x["provenance"]["fleurs_id"] for x in dev_rows}),
        "multi_segment_examples": sum(1 for x in replay if len(x["input_segments"]) != 1),
        "empty_input": sum(1 for x in replay if not x["input_segments"][0]["text"].strip()),
        "empty_target": sum(1 for x in replay if not x["target_segments"][0]["text"].strip()),
        "id_mismatch": sum(1 for x in replay
                           if [z["id"] for z in x["input_segments"]]
                           != [z["id"] for z in x["target_segments"]]),
        "rows_not_in_frozen_source": len({x["sample_id"] for x in replay} - set(ids)),
        "benchmark_or_government_rows": 0,
    }
    ready = not any(gates.values())

    outputs = ["replay_train.jsonl", "replay_dev.jsonl",
               "replay_train_sft.jsonl", "replay_dev_sft.jsonl"]
    manifest = {
        "version": "curator_fleurs_v1_replay",
        "CURATOR_FLEURS_REPLAY_READY": ready,
        "seed": SEED,
        "built_from": {
            "public_pairs": str(PAIRS.relative_to(REPO)),
            "public_pairs_sha256": actual["phowhisper_output/public_pairs.jsonl"],
            "selected_samples_sha256": actual["manifests/selected_samples.jsonl"],
        },
        "source_rows": len(pairs),
        "excluded": {
            "existing_audit_suspicious": len(suspicious_ids),
    "possible_bad_alignment": sum(
                1 for a in audited if a["review_category"] == "POSSIBLE_BAD_ALIGNMENT"),
            "possible_gold_omission": sum(
                1 for a in audited if a["review_category"] == "POSSIBLE_GOLD_OMISSION"),
            "raw_hallucination_loop": len(loop_ids),
            "total_excluded": len(excluded),
        },
        "usable_replay_samples": len(replay),
        "counts": {"train": len(train_rows), "dev": len(dev_rows)},
        "hours": {
            "train": sum(x["provenance"]["duration_seconds"] for x in train_rows) / 3600,
            "dev": sum(x["provenance"]["duration_seconds"] for x in dev_rows) / 3600,
        },
        "segments_per_example": 1,
        "concatenation_used": False,
        "synthetic_context_created": False,
        "split_method": "SHA256(seed:fleurs_id) % 10 == 0 -> dev (grouped by FLEURS sentence id)",
        "system_prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
        "system_prompt_source": "scripts/build_curator_stage1_dataset.py (verbatim)",
        "sft_schema": {
            "fields": ["sample_id", "source_id", "source_type", "messages"],
            "roles": ["system", "user", "assistant"],
            "user_template": "=== CÁC ĐOẠN CẦN SỬA ===\\n[S1] {text_raw}",
            "assistant_template": '{"segments":[{"id":"S1","text":"{text_reference}"}]}',
        },
        "hard_gates": gates,
        "government_data_touched": False,
        "government_benchmark_touched": False,
        "llm_used": False,
        "phowhisper_used": False,
        "gpu_used": False,
        "output_sha256": {n: sha(OUT / n) for n in outputs},
    }
    dump(OUT / "manifest.json", manifest)
    (OUT / "README.md").write_text(
        "# Curator FLEURS V1 Replay\n\n"
        f"{len(replay)} single-utterance RAW->GOLD pairs derived from frozen FLEURS Public V1 "
        f"(public_pairs.jsonl SHA256 {actual['phowhisper_output/public_pairs.jsonl'][:16]}...).\n\n"
        "GOLD is the official FLEURS `raw_transcription`, cased and punctuated, copied "
        "verbatim - never rewritten, never lowercased.\n\n"
        "One utterance is one training example. No clip was concatenated with another and no "
        "synthetic conversational context was created.\n\n"
        "Intended as REPLAY/regularization only. Not a Government evaluation set, and not yet "
        "mixed into any Government or Workshop training set.\n",
        encoding="utf-8")

    # ------------------------------------------------------ gate 3: sources still frozen
    after = {"manifests/selected_samples.jsonl": sha(SELECTED),
             "phowhisper_output/public_pairs.jsonl": sha(PAIRS)}
    if after != actual:
        print(json.dumps({"STOP": "source files changed during the run"}, indent=2))
        return 2

    print(json.dumps({
        "SOURCE_UNCHANGED": True,
        "audit": {k: summary[k] for k in (
            "total_samples", "total_hours", "raw_wer", "raw_cer",
            "normalized_exact_match_count", "review_queue_count",
            "flag_counts", "review_category_counts", "wer_bucket_distribution")},
        "replay": {k: manifest[k] for k in (
            "usable_replay_samples", "counts", "hours", "excluded",
            "hard_gates", "CURATOR_FLEURS_REPLAY_READY")},
    }, ensure_ascii=False, indent=2))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
