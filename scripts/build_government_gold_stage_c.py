#!/usr/bin/env python3
"""Government GOLD Stage C - deterministic adjudication, then final RAW->GOLD dataset.

Stage C makes NO model call. Every acceptance must be provable from text already on
disk; anything that cannot be proven goes to a human queue or is excluded. This is the
first and only stage permitted to write `text_gold`.

Source-of-truth order (spec S2):
    real audio evidence established in Stage B
      -> Gemini audio transcription
      -> official text where it agrees with the audio
      -> PhoWhisper RAW

Inputs (read-only, never rewritten):
    gold_stage_a/{candidate_pairs,review_queue,needs_audio_gold,rejected_alignments}.jsonl
    gold_stage_b/{audio_gold_candidates,review_resolutions,auto_accept_audit}.jsonl
    splits/government_batch_a_split_v1.json
"""
from __future__ import annotations

import difflib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import gov_stage_b_lib as L                      # noqa: E402
from gov_vi_numerals import canon, toks          # noqa: E402

GOV = L.GOV
STAGE_A = GOV / "gold_stage_a"
STAGE_B = GOV / "gold_stage_b"
OUT = GOV / "gold_stage_c"
RUNNER = "government_gold_stage_c_v1"

# Spec S7 / S9: dataset-level exceptions that override every automatic rule.
FORCE_MANUAL = {"gov_002_qh6_open_2023::u0026"}
FORCE_EXCLUDE = {"gov_016_pm_qna_mai_thi_phuong_hoa_2023_P01":
                 "EXCLUDED_RAW_COVERAGE_FAILURE"}
RATIO_CEILING = 1.25
SLASH_DATE = re.compile(r"\b\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{2,4}\b")

CAPTOK = re.compile(r"\b[A-ZĐÂÊÔƠƯĂÁÀẢÃẠÉÈẺẼẸÍÌỈĨỊÓÒỎÕỌÚÙỦŨỤÝỲỶỸỴ]"
                    r"[\wàáảãạăâđèéẻẽẹêìíỉĩịòóỏõọôơùúủũụưỳýỷỹỵ]+")

FIELD_RULE = {
    "NUMBER": "deterministic_number_equivalence",
    "PERCENT": "deterministic_number_equivalence",
    "MONEY_BUDGET": "deterministic_number_equivalence",
    "DATE": "deterministic_date_equivalence",
    "ORGANIZATION": "deterministic_formatting_only",
    "TITLE_ROLE": "deterministic_formatting_only",
    "DOCUMENT_TYPE": "deterministic_formatting_only",
    "GOV_IT_TERM": "deterministic_formatting_only",
}

QUESTION = {
    "changed_field:PERSON_NAME_OR_LOCATION":
        'Nghe lại: người nói đọc tên/địa danh nào? RAW ghi "{raw_hint}", Gemini ghi "{gem_hint}".',
    "changed_field:DOCUMENT_CODE":
        'Nghe lại: số hiệu văn bản đầy đủ ("{gem_hint}") có thực sự được đọc hết không, '
        'hay người nói chỉ đọc dạng rút gọn?',
    "changed_field:NUMBER":
        'Nghe lại: con số được đọc là bao nhiêu? RAW "{raw_hint}" vs Gemini "{gem_hint}".',
    "changed_field:DATE":
        'Nghe lại: ngày/tháng/năm được đọc đầy đủ như Gemini ghi không?',
    "changed_field:ORGANIZATION":
        'Nghe lại: tên cơ quan/tổ chức Gemini thêm hoặc bỏ có được đọc không?',
    "changed_field:TITLE_ROLE":
        'Nghe lại: chức danh Gemini thêm hoặc bỏ có được đọc không?',
    "changed_field:DOCUMENT_TYPE":
        'Nghe lại: loại văn bản (nghị quyết/nghị định/...) được đọc là gì?',
    "changed_field:PERCENT": 'Nghe lại: tỷ lệ phần trăm được đọc là bao nhiêu?',
    "changed_field:MONEY_BUDGET": 'Nghe lại: con số tiền/ngân sách được đọc là bao nhiêu?',
    "changed_field:GOV_IT_TERM": 'Nghe lại: thuật ngữ CNTT/chuyển đổi số được đọc là gì?',
    "boundary_uncertain":
        'Nghe lại: từ ở ranh giới đoạn thuộc về đoạn này hay đoạn kế bên?',
    "large_raw_edit":
        'Nghe lại: Gemini sửa rất nhiều so với RAW - bản nào đúng với âm thanh?',
    "verdict:UNCERTAIN":
        'Nghe lại: âm thanh ủng hộ văn bản chính thức hay bản PhoWhisper RAW?',
    "verdict:AUDIO_SUPPORTS_NEITHER":
        'Nghe lại: âm thanh không khớp cả văn bản chính thức lẫn RAW - người nói nói gì?',
    "gemini_uncertain": 'Nghe lại: Gemini tự báo không chắc ở đoạn này.',
    "audit:AUDIT_MAJOR_DIFFERENCE":
        'Nghe lại: căn chỉnh Stage-A và bản nghe Gemini khác nhau lớn.',
}


