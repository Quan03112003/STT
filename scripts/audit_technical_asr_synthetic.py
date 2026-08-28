#!/usr/bin/env python3
"""Rule-audit technical_asr_synthetic_v1 before it is allowed near the Risk Assessor.

WHY THIS EXISTS
---------------
The number corpus taught us that a synthetic generator fails silently: it emits
well-formed JSON with confident labels while the *text* is impossible. There the
defects were semantic (blind template x value pairing) and self-invalidating
(corruption injected inside the very span the label describes). The same audit is
owed to this corpus before 3,000 records outvote 731 real ones 4:1.

The checks below reject only what is mechanically indefensible as ASR output.
A phonetic corruption may be wild -- real PhoWhisper hallucinates -- but it may not
be a *string mutation*, because no acoustic model doubles the final grapheme of a
correctly spelled English word it has already recognised.

Rejects are quarantined to rejected.jsonl with a reason code, never deleted.
"""
from __future__ import annotations

import argparse, json, re, sys, unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from technical_term_roles import compatible  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "Finetune/curator_finetune/data"
SRC = DATA / "technical_asr_synthetic_v1"
EXPECT_SHA = "7d6db3b14fc1af60bca1f91fe1a05c645e5c67310674a5c1b8fbd0f7c2b5a7f5"


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def fold(s: str) -> str:
    """Diacritic-free lowercase, spaces removed -- for shape comparisons only."""
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.replace("đ", "d")  # NFD does not decompose Vietnamese d-stroke
    return re.sub(r"[^a-z0-9]", "", s)


def norm_words(s: str) -> list[str]:
    s = nfc(s).lower()
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    return s.split()


# Real Gold keeps what was spoken. Measured on the 731 workshop segments: 155 pairs share
# their leading filler, 1 differs, 0 drop it. A synthetic pair that deletes or swaps the
# filler is therefore not imitating this pipeline's Gold -- and it smuggles a second
# correction signal into needs_correction that has nothing to do with the technical term.
FILLER = {"ừ", "à", "ờ", "ok", "okê", "thì", "ê", "ah", "uh", "dạ", "vâng", "ậm", "ừm"}


def strip_leading_filler(ws: list[str]) -> list[str]:
    i = 0
    while i < len(ws) and ws[i] in FILLER:
        i += 1
    return ws[i:]


def has_token(hay: str, needle: str) -> bool:
    """Token-level containment. Substring matching is wrong here: 'securityy'
    contains 'security', which would falsely prove the correct term survived."""
    h, n = norm_words(hay), norm_words(needle)
    if not n:
        return False
    return any(h[i:i + len(n)] == n for i in range(len(h) - len(n) + 1))


def one_char_doubled(gold: str, corr: str) -> bool:
    """corr is gold with exactly one character duplicated in place."""
    g, c = fold(gold), fold(corr)
    if len(c) != len(g) + 1:
        return False
    return any(c == g[:i] + g[i] + g[i:] for i in range(len(g)))


# Hand-adjudicated: no phonetic path from the term to the corruption, and the corruption
# is a fluent unrelated Vietnamese phrase rather than a mishearing.
HALLUCINATED_PAIRS = {("reference", "vai vô dư luận")}

VN_SUFFIX = ("ờ",)  # 'ờ'


def intact_word_plus_vn_char(gold: str, corr: str) -> bool:
    """Full correct English spelling with one Vietnamese vowel glued on the end.

    'dockerờ', 'actorờ', 'java scriptờ'. If the recogniser had already produced the
    correct English spelling it would have stopped there; this is a suffix mutation
    applied to the answer, not a mishearing of the audio. A space-separated syllable
    ('classi fai ờ') is a genuine phonetic spelling and is NOT flagged.
    """
    c = nfc(corr)
    if not c.endswith(VN_SUFFIX) or c.endswith(" " + VN_SUFFIX[0]):
        return False
    return fold(c[:-1]) == fold(gold)


def similarity(gold: str, corr: str) -> float:
    return SequenceMatcher(None, fold(gold), fold(corr)).ratio()


WARN_ONLY = {"filler_altered_between_raw_and_gold"}


