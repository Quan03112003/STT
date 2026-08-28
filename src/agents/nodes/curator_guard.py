"""Deterministic acceptance gate for ANY Curator backend output.

Runs after the LLM/SLM, before `text_cleaned` is committed. Pure Python, no model call, no
GOLD: at inference time the only evidence available is the RAW input, so support is judged
against RAW alone. (The offline evaluator additionally credits human GOLD as support — that
is measurement, not a gate, and the two must not be confused.)

WHY THIS EXISTS BEYOND `guard_invented_terms`
The original guard caught exactly one failure class — invented Latin/technical tokens — and
reverted them span-by-span. Observed checkpoint-22 failures are wider than that: dropped
segments, content migrating between segment IDs, invented numbers and document codes, and
whole-clause insertion or deletion. Those are the failures that corrupt quotation, so they
are gated here.

TWO LEVELS, DELIBERATELY DIFFERENT CONSEQUENCES

  batch-level structure  — count / ids / order. A model that loses a segment has broken the
                           1-1 mapping the whole citation feature rests on; nothing in that
                           batch can be trusted, so EVERY routed segment falls back to RAW.

  segment-level content  — invented number, excessive insertion/deletion, boundary drift.
                           Local damage, so only that segment falls back to RAW.

Invented Latin terms keep the older, gentler treatment (revert just the offending span)
because that behaviour is proven in production and loses no correct fix elsewhere in the
sentence.

TIMESTAMPS are never an input or an output here: the guard only ever chooses between two
strings for one segment id, so `start_ms`/`end_ms` cannot be altered by construction.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field

from src.services.vi_numerals import BIG, DIG, TENS_UNIT, ZERO_FILL, canon, numeralize

# A number present in the candidate but in neither the RAW nor its numeral-folded form is
# invented. Folding is what makes "mười lăm" -> "15" a supported correction rather than a
# hallucination, so it must run on both sides.
_NUM = re.compile(r"\d+(?:\.\d+)?")
# "15/NQ-CP" and friends: an invented legal citation is the most damaging fabrication in the
# Government domain, and it never appears by accident.
_DOC_CODE = re.compile(r"\b\d+\s*/\s*[A-ZĐ][\w\-]*(?:\s*-\s*[A-ZĐ]+)?\b")

# Word-count ratio outside this band is a rewrite, not a repair. Tuned to be permissive:
# adding punctuation and splitting run-on words moves the count a little, never by half.
MIN_LENGTH_RATIO = 0.60
MAX_LENGTH_RATIO = 1.60
# A contiguous run this long is a sentence, not a word fix.
MAX_INSERT_RUN = 8
MAX_DELETE_RUN = 8
# Shorter than this, a shared run is ordinary Vietnamese phrasing, not migrated content.
DRIFT_RUN = 5


@dataclass(frozen=True)
class SegmentVerdict:
    """Outcome for ONE segment. `text` is what the caller must commit, always safe."""

    segment_id: str
    accepted: bool
    text: str
    reasons: tuple[str, ...] = ()
    reverted_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class BatchVerdict:
    structure_ok: bool
    reasons: tuple[str, ...] = ()
    segments: tuple[SegmentVerdict, ...] = field(default=())

    @property
    def accepted_ids(self) -> set[str]:
        return {s.segment_id for s in self.segments if s.accepted}


def _words(text: str) -> list[str]:
    return canon(text or "").split()


def _numbers(text: str) -> set[str]:
    return set(_NUM.findall(canon(text or "")))


def _surface(text: str) -> set[str]:
    return set(re.findall(r"\w+", unicodedata.normalize("NFC", text or "").casefold()))


def check_structure(raw_ids: list[str], candidate_ids: list[str]) -> tuple[bool, list[str]]:
    """Batch-level 1-1 mapping. `candidate_ids` must keep model order to catch reordering."""
    reasons: list[str] = []
    if len(candidate_ids) != len(raw_ids):
        reasons.append(f"segment_count {len(candidate_ids)} != {len(raw_ids)}")
    if sorted(candidate_ids) != sorted(raw_ids):
        missing = sorted(set(raw_ids) - set(candidate_ids))
        extra = sorted(set(candidate_ids) - set(raw_ids))
        reasons.append(f"segment_ids missing={missing} invented={extra}")
    elif candidate_ids != raw_ids:
        reasons.append("segment_order changed")
    return not reasons, reasons


def check_segment(raw: str, cleaned: str, allowed: set[str],
                  other_raw: str = "") -> SegmentVerdict:
    """Content safety for ONE segment. Returns the text that is safe to commit.

    `other_raw` is the concatenated RAW of the OTHER segments in the same batch — content
    that belongs to a neighbour appearing here is boundary drift, which is invisible when a
    segment is inspected alone.
    """
    from src.agents.nodes.curator import revert_suspicious_spans

    seg_id = ""  # filled by the batch wrapper
    reasons: list[str] = []

    # Invented Latin terms first: reverting the span may repair the text enough to pass the
    # remaining checks, which is the point - a good sentence should not be thrown away for
    # one bad token.
    text, invented = revert_suspicious_spans(raw, cleaned, allowed)

    rw, cw = _words(raw), _words(text)
    if not cw:
        reasons.append("empty_candidate")
    else:
        ratio = len(cw) / max(1, len(rw))
        if ratio < MIN_LENGTH_RATIO:
            reasons.append(f"excessive_deletion length_ratio={ratio:.2f}")
        elif ratio > MAX_LENGTH_RATIO:
            reasons.append(f"excessive_insertion length_ratio={ratio:.2f}")

        invented = _invented_numbers(rw_words=raw, cleaned=text)
        if invented:
            reasons.append(f"unsupported_number {sorted(invented)}")
        new_codes = set(_DOC_CODE.findall(text)) - set(_DOC_CODE.findall(raw))
        if new_codes:
            reasons.append(f"unsupported_document_code {sorted(new_codes)}")

        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            a=rw, b=cw, autojunk=False
        ).get_opcodes():
            if tag in ("insert", "replace") and (j2 - j1) >= MAX_INSERT_RUN:
                reasons.append(f"large_insertion_run {j2 - j1} words")
            if tag in ("delete", "replace") and (i2 - i1) >= MAX_DELETE_RUN:
                reasons.append(f"large_deletion_run {i2 - i1} words")

        if other_raw:
            own = set(rw)
            neighbour = _words(other_raw)
            for i in range(len(cw) - DRIFT_RUN + 1):
                run = cw[i : i + DRIFT_RUN]
                if any(w in own for w in run):
                    continue
                if _contains_run(neighbour, run):
                    reasons.append(f"segment_boundary_drift '{' '.join(run)}'")
                    break

    ok = not reasons
    return SegmentVerdict(
        segment_id=seg_id,
        accepted=ok,
        text=text if ok else raw,
        reasons=tuple(reasons),
        reverted_terms=tuple(invented),
    )


# Numeral words whose reading is genuinely ambiguous, so `vi_numerals` deliberately refuses to
# parse them ("năm" = 5 or "year", "tư" = 4 or a common word, "hăm" = twenty-something).
AMBIGUOUS_NUMERALS = {
    "năm", "tư", "mốt", "lăm", "nhăm", "hăm", "rưỡi", "phẩy", "chấm", "linh", "lẻ", "tá",
}
# Subset used for the segment-wide "cannot be proven" escape below. "tư", "tá", "linh" and
# "lẻ" are excluded because they are ordinary Vietnamese words far more often than numerals
# ("đầu tư", "linh hoạt"), and letting them disable the number check would silently switch
# it off on most Government text.
UNPROVABLE_NUMERALS = {"năm", "hăm", "mốt", "lăm", "nhăm", "rưỡi", "phẩy", "chấm"}
NUMERAL_WORDS = set(DIG) | set(TENS_UNIT) | set(BIG) | set(ZERO_FILL) | AMBIGUOUS_NUMERALS | {
    "mười", "mươi", "trăm",
}


def _invented_numbers(rw_words: str, cleaned: str) -> set[str]:
    """Digits in the candidate that the RAW cannot account for.

    Converting spoken numerals to digits is one of the Curator's JOBS, so a naive
    `numbers(clean) - numbers(raw)` flags the model's correct work as hallucination. Measured
    on the Government benchmark that naive rule rejected 8 of DeepSeek's edits - every one of
    which the human GOLD confirms - and cost 0.016 WER.

    `canon` folds what it can prove and leaves the rest in pieces, so the raw side of a
    correct conversion rarely equals the candidate outright:

        "một trăm năm mươi"      -> "100 50"   candidate 150  (sum)
        "sáu sáu"                -> "6 6"      candidate 66   (digit-by-digit reading)
        "hai ngàn hăm sáu"       -> unparsed   candidate 2026 (ambiguous, unprovable)

    A digit is therefore supported when it can be RECONSTRUCTED from the numbers actually
    spoken in the span it replaced, and invented only when it appears where no number was
    spoken at all - which is the observed failure mode ("năm 2023" appended to a sentence
    containing no date).

    The asymmetry with `vi_numerals` is deliberate. There an unprovable parse biases toward
    manual review; here it must bias toward ACCEPT, because this gate silently discards work
    and a false positive costs quality on every transcript that passes through.
    """
    raw_all = _numbers(rw_words)
    raw_surface = set(re.findall(r"\w+", unicodedata.normalize("NFC", rw_words).casefold()))
    a, b = canon(rw_words).split(), canon(cleaned).split()
    out: set[str] = set()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag not in ("insert", "replace"):
            continue
        new_here = {n for tok in b[j1:j2] for n in _NUM.findall(tok)} - raw_all
        if not new_here:
            continue
        span = a[i1:i2]
        nums = [tok for tok in span if _NUM.fullmatch(tok)]
        if not nums:
            # No number was spoken anywhere in the replaced span: pure invention.
            out |= new_here
            continue
        supported = set(nums)
        supported.add("".join(nums))                      # "6 6" -> 66
        vals = [int(x) for x in nums if x.isdigit()]
        for i in range(len(vals)):                        # "100 50" -> 150
            acc = 0
            for j in range(i, len(vals)):
                acc += vals[j]
                supported.add(str(acc))
        out |= {n for n in new_here if n not in supported}
    # An ambiguous numeral word anywhere in the segment means `canon` could not prove the
    # reading, so no digit derived from it can be called invented.
    if out and (UNPROVABLE_NUMERALS & raw_surface):
        return set()
    return out


def _contains_run(haystack: list[str], run: list[str]) -> bool:
    n = len(run)
    return any(haystack[i : i + n] == run for i in range(len(haystack) - n + 1))


def guard_batch(
    raw_by_id: dict[str, str],
    ordered_raw_ids: list[str],
    candidate_ordered: list[tuple[str, str]],
    allowed: set[str],
    *,
    target_ids: set[str] | None = None,
) -> BatchVerdict:
    """Full gate for one contextual batch.

    `candidate_ordered` is the model output in MODEL order, so reordering is detectable.
    `target_ids` restricts which segments may be committed at all — the router uses it so a
    high-confidence segment that merely provided context can never be rewritten. Segments
    outside it are reported as rejected with `not_routed`, never accepted.
    """
    ok, reasons = check_structure(ordered_raw_ids, [i for i, _ in candidate_ordered])
    eligible = set(raw_by_id) if target_ids is None else set(target_ids)

    verdicts: list[SegmentVerdict] = []
    cand = dict(candidate_ordered)
    for sid in ordered_raw_ids:
        raw = raw_by_id[sid]
        if sid not in eligible:
            verdicts.append(SegmentVerdict(sid, False, raw, ("not_routed",)))
            continue
        if not ok:
            verdicts.append(SegmentVerdict(sid, False, raw, ("batch_structure_invalid",)))
            continue
        if sid not in cand or not str(cand[sid]).strip():
            verdicts.append(SegmentVerdict(sid, False, raw, ("missing_candidate",)))
            continue
        other = " ".join(raw_by_id[o] for o in ordered_raw_ids if o != sid)
        v = check_segment(raw, cand[sid], allowed, other)
        verdicts.append(
            SegmentVerdict(sid, v.accepted, v.text, v.reasons, v.reverted_terms)
        )
    return BatchVerdict(ok, tuple(reasons), tuple(verdicts))