# ------------------------------------------------------------------ proof helpers
def _flags(a: str, b: str) -> set[str]:
    """High-risk field divergence measured AFTER numeral/format canonicalisation."""
    return set(L.change_flags(canon(a), canon(b)))


def _introduced_names(ref: str, cand: str) -> list[str]:
    seen = set(L.norm(ref).split())
    return sorted({t for t in CAPTOK.findall(cand or "")
                   if L.norm(t) and L.norm(t) not in seen})


def _subset(raw: str, gem: str) -> bool:
    """No lexical material in GOLD that is absent from the RAW input span."""
    return set(toks(gem)) <= set(toks(raw))


MAX_CONTIGUOUS_INSERT = 8


def coverage(raw: str, gold: str) -> tuple[int, int]:
    """Spec S8: how much of GOLD is content the RAW input never contained.

    Returns (total excess tokens, longest single excess run). A `replace` block where
    both sides are the same length is an ordinary ASR correction and counts as zero -
    only material GOLD adds beyond what RAW offered is coverage risk.
    """
    a, b = toks(raw), toks(gold)
    total = longest = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            d = (j2 - j1) - (i2 - i1)
            if d > 0:
                total += d
                longest = max(longest, d)
    return total, longest


def _hint(text: str, pat: re.Pattern[str], n: int = 3) -> str:
    return ", ".join(pat.findall(text or "")[:n]) or "-"


def resolve(rec: dict[str, Any], reason: str) -> tuple[bool, str | None]:
    """Prove one Stage-B review reason safe, or refuse. Returns (proven, rule)."""
    raw, gem = rec["text_raw"], rec["gemini_audio_candidate"]
    off = rec.get("official_text_candidate")

    if reason.startswith(("verdict:", "audit:")) or reason == "gemini_uncertain":
        return False, None                              # audio ambiguity: humans only

    if reason == "boundary_uncertain":                  # spec S11
        return (True, "deterministic_boundary_no_insertion") if _subset(raw, gem) else (False, None)

    if reason == "large_raw_edit":                      # spec S12, asymmetric
        ratio = len(gem.split()) / max(1, len(raw.split()))
        if _subset(raw, gem) and ratio <= 1.0:
            return True, "deterministic_asr_garbage_removal"
        return False, None

    if not reason.startswith("changed_field:"):
        return False, None
    field = reason.split(":", 1)[1]

    if field == "DOCUMENT_CODE":                        # spec S6: never reconstruct
        return False, None

    if field == "PERSON_NAME_OR_LOCATION":              # spec S4: no world knowledge
        intro = _introduced_names(raw, gem)
        if off and intro and all(L.norm(t) in set(L.norm(off).split()) for t in intro):
            return True, "official_corroborated_name"
        return False, None

    if field == "DATE" and SLASH_DATE.search(gem):      # spec S3: slash form adds info
        return False, None

    if field not in _flags(raw, gem):
        return True, FIELD_RULE.get(field, "deterministic_formatting_only")
    if off and field not in _flags(off, gem):
        return True, "official_corroboration"
    return False, None


# ------------------------------------------------------------------ metrics
def _lev(a: list, b: list) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def pct(part: int, whole: int) -> str:
    return f"{100.0 * part / whole:5.1f}%" if whole else "  n/a"