def audit(rows: list[dict], sim_floor: float) -> tuple[list[dict], list[dict], Counter, Counter]:
    kept, rejected = [], []
    stats = Counter()
    warn_stats = Counter()
    seen: dict[tuple[str, str], str] = {}

    for r in rows:
        reasons: list[str] = []
        raw, gold = nfc(r["text_raw"]), nfc(r["gold_text"])
        term = r.get("technical_term_gold")
        corr = r.get("synthetic_corruption")
        nc = r["labels"]["needs_correction"]
        positive = r["corruption_type"] == "phonetic_technical_term"

        # --- structural invariants -------------------------------------------------
        key = (raw, gold)
        if key in seen:
            reasons.append("duplicate_pair")
        else:
            seen[key] = r["sample_id"]

        if positive:
            if nc != "YES":
                reasons.append("positive_labeled_no")
            if raw == gold:
                reasons.append("positive_raw_equals_gold")
            if not corr:
                reasons.append("missing_corruption")
            elif corr.lower() not in raw.lower():
                reasons.append("corruption_absent_from_raw")
            if term and term.lower() not in gold.lower():
                reasons.append("gold_term_absent_from_gold")
            # The correct term must not survive in RAW, or the label has no referent.
            if term and corr and has_token(raw, term) and not has_token(corr, term):
                reasons.append("gold_term_still_in_raw")
            # A case-only "corruption" is invisible to the normalised metric that defines
            # needs_correction, so labelling it YES teaches a correction that is not one.
            if term and corr and norm_words(corr) == norm_words(term):
                reasons.append("corruption_is_case_only")

            # --- naturalness -------------------------------------------------------
            if corr and term:
                if one_char_doubled(term, corr):
                    reasons.append("unnatural_doubled_grapheme")
                if intact_word_plus_vn_char(term, corr):
                    reasons.append("unnatural_vn_suffix_on_intact_word")
                # NOTE: a character-similarity floor was tried here and removed. It fires
                # on Vietnamese acronym spell-outs -- "SDK"->"ét đi cây", "CSS"->"si ét ét",
                # "LLM"->"eo eo em" -- which share no characters with the acronym yet are
                # exactly what PhoWhisper emits. 14 of the 15 pairs it caught were good.
                # This repo's own V1 notes record "ase"->"agent" as a real observed error,
                # so wild-looking corruptions are not evidence of a bad generator.
                if (term, corr) in HALLUCINATED_PAIRS:
                    reasons.append("no_phonetic_relation")
        else:
            if nc != "NO":
                reasons.append("negative_labeled_yes")
            if raw != gold:
                reasons.append("negative_raw_differs_from_gold")
            if corr is not None:
                reasons.append("negative_has_corruption")

        # --- attributability: RAW/GOLD may differ only where the term was ----------
        if positive and corr and term:
            repaired = norm_words(re.sub(re.escape(corr), term, raw, flags=re.IGNORECASE))
            target = norm_words(gold)
            if repaired != target:
                if strip_leading_filler(repaired) == strip_leading_filler(target):
                    reasons.append("filler_altered_between_raw_and_gold")
                else:
                    reasons.append("diff_not_attributable_to_term")

        # --- semantic plausibility of the template x term pairing --------------------
        if term:
            tpl = re.sub(re.escape(term), "{T}", gold, flags=re.IGNORECASE)
            tpl = " ".join(strip_leading_filler(tpl.strip().lower().rstrip(".").split()))
            if compatible(tpl, term) is False:
                reasons.append("implausible_template_term_pairing")

        # --- length sanity ---------------------------------------------------------
        wr, wg = len(norm_words(raw)), len(norm_words(gold))
        if wg and not (0.5 <= wr / wg <= 2.0):
            reasons.append("length_ratio_out_of_bounds")

        # WARN, not reject: gold_text never enters build_prompt(), so a raw/gold filler
        # mismatch is unlearnable, and the YES label still stands on the corrupted term.
        warns = [x for x in reasons if x in WARN_ONLY]
        reasons = [x for x in reasons if x not in WARN_ONLY]
        for x in reasons:
            stats[x] += 1
        for x in warns:
            warn_stats[x] += 1
        if reasons:
            rejected.append({**r, "reject_reasons": reasons, "warnings": warns})
        else:
            kept.append({**r, "warnings": warns} if warns else r)
    return kept, rejected, stats, warn_stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim-floor", type=float, default=0.34)
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--out", default=str(SRC))
    a = ap.parse_args()

    src = SRC / "technical_asr_synthetic_v1.jsonl"
    import hashlib
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    if sha != EXPECT_SHA:
        print(f"REFUSING: sha256 {sha} != expected {EXPECT_SHA}", file=sys.stderr)
        return 2
    rows = [json.loads(l) for l in src.open()]
    print(f"sha256 verified; {len(rows)} records\n")

    # Distribution first -- the threshold must come from the data, not from taste.
    sims = sorted(
        similarity(r["technical_term_gold"], r["synthetic_corruption"])
        for r in rows
        if r["corruption_type"] == "phonetic_technical_term" and r["synthetic_corruption"]
    )
    def pc(p): return sims[int(p / 100 * (len(sims) - 1))]
    print("gold~corruption similarity percentiles")
    for p in (1, 2, 5, 10, 25, 50, 75, 90):
        print(f"  p{p:<3} {pc(p):.4f}")
    print()

    kept, rejected, stats, warn_stats = audit(rows, a.sim_floor)
    print(f"kept     {len(kept):5d}  ({len(kept)/len(rows):.1%})")
    print(f"rejected {len(rejected):5d}  ({len(rejected)/len(rows):.1%})\n")
    print("reject reasons (a record may trip several)")
    for k, v in stats.most_common():
        print(f"  {v:5d}  {k}")
    print("\nwarnings (kept, tagged)")
    for k, v in warn_stats.most_common():
        print(f"  {v:5d}  {k}")

    print("\ncomposition after audit")
    print("  ", dict(Counter(r["corruption_type"] for r in kept)))
    print("  needs_correction", dict(Counter(r["labels"]["needs_correction"] for r in kept)))

    # asr_risk vs technical_risk independence
    same = sum(1 for r in rows if r["labels"]["asr_risk"] == r["labels"]["technical_risk"])
    print(f"\nasr_risk == technical_risk on {same}/{len(rows)} rows ({same/len(rows):.1%})")

    if not a.report_only:
        out = Path(a.out)
        (out / "audited_kept.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in kept), encoding="utf-8")
        (out / "rejected.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rejected), encoding="utf-8")
        print(f"\nwrote {out/'audited_kept.jsonl'} and {out/'rejected.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