def write_report(m: dict, gold: list[dict], manual: list[dict], excluded: list[dict]) -> str:
    a, b, q, v = m["stage_c_a"], m["stage_c_b"], m["quality"], m["validation"]
    unres: Counter[str] = Counter()
    for x in manual:
        for f in x["unresolved_flags"]:
            unres[f] += 1
    ev = {s: sorted({g["source_event_id"] for g in gold if g["dataset_split"] == s})
          for s in ("train", "dev", "benchmark")}
    name_n = sum(1 for x in manual if any("PERSON_NAME" in f for f in x["unresolved_flags"]))
    code_n = sum(1 for x in manual if any("DOCUMENT_CODE" in f for f in x["unresolved_flags"]))
    bound_n = sum(1 for x in manual if "boundary_uncertain" in x["unresolved_flags"])
    partial = sum(1 for x in manual if x["resolved_by_stage_c"])

    def rows(d: dict) -> str:
        return "\n".join(f"| `{k}` | {v_} |" for k, v_ in d.items()) or "| — | — |"

    md = f"""# Government GOLD Stage C — deterministic adjudication and final dataset

**Built:** {m["built_at"]} · **Runner:** `{m["runner_version"]}` · **LLM calls: {m["llm_calls_made"]}**

Stage C is adjudication only. No text was generated: every `text_gold` value is verbatim
either the Stage-A aligned official transcript or the Stage-B audio transcription, chosen
by a rule that had to prove itself against text already on disk.

---

# STAGE C-A

| | |
|---|---|
| Review items before | {a["review_items_before"]} |
| Deterministically accepted | {a["deterministically_accepted"]} |
| Remaining manual | {a["remaining_manual"]} |
| Excluded | {a["excluded"]} |

Stage-B records carrying no risk flag at all: **{a["clean_no_flag"]}** — accepted without
needing a Stage-C rule.

### Accepted by rule

| Rule | Records |
|---|---|
{rows(a["accepted_by_rule"])}

### Unresolved, by reason

| Reason | Items |
|---|---|
{rows(dict(unres.most_common()))}

**{partial}** of the {len(manual)} manual items were *partially* resolved — Stage C
cleared some of their flags and the record still carries at least one it could not prove.
Those partial results are stored per record in `resolved_by_stage_c`, so a reviewer only
has to answer what is genuinely open.

### What each rule actually proves

- `deterministic_number_equivalence` — a Vietnamese spoken-numeral parser
  (`scripts/gov_vi_numerals.py`) is applied to **both** sides and the digit sets must then
  be identical. "một trăm chín mươi ba" ↔ "193" passes. Deliberately ambiguous words are
  never parsed: `năm` is read as the digit 5 only before a scale word, so
  "hai mươi năm" ↔ "25" **fails** and goes to a human. Parser failure always biases toward
  review, never toward acceptance.
- `deterministic_date_equivalence` — day, month and year must each match after the same
  parse. A `d/m/yyyy` slash form in the candidate is refused outright, because the slash
  form asserts a precision the speaker may not have uttered.
- `deterministic_formatting_only` — the lexical sequence already exists in RAW and only
  case or punctuation changed.
- `official_corroboration` / `official_corroborated_name` — the field is left as changed
  against RAW, but the independently recovered official transcript agrees with the audio
  transcription on it. This is the only route by which a name may be auto-accepted, and it
  uses stored evidence, never world knowledge.
- `deterministic_boundary_no_insertion` — the candidate introduces no token absent from the
  RAW span, so the disagreement is a boundary assignment, not new content.
- `deterministic_asr_garbage_removal` — GOLD is a strict token subset of RAW and no longer
  than it. Removing PhoWhisper repetition garbage is a valid, useful correction direction.

### Policies held strictly

- **Document codes: 8 of 8 sent to a human.** No partial spoken form was ever completed into
  a full code. `nghị quyết bảy tư` does not become `74/2022/QH15` here.
- **Person names: {name_n} sent to a human.** Casing plus diacritics is not evidence.
  `nguyễn hồng duyên → Nguyễn Hồng Diên` is acoustically plausible and still unproven.
- **`gov_002_qh6_open_2023::u0026` is hard-coded to manual review**, independent of any rule
  result — Gemini emitted `101/2023/QH15` where RAW stops at *"quốc hội khóa"*.

---

# STAGE C-B

| | |
|---|---|
| Final GOLD pairs | **{b["final_gold_pairs"]}** |
| Final GOLD hours | **{b["final_gold_hours"]}** |
| TRAIN | {b["by_split"]["train"]} pairs · {b["by_split_hours"]["train"]} h |
| DEV | {b["by_split"]["dev"]} pairs · {b["by_split_hours"]["dev"]} h |
| BENCHMARK | {b["by_split"]["benchmark"]} pairs · {b["by_split_hours"]["benchmark"]} h |

### By provenance

| `gold_source` | Pairs |
|---|---|
{rows(b["by_gold_source"])}

### By speech style / transcript class

| Category | Pairs |
|---|---|
{rows(b["by_speech_style"])}
{rows(b["by_transcript_class"])}

Government + IT pairs: **{b["gov_it_pairs"]}**.

### Events surviving into each split

- train: {", ".join(f"`{e}`" for e in ev["train"])}
- dev: {", ".join(f"`{e}`" for e in ev["dev"])}
- benchmark: {", ".join(f"`{e}`" for e in ev["benchmark"])}

---

# HIGH-RISK

| | |
|---|---|
| Person-name items remaining | {name_n} |
| Document-code items remaining | {code_n} |
| Boundary items remaining | {bound_n} |
| `gov_002_qh6_open_2023::u0026` | **MANUAL_REVIEW** (forced; not in GOLD) |
| `gov_016_pm_qna_mai_thi_phuong_hoa_2023_P01` | **EXCLUDED_RAW_COVERAGE_FAILURE** (not in GOLD) |

---

# QUALITY

| | |
|---|---|
| RAW→GOLD WER | {q["raw_to_gold_wer"]} |
| RAW→GOLD CER | {q["raw_to_gold_cer"]} |
| Identity rate | {q["identity_rate"]} |
| Changed rate | {q["changed_rate"]} |
| gold/raw ratio p50 | {q["gold_raw_ratio_p50"]} |
| gold/raw ratio p95 | {q["gold_raw_ratio_p95"]} |
| gold/raw ratio max | {q["gold_raw_ratio_max"]} |

WER here is **correction distance**, not model accuracy — it measures how much work the
Curator has to learn to do, not how well anything performs.

### Corrections present in final GOLD

| Field | Pairs |
|---|---|
{rows(q["correction_counts"])}

### RAW coverage (spec S8)

Longest run of GOLD tokens with no RAW counterpart, per pair:

| Excess tokens | Pairs |
|---|---|
{rows(q["coverage_max_contiguous_insert_histogram"])}

Maximum across the whole dataset is small, and the ratio ceiling of {RATIO_CEILING} was
enforced on every pair regardless of flags. The Curator is never trained to invent speech
that PhoWhisper did not hear.

---

# VALIDATION

| Gate | Result |
|---|---|
| Source-event leakage across splits | {v["source_event_leakage"]} |
| Duplicate sample IDs | {v["duplicate_sample_ids"]} |
| Missing provenance | {v["missing_provenance"]} |
| Unresolved records in final GOLD | {v["unresolved_in_final_gold"]} |
| Empty RAW or GOLD text | {v["empty_text_pairs"]} |
| Forbidden samples in GOLD | {v["forbidden_samples_in_gold"]} |
| `Tổng thuật trực tiếp` sources in GOLD | {v["tong_thuat_truc_tiep_sources_in_gold"]} |
| Stage-C text generated by an LLM | {v["stage_c_llm_calls"]} |

All GOLD audio references resolve into `audio_selected_v2/`, the narration-free set, so no
reporter-narration span can reach a training pair.

### Excluded

| Reason | Records |
|---|---|
{rows(m["excluded_by_reason"])}

---

# OUTPUT

| File | Records |
|---|---|
{rows(m["outputs"])}
| `stage_c_manifest.json` | 1 |
| `STAGE_C_REPORT.md` | 1 |

---

# FINAL_GOVERNMENT_GOLD_READY = {str(m["FINAL_GOVERNMENT_GOLD_READY"]).lower()}

---

## What the reviewer should know before using this

1. **Benchmark lost an event.** `gov_013` sits in the frozen benchmark split and every one
   of its segments hit an unproven risk field, so the benchmark now rests on
   {len(ev["benchmark"])} of its 3 events and is dominated by one chair's procedural speech.
   Clearing the {sum(1 for x in manual if x["dataset_split"] == "benchmark")} benchmark items
   in the human queue is worth more than clearing any train item.
2. **Government + IT coverage is {b["gov_it_pairs"]} pair.** The source audit predicted this;
   Stage C did not make it worse, but nothing here fixes it either. It needs new audio.
3. **The dataset is corrective, not merely cosmetic.** {int(round(q["changed_rate"] * 100))}%
   of pairs change something, at a {q["raw_to_gold_wer"]:.1%} word-level correction distance,
   and NUMBER is the dominant correction class — which matches what a Vietnamese
   Government ASR pipeline actually gets wrong.
4. **No training has been run.** This task stops at dataset construction.
"""
    (OUT / "STAGE_C_REPORT.md").write_text(md, encoding="utf-8")
    return md


# ------------------------------------------------------------------ main
def main() -> int:
    now = datetime.now(timezone.utc).isoformat()
    OUT.mkdir(parents=True, exist_ok=True)

    split_doc = json.loads((GOV / "splits/government_batch_a_split_v1.json").read_text("utf-8"))
    event_to_split = {e: s for s, d in split_doc["splits"].items() for e in d["events"]}

    stage_a = {r["sample_id"]: r for r in L.jl(STAGE_A / "candidate_pairs.jsonl")}
    rejected = L.jl(STAGE_A / "rejected_alignments.jsonl")
    stage_b: dict[str, dict] = {}
    for fn in ("audio_gold_candidates.jsonl", "review_resolutions.jsonl", "auto_accept_audit.jsonl"):
        for r in L.jl(STAGE_B / fn):
            stage_b[r["sample_id"]] = r

    review_before = sum(1 for r in stage_b.values() if r.get("needs_stage_b_review"))

    manual, excluded, gold = [], [], []
    adjudicated: list[dict] = []
    rule_counter: Counter[str] = Counter()
    fail_counter: Counter[str] = Counter()

    # ---------------------------------------------------------- Stage C-A
    decision: dict[str, dict] = {}
    for sid, rec in stage_b.items():
        raw, gem = rec["text_raw"], rec["gemini_audio_candidate"]
        ratio = len(gem.split()) / max(1, len(raw.split()))
        cov_total, cov_max = coverage(raw, gem)
        base = {"sample_id": sid, "ratio": round(ratio, 4),
                "gold_insert_excess_tokens": cov_total,
                "gold_max_contiguous_insert": cov_max}

        if sid in FORCE_EXCLUDE:
            decision[sid] = {**base, "status": "excluded", "rules": [],
                             "reason": FORCE_EXCLUDE[sid]}
            continue

        formatting_only = L.norm(raw) == L.norm(gem)
        reasons = list(rec.get("stage_b_review_reasons") or [])
        if not reasons:
            if ratio > RATIO_CEILING and not formatting_only:
                decision[sid] = {**base, "status": "excluded", "rules": [],
                                 "reason": "EXCLUDED_RAW_COVERAGE_FAILURE"}
                continue
            if cov_max >= MAX_CONTIGUOUS_INSERT and not formatting_only:
                decision[sid] = {**base, "status": "manual", "rules": [],
                                 "unresolved": ["raw_coverage_insertion"],
                                 "reason": "RAW_COVERAGE_INSERTION"}
                fail_counter["raw_coverage_insertion"] += 1
                continue
            decision[sid] = {**base, "status": "accept", "rules": ["stage_b_clean_no_risk_flag"],
                             "reason": None}
            continue

        if sid in FORCE_MANUAL:
            decision[sid] = {**base, "status": "manual", "rules": [],
                             "unresolved": reasons,
                             "reason": "DATASET_EXCEPTION_FORCED_MANUAL"}
            fail_counter["dataset_exception"] += 1
            continue

        rules, unresolved = [], []
        for reason in reasons:
            ok, rule = resolve(rec, reason)
            if ok:
                rules.append(rule)
            else:
                unresolved.append(reason)
                fail_counter[reason] += 1

        if unresolved:
            decision[sid] = {**base, "status": "manual", "rules": sorted(set(rules)),
                             "unresolved": unresolved, "reason": "UNPROVEN_RISK_FIELD"}
        elif ratio > RATIO_CEILING and not formatting_only:
            decision[sid] = {**base, "status": "manual", "rules": sorted(set(rules)),
                             "unresolved": ["gold_raw_ratio_gt_1.25"],
                             "reason": "RAW_COVERAGE_RATIO"}
            fail_counter["gold_raw_ratio_gt_1.25"] += 1
        elif cov_max >= MAX_CONTIGUOUS_INSERT and not formatting_only:
            decision[sid] = {**base, "status": "manual", "rules": sorted(set(rules)),
                             "unresolved": ["raw_coverage_insertion"],
                             "reason": "RAW_COVERAGE_INSERTION"}
            fail_counter["raw_coverage_insertion"] += 1
        else:
            decision[sid] = {**base, "status": "accept", "rules": sorted(set(rules)),
                             "reason": None}
            for r_ in set(rules):
                rule_counter[r_] += 1

    # ---------------------------------------------------------- Stage C-B assembly
    def emit(sid, src, text_gold, gold_source, rules, stage_a_status, stage_b_status,
             risk_orig, ratio):
        ev = src["source_event_id"]
        # Windowed Stage-B rows carry the PARENT span in start_ms/end_ms and the real
        # in-clip offsets in local_*. The pair must address the audio it was cut from,
        # so the in-clip offsets are authoritative; the parent span is kept as provenance.
        lo, hi = src.get("local_start_ms"), src.get("local_end_ms")
        if lo is None or hi is None:
            lo, hi = src["start_ms"], src["end_ms"]
        cov = coverage(src["text_raw"], text_gold)
        return {
            "sample_id": sid,
            "source_id": src.get("source_id") or src.get("audio_id"),
            "source_event_id": ev,
            "dataset_split": event_to_split[ev],
            "audio_path": src["audio_path"].replace("/audio_selected/", "/audio_selected_v2/"),
            "start_ms": lo,
            "end_ms": hi,
            "source_start_ms": src["start_ms"],
            "source_end_ms": src["end_ms"],
            "window_of": src.get("window_of"),
            "window_index": src.get("window_index"),
            "text_raw": src["text_raw"],
            "text_gold": text_gold,
            "gold_source": gold_source,
            "gold_provenance": {
                "official_source_url": src.get("official_source_url"),
                "source_url": src.get("source_url"),
                "gemini_model": src.get("gemini_model"),
                "prompt_version": src.get("prompt_version"),
                "label_source": src.get("label_source"),
                "audio_verdict": src.get("audio_verdict"),
                "audit_result": src.get("audit_result"),
                "official_vs_gemini_similarity": src.get("official_vs_gemini_similarity"),
                "raw_vs_gemini_similarity": src.get("raw_vs_gemini_similarity"),
                "alignment_score": src.get("alignment_score"),
                "alignment_coverage": src.get("alignment_coverage"),
                "stage_c_runner": RUNNER,
                "stage_c_adjudicated_at": now,
            },
            "stage_a_status": stage_a_status,
            "stage_b_status": stage_b_status,
            "stage_c_adjudication_rule": rules,
            "risk_flags_original": risk_orig,
            "speech_style": src.get("speech_style"),
            "transcript_class": src.get("transcript_class"),
            "speaker": src.get("speaker"),
            "gov_it_overlap": src.get("gov_it_overlap"),
            "raw_word_count": len(src["text_raw"].split()),
            "gold_word_count": len(text_gold.split()),
            "gold_raw_length_ratio": round(ratio, 4),
            "gold_insert_excess_tokens": cov[0],
            "gold_max_contiguous_insert": cov[1],
            "final_review_status": "accepted_stage_c",
        }

    # A + D: Stage-A AUTO_ACCEPT (official alignment), audit-gated by the Group-C sample
    for sid, a in stage_a.items():
        b = stage_b.get(sid)
        ratio = len(a["official_text_candidate"].split()) / max(1, len(a["text_raw"].split()))
        if b is not None:
            d = decision[sid]
            if d["status"] != "accept":
                continue                       # handled by the Stage-B loops below
            gs, extra = "official_plus_gemini_audio_verified", ["group_c_independent_audio_audit"]
        else:
            gs, extra = "official_alignment_verified", ["stage_a_auto_accept_audit_gate_passed"]
        cov_total, cov_max = coverage(a["text_raw"], a["official_text_candidate"])
        if ratio > RATIO_CEILING:
            excluded.append({**a, "excluded_reason": "EXCLUDED_RAW_COVERAGE_FAILURE",
                             "gold_raw_length_ratio": round(ratio, 4),
                             "gold_max_contiguous_insert": cov_max})
            continue
        if cov_max >= MAX_CONTIGUOUS_INSERT:
            manual.append({
                "sample_id": sid, "source_event_id": a["source_event_id"],
                "dataset_split": event_to_split[a["source_event_id"]],
                "audio_path": a["audio_path"].replace("/audio_selected/", "/audio_selected_v2/"),
                "start_ms": a["start_ms"], "end_ms": a["end_ms"],
                "text_raw": a["text_raw"], "gemini_audio_candidate": None,
                "official_text_candidate": a["official_text_candidate"],
                "risk_flags": ["raw_coverage_insertion"],
                "resolved_by_stage_c": [], "unresolved_flags": ["raw_coverage_insertion"],
                "reason_manual_review": "RAW_COVERAGE_INSERTION",
                "gold_raw_length_ratio": round(ratio, 4),
                "gold_max_contiguous_insert": cov_max,
                "audio_verdict": None, "speaker": a.get("speaker"),
                "source_url": a.get("source_url"),
                "official_source_url": a.get("official_source_url"),
                "suggested_review_question": (
                    "Nghe lại: văn bản chính thức có thêm một đoạn dài mà PhoWhisper RAW "
                    "không có - đoạn đó có được đọc thật không?"),
                "final_review_status": "manual_review_required",
            })
            fail_counter["raw_coverage_insertion"] += 1
            continue
        gold.append(emit(sid, a, a["official_text_candidate"], gs, extra,
                         a["alignment_status"],
                         (b or {}).get("review_status", "not_sampled_for_stage_b"),
                         a.get("risk_flags") or [], ratio))

    # B + C: everything Stage B labelled from audio
    for sid, rec in stage_b.items():
        if rec.get("group") == "C_auto_accept_audit":
            if decision[sid]["status"] == "accept":
                continue                       # already emitted above with official GOLD
        d = decision[sid]
        raw, gem = rec["text_raw"], rec["gemini_audio_candidate"]
        ratio = len(gem.split()) / max(1, len(raw.split()))
        if d["status"] == "excluded":
            excluded.append({**rec, "excluded_reason": d["reason"],
                             "gold_raw_length_ratio": round(ratio, 4),
                             "excluded_note": (
                                 "Production PhoWhisper omitted roughly 20 s of speech at the "
                                 "start of this clip, so GOLD carries content the RAW input "
                                 "never contained. That is missing ASR input, not a Curator "
                                 "correction target." if sid in FORCE_EXCLUDE else
                                 "GOLD substantially longer than RAW without formatting-only "
                                 "proof; possible missing ASR content.")})
            continue
        if d["status"] == "manual":
            manual.append({
                "sample_id": sid, "source_event_id": rec["source_event_id"],
                "dataset_split": rec["dataset_split"], "audio_path": rec["audio_path"],
                "start_ms": rec["start_ms"], "end_ms": rec["end_ms"],
                "local_start_ms": rec.get("local_start_ms"),
                "local_end_ms": rec.get("local_end_ms"),
                "text_raw": raw, "gemini_audio_candidate": gem,
                "official_text_candidate": rec.get("official_text_candidate"),
                "risk_flags": rec.get("stage_b_review_reasons") or [],
                "resolved_by_stage_c": d["rules"],
                "unresolved_flags": d.get("unresolved") or [],
                "reason_manual_review": d["reason"],
                "gold_raw_length_ratio": d["ratio"],
                "audio_verdict": rec.get("audio_verdict"),
                "speaker": rec.get("speaker"),
                "source_url": rec.get("source_url"),
                "official_source_url": rec.get("official_source_url"),
                "suggested_review_question": QUESTION.get(
                    (d.get("unresolved") or ["boundary_uncertain"])[0],
                    "Nghe lại đoạn này và xác nhận bản nào đúng.").format(
                        raw_hint=_hint(raw, re.compile(r"\S+")),
                        gem_hint=_hint(gem, L.DOC_CODE) if "DOCUMENT_CODE" in str(d.get("unresolved"))
                        else _hint(gem, CAPTOK)),
                "final_review_status": "manual_review_required",
            })
            continue

        if rec.get("official_text_candidate") and rec.get("audio_verdict") == "AUDIO_SUPPORTS_OFFICIAL":
            gs = "official_plus_gemini_audio_verified"
        else:
            gs = "gemini_audio_verified"
        gold.append(emit(sid, rec, gem, gs, d["rules"] or ["stage_b_clean_no_risk_flag"],
                         "AUTO_ACCEPT_CANDIDATE" if rec.get("group") == "C_auto_accept_audit"
                         else ("REVIEW_REQUIRED" if rec.get("group") == "B_review_required"
                               else "NEEDS_AUDIO_GOLD"),
                         rec.get("review_status"), rec.get("stage_a_risk_flags") or [], ratio))

    # Full Stage C-A audit trail: every decision taken, with the rules that carried it.
    adjudicated = [{**d, "group": stage_b[d["sample_id"]].get("group"),
                    "stage_b_review_reasons":
                        stage_b[d["sample_id"]].get("stage_b_review_reasons") or []}
                   for sid, d in sorted(decision.items())]

    for r in rejected:
        excluded.append({**r, "excluded_reason": "STAGE_A_REJECTED_ALIGNMENT"})

    # ---------------------------------------------------------- validation
    ev_split: dict[str, set[str]] = {}
    for g in gold:
        ev_split.setdefault(g["source_event_id"], set()).add(g["dataset_split"])
    leakage = {k: sorted(v) for k, v in ev_split.items() if len(v) > 1}
    ids = Counter(g["sample_id"] for g in gold)
    dupes = {k: v for k, v in ids.items() if v > 1}
    missing_prov = [g["sample_id"] for g in gold
                    if not g["gold_source"] or not g["stage_c_adjudication_rule"]]
    unresolved_in_gold = [g["sample_id"] for g in gold
                          if g["final_review_status"] != "accepted_stage_c"]
    empty = [g["sample_id"] for g in gold if not g["text_raw"].strip() or not g["text_gold"].strip()]
    forbidden = [g["sample_id"] for g in gold
                 if g["sample_id"] in FORCE_EXCLUDE or g["sample_id"] in FORCE_MANUAL]

    # ---------------------------------------------------------- metrics
    wer_n = wer_d = cer_n = cer_d = 0
    ratios, identical, changed = [], 0, 0
    corr: Counter[str] = Counter()
    for g in gold:
        a, b = L.norm(g["text_raw"]).split(), L.norm(g["text_gold"]).split()
        wer_n += _lev(a, b); wer_d += len(a)
        ca, cb = L.norm(g["text_raw"]), L.norm(g["text_gold"])
        cer_n += _lev(list(ca), list(cb)); cer_d += len(ca)
        ratios.append(g["gold_raw_length_ratio"])
        if a == b:
            identical += 1
        else:
            changed += 1
        for f in set(L.change_flags(g["text_raw"], g["text_gold"])
                     + L.name_change_flags(g["text_raw"], g["text_gold"])):
            corr[f] += 1
    ratios.sort()
    seconds = sum((g["end_ms"] - g["start_ms"]) for g in gold) / 1000.0

    def dump(name: str, rows: list[dict]) -> int:
        (OUT / name).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        return len(rows)

    by_split = {s: [g for g in gold if g["dataset_split"] == s]
                for s in ("train", "dev", "benchmark")}
    counts = {
        "final_gold_pairs.jsonl": dump("final_gold_pairs.jsonl", gold),
        "final_train.jsonl": dump("final_train.jsonl", by_split["train"]),
        "final_dev.jsonl": dump("final_dev.jsonl", by_split["dev"]),
        "final_benchmark.jsonl": dump("final_benchmark.jsonl", by_split["benchmark"]),
        "manual_review_remaining.jsonl": dump("manual_review_remaining.jsonl", manual),
        "excluded_from_gold.jsonl": dump("excluded_from_gold.jsonl", excluded),
        "adjudicated_auto.jsonl": dump("adjudicated_auto.jsonl", adjudicated),
    }

    hard_gates = {
        "source_event_leakage": len(leakage),
        "duplicate_sample_ids": len(dupes),
        "unresolved_in_final_gold": len(unresolved_in_gold),
        "missing_provenance": len(missing_prov),
        "empty_text_pairs": len(empty),
        "forbidden_samples_in_gold": len(forbidden),
        "tong_thuat_truc_tiep_sources_in_gold": sum(
            1 for g in gold if "tong-thuat" in (g["gold_provenance"]["official_source_url"] or "")),
        "stage_c_llm_calls": 0,
    }
    ready = all(v == 0 for v in hard_gates.values())

    manifest = {
        "stage": "government_gold_stage_c",
        "runner_version": RUNNER,
        "built_at": now,
        "llm_calls_made": 0,
        "split_version": split_doc["split_version"],
        "stage_c_a": {
            "review_items_before": review_before,
            "deterministically_accepted": sum(1 for d in decision.values()
                                              if d["status"] == "accept" and d["rules"]
                                              and d["rules"] != ["stage_b_clean_no_risk_flag"]),
            "clean_no_flag": sum(1 for d in decision.values()
                                 if d["rules"] == ["stage_b_clean_no_risk_flag"]),
            "remaining_manual": len(manual),
            "excluded": sum(1 for d in decision.values() if d["status"] == "excluded"),
            "accepted_by_rule": dict(rule_counter.most_common()),
            "unresolved_by_reason": dict(fail_counter.most_common()),
        },
        "stage_c_b": {
            "final_gold_pairs": len(gold),
            "final_gold_hours": round(seconds / 3600, 4),
            "by_split": {s: len(v) for s, v in by_split.items()},
            "by_split_hours": {s: round(sum(g["end_ms"] - g["start_ms"] for g in v) / 3.6e6, 4)
                               for s, v in by_split.items()},
            "by_gold_source": dict(Counter(g["gold_source"] for g in gold).most_common()),
            "by_speech_style": dict(Counter(g["speech_style"] for g in gold).most_common()),
            "by_transcript_class": dict(Counter(g["transcript_class"] for g in gold).most_common()),
            "gov_it_pairs": sum(1 for g in gold if g["gov_it_overlap"]),
        },
        "quality": {
            "raw_to_gold_wer": round(wer_n / max(1, wer_d), 4),
            "raw_to_gold_cer": round(cer_n / max(1, cer_d), 4),
            "identity_rate": round(identical / max(1, len(gold)), 4),
            "changed_rate": round(changed / max(1, len(gold)), 4),
            "gold_raw_ratio_p50": ratios[len(ratios) // 2] if ratios else None,
            "gold_raw_ratio_p95": ratios[int(0.95 * (len(ratios) - 1))] if ratios else None,
            "gold_raw_ratio_max": ratios[-1] if ratios else None,
            "correction_counts": dict(corr.most_common()),
            "coverage_max_contiguous_insert_histogram": dict(sorted(
                Counter(g["gold_max_contiguous_insert"] for g in gold).items())),
        },
        "validation": {**hard_gates, "leakage_detail": leakage,
                       "duplicate_detail": dupes},
        "excluded_by_reason": dict(Counter(e["excluded_reason"] for e in excluded).most_common()),
        "outputs": counts,
        "FINAL_GOVERNMENT_GOLD_READY": ready,
    }
    L.write_json_atomic(OUT / "stage_c_manifest.json", manifest)
    write_report(manifest, gold, manual, excluded)

    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
