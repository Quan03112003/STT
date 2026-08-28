#!/usr/bin/env python3
"""Risk Assessor Dataset V1 — label Workshop segments with 5 risk labels via DeepSeek.

WHAT THIS IS FOR
----------------
The future Risk Assessor is a small Qwen that NEVER rewrites a transcript. Its only job is
to answer, per segment: "is it worth paying the DeepSeek Curator for this one?". This script
builds its training data. It does NOT fine-tune anything.

GOLD SOURCE — READ THIS BEFORE CHANGING THE PATHS
-------------------------------------------------
`data/workshop_gemini/` is NOT usable as Gold any more. 606 of its 731 `gemini_cleaned`
values were overwritten by a Deepgram `nova-3` run (an English ASR) which produced text
WORSE than PhoWhisper RAW — "ase" -> "asent" instead of "agent", "con tex" -> "contact"
instead of "context", punctuation and capitalisation stripped. `workshop_openai_v1/` is the
repair of exactly that damage: it replaced all 606 Deepgram records with OpenAI
`gpt-audio-1.5` audio labels (583) plus a Gemini fallback (23), and kept the 125 genuine
earlier Gemini records. `workshop_final_v1/gold_segments.jsonl` is the audited subset of
that repaired set and is verified here to still match it byte-for-byte.

So the audio-verified teacher used here is `teacher_cleaned`, not `gemini_cleaned`.

TIERS
-----
gold        527  audited, promoted, safe to train on
unverified  204  198 manual-review + 6 hard-rejected. Their teacher text exists but failed
                 the conservative audit, so every label from them is forced to REVIEW and
                 they are kept OUT of the accepted pool rather than passed off as clean.

NEED_CURATOR
------------
Not "RAW != Gold". The question is economic: does calling the CURRENT DeepSeek Curator beat
keeping RAW? Where the objective evidence (RAW-vs-Gold WER against DeepSeek-vs-Gold WER) is
unambiguous it decides the label, because a measurement beats an opinion; elsewhere the LLM
decides and a contradiction between the two sends the record to the review queue.

    python scripts/build_risk_assessor_dataset_v1.py --dry-run
    python scripts/build_risk_assessor_dataset_v1.py --smoke
    python scripts/build_risk_assessor_dataset_v1.py           # full, resumes by default
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from pydantic import BaseModel, Field  # noqa: E402

import router_eval_core as EV  # noqa: E402  (frozen evaluator, same one the benchmarks use)

DATA = ROOT / "Finetune/curator_finetune/data"
TEACHER_DIR = DATA / "workshop_openai_v1"
FINAL_V1 = DATA / "workshop_final_v1"
OUT = DATA / "risk_assessor_v1"
CACHE = OUT / "cache/deepseek_labels.jsonl"

RISK = Literal["LOW", "MEDIUM", "HIGH"]

# Deepgram is a signal that `workshop_gemini/` leaked in. Nothing from that run may be used.
FORBIDDEN_TEACHER_PROVIDERS = {"deepgram"}


class RiskLabel(BaseModel):
    """One segment's risk classification. No transcript text may be returned."""

    asr_risk: RISK = Field(description="LOW/MEDIUM/HIGH")
    technical_risk: RISK = Field(description="LOW/MEDIUM/HIGH")
    number_risk: RISK = Field(description="LOW/MEDIUM/HIGH")
    abnormal_risk: RISK = Field(description="LOW/MEDIUM/HIGH")
    need_curator: Literal["YES", "NO"] = Field(description="YES or NO")
    reasons: list[str] = Field(default_factory=list, description="short English justifications")


PROMPT = """You are labeling training data for a Vietnamese ASR Risk Assessor.

The future Risk Assessor does NOT correct transcripts.
Its only job is to estimate whether a PhoWhisper transcript segment should be
sent to a stronger DeepSeek Curator.

You are given:
- PhoWhisper RAW transcript
- an audio-verified GOLD transcript (a model listened to the real audio)
- the existing DeepSeek Curator output when available
- neighboring transcript context
- ASR confidence when available

Classify:

ASR_RISK: LOW / MEDIUM / HIGH
TECHNICAL_RISK: LOW / MEDIUM / HIGH
NUMBER_RISK: LOW / MEDIUM / HIGH
ABNORMAL_RISK: LOW / MEDIUM / HIGH
NEED_CURATOR: YES / NO

Definitions:

ASR_RISK:
Likelihood RAW contains recognition errors relative to what was actually spoken.
A spoken number written out in words is NOT an ASR error: PhoWhisper heard it correctly and
merely did not normalise it. "hai phay nam ngay" -> "2,5 ngay" is ASR_RISK LOW, NUMBER_RISK HIGH.

TECHNICAL_RISK:
Risk involving technical terminology, English terms pronounced in Vietnamese,
acronyms, framework/model/product/code terminology or likely phonetic
technical-term corruption. The term does NOT have to appear in any glossary; judge from
context. "di po loi" -> "deploy" and "ase" -> "agent" are both HIGH.

NUMBER_RISK:
Risk involving numbers, decimals, dates, time, percentages, money, versions,
model numbers or spoken-number normalization.

ABNORMAL_RISK:
RAW contains suspicious ASR patterns such as nonsensical fragments, phonetic
foreign fragments, junk, malformed sequences or abnormal language mixtures.
Natural hesitation, filler words and honest repetition are NOT abnormal: the Curator must
preserve spoken content faithfully, so do not mark ordinary spontaneous speech HIGH.

NEED_CURATOR:
Whether sending this segment to the current DeepSeek Curator is expected to
produce meaningful production value compared with keeping RAW. Answer NO when RAW is
already good enough, when the difference is cosmetic, or when the Curator would risk more
than it gains.

The GOLD was produced using the real audio and is the strongest available reference.

Do NOT rewrite the transcript.
Do NOT invent corrections.
Only classify risk.

=== PROJECT GLOSSARY ===
{glossary}

=== SEGMENT {segment_id} ===
CONFIDENCE: {confidence}
PREVIOUS RAW: {prev_raw}
NEXT RAW: {next_raw}
EXISTING REVIEW FLAGS: {flags}

PHOWHISPER RAW:
{raw}

AUDIO-VERIFIED GOLD:
{gold}

DEEPSEEK CURATOR OUTPUT:
{deepseek}
"""


# ---------------------------------------------------------------------------
# objective cross-check — a measurement, not an opinion
# ---------------------------------------------------------------------------

# Below this, RAW and GOLD differ only in ways the evaluator itself calls noise.
RAW_ALREADY_GOOD = 0.02
# A gain this large is a real production win, not a rounding artefact.
STRONG_GAIN = 0.05
# DeepSeek has to be worse by more than measurement noise before we call it harmful.
CLEARLY_WORSE = 0.02
# Unnormalised character gain that counts as real punctuation/capitalisation work.
PUNCT_GAIN = 0.02


def _cer_unnorm(ref: str, hyp: str) -> float:
    """Character distance WITHOUT normalisation, so punctuation and casing are visible.

    `EV.rate` casefolds and strips punctuation, which is the right thing for comparing with
    the frozen Curator benchmarks but makes the Curator's single most common contribution
    invisible: a segment where DeepSeek only added sentence boundaries scores a gain of
    EXACTLY 0.0. Without this second measure the labeler would keep concluding "DeepSeek did
    not improve" about segments DeepSeek genuinely improved.
    """
    return EV.distance(list(ref), list(hyp)) / max(1, len(ref))


def evidence(raw: str, gold: str, deepseek: str | None) -> dict[str, Any]:
    """Compare RAW-vs-GOLD against DEEPSEEK-vs-GOLD, on both the frozen normalised
    evaluator and an unnormalised character measure.

    The normalised numbers stay comparable with every Curator benchmark already run in this
    repo; the unnormalised ones exist purely so punctuation work is not scored as nothing.
    """
    raw_wer = EV.rate([gold], [raw])
    raw_cer_u = _cer_unnorm(gold, raw)
    out: dict[str, Any] = {
        "raw_gold_wer": round(raw_wer, 6),
        "raw_gold_cer": round(EV.rate([gold], [raw], chars=True), 6),
        "raw_gold_cer_unnorm": round(raw_cer_u, 6),
        "deepseek_gold_wer": None,
        "deepseek_gold_cer_unnorm": None,
        "curator_gain_wer": None,
        "curator_gain_cer_unnorm": None,
        "deepseek_identical_to_raw": None,
        "verdict": None,
        "authoritative": False,
    }
    if not deepseek:
        out["verdict"] = "NO_DEEPSEEK_OUTPUT"
        return out

    ds_wer = EV.rate([gold], [deepseek])
    ds_cer_u = _cer_unnorm(gold, deepseek)
    gain = raw_wer - ds_wer
    gain_u = raw_cer_u - ds_cer_u
    out["deepseek_gold_wer"] = round(ds_wer, 6)
    out["deepseek_gold_cer_unnorm"] = round(ds_cer_u, 6)
    out["curator_gain_wer"] = round(gain, 6)
    out["curator_gain_cer_unnorm"] = round(gain_u, 6)
    out["deepseek_identical_to_raw"] = deepseek.strip() == raw.strip()

    if gain < -CLEARLY_WORSE:
        # Section 10 of the spec: the Curator actively damaged this segment's content.
        # Whether or not RAW still needs work, routing it to THIS Curator is not the answer.
        out["verdict"] = "DEEPSEEK_WORSE"
        out["authoritative"] = True
    elif gain >= STRONG_GAIN:
        out["verdict"] = "DEEPSEEK_CLEARLY_BETTER"
        out["authoritative"] = True
    elif raw_wer <= RAW_ALREADY_GOOD and gain < RAW_ALREADY_GOOD and gain_u < PUNCT_GAIN:
        # RAW already matches Gold in content AND DeepSeek is not adding readable structure.
        out["verdict"] = "RAW_ALREADY_GOOD"
        out["authoritative"] = True
    else:
        out["verdict"] = "AMBIGUOUS"
    return out


def reconcile(llm_need: str, ev: dict[str, Any]) -> tuple[str, str, list[str], list[str]]:
    """Return (need_curator, source, review_reasons, info_notes).

    Only `review_reasons` force a record into the review queue. `info_notes` describe the
    record without disqualifying it.
    """
    v, notes, info = ev["verdict"], [], []
    if v == "DEEPSEEK_WORSE":
        if ev["raw_gold_wer"] > 0.10:
            notes.append("deepseek_worse_but_raw_still_bad")
        if llm_need == "YES":
            notes.append("llm_said_yes_but_deepseek_measured_worse")
        return "NO", "objective:DEEPSEEK_WORSE", notes, info
    if v == "DEEPSEEK_CLEARLY_BETTER":
        if llm_need == "NO":
            notes.append("llm_said_no_but_deepseek_measured_clearly_better")
        return "YES", "objective:DEEPSEEK_CLEARLY_BETTER", notes, info
    if v == "RAW_ALREADY_GOOD":
        if llm_need == "YES":
            notes.append("llm_said_yes_but_raw_already_matches_gold")
        return "NO", "objective:RAW_ALREADY_GOOD", notes, info
    if v == "NO_DEEPSEEK_OUTPUT":
        notes.append("no_deepseek_output_to_cross_check")
        return llm_need, "llm_only", notes, info
    # AMBIGUOUS: the measurement genuinely does not settle it, so the teacher decides.
    gain, gain_u = ev["curator_gain_wer"], ev["curator_gain_cer_unnorm"]
    if llm_need == "YES" and gain is not None and gain <= 0:
        # Only a contradiction if DeepSeek delivered nothing on EITHER measure. A segment
        # where DeepSeek merely added punctuation scores gain == 0.0 on the normalised
        # evaluator while doing exactly the job the Curator exists for.
        if gain_u is not None and gain_u <= 0:
            notes.append("llm_said_yes_but_deepseek_did_not_improve")
        elif ev["raw_gold_wer"] > 0.05:
            # DeepSeek punctuated it but left the content errors Gold shows are still there.
            # Informational, NOT a contradiction: partial value is still value, and this is
            # one of the most common real classes in the data. Forcing it to REVIEW would
            # delete "Curator helps a bit but not enough" from the training signal entirely.
            info.append("deepseek_only_punctuated_content_errors_remain")
    if llm_need == "NO" and gain is not None and gain >= 0.03:
        notes.append("llm_said_no_but_deepseek_improved")
    return llm_need, "llm_with_ambiguous_evidence", notes, info


# ---------------------------------------------------------------------------
# data loading
# ---------------------------------------------------------------------------


def _jsonl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_segments() -> list[dict[str, Any]]:
    jobs: dict[str, list[dict[str, Any]]] = {}
    for p in sorted(TEACHER_DIR.glob("*.json")):
        if p.name == "manifest.json":
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        jobs[d["audio_job_id"]] = sorted(d["segments"], key=lambda s: (s["start_ms"], s["segment_id"]))

    tier: dict[tuple[str, str], str] = {}
    for name, t in (("gold_segments", "gold"), ("manual_review_remaining", "unverified"),
                    ("rejected_segments", "unverified")):
        for r in _jsonl(FINAL_V1 / f"{name}.jsonl"):
            tier[(r["audio_job_id"], r["segment_id"])] = t

    # The audited Gold must still be the same text the teacher directory holds today,
    # otherwise gold_segments.jsonl is stale and every label below would be built on it.
    gold_rows = _jsonl(FINAL_V1 / "gold_segments.jsonl")
    live = {(j, s["segment_id"]): s for j, segs in jobs.items() for s in segs}
    for g in gold_rows:
        cur = live.get((g["audio_job_id"], g["segment_id"]))
        if cur is None or cur["teacher_cleaned"] != g["teacher_cleaned"] or cur["text_raw"] != g["text_raw"]:
            raise SystemExit(f"STOP: gold_segments.jsonl no longer matches {TEACHER_DIR.name} "
                             f"at {g['audio_job_id']}/{g['segment_id']}")

    out: list[dict[str, Any]] = []
    for job_id, segs in sorted(jobs.items()):
        for i, s in enumerate(segs):
            prov = s.get("teacher_provider")
            if prov in FORBIDDEN_TEACHER_PROVIDERS:
                raise SystemExit(f"STOP: Deepgram teacher text reached {job_id}/{s['segment_id']}")
            if s.get("teacher_status") != "success" or not s.get("teacher_cleaned"):
                continue
            out.append({
                "audio_job_id": job_id,
                "segment_id": s["segment_id"],
                "segment_db_id": s.get("segment_db_id"),
                "source": "workshop",
                "start_ms": s["start_ms"],
                "end_ms": s["end_ms"],
                "speaker_label": s.get("speaker_label"),
                "confidence": s.get("confidence"),
                "text_raw": s["text_raw"],
                "gold_text": s["teacher_cleaned"],
                "deepseek_cleaned": s.get("deepseek_cleaned") or None,
                "gold_tier": tier.get((job_id, s["segment_id"]), "unverified"),
                "gold_teacher_provider": prov,
                "gold_teacher_model": s.get("teacher_model"),
                "gold_teacher_uncertain": bool(s.get("teacher_uncertain")),
                "existing_review_flags": s.get("review_flags") or [],
                "prev_raw": segs[i - 1]["text_raw"] if i else "",
                "next_raw": segs[i + 1]["text_raw"] if i + 1 < len(segs) else "",
            })
    return out


def build_prompt(rec: dict[str, Any], glossary: str) -> str:
    return PROMPT.format(
        glossary=glossary,
        segment_id=rec["segment_id"],
        confidence="unavailable" if rec["confidence"] is None else f"{rec['confidence']:.4f}",
        prev_raw=rec["prev_raw"] or "(none)",
        next_raw=rec["next_raw"] or "(none)",
        flags=", ".join(rec["existing_review_flags"]) or "(none)",
        raw=rec["text_raw"],
        gold=rec["gold_text"],
        deepseek=rec["deepseek_cleaned"] or "(not available)",
    )


# ---------------------------------------------------------------------------
# smoke sampling — must cover every phenomenon the labeler has to get right
# ---------------------------------------------------------------------------


def smoke_sample(recs: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    gold = [r for r in recs if r["gold_tier"] == "gold"]
    picked: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def take(pred, k):
        for r in gold:
            key = (r["audio_job_id"], r["segment_id"])
            if key in seen or not pred(r):
                continue
            seen.add(key)
            picked.append(r)
            k -= 1
            if k == 0:
                return

    take(lambda r: EV.norm_text(r["text_raw"]) == EV.norm_text(r["gold_text"]), 5)   # RAW correct
    take(lambda r: "technical_term_changed" in r["existing_review_flags"], 5)         # technical
    take(lambda r: "number_changed" in r["existing_review_flags"]
         or r["existing_review_flags"] and "number" in " ".join(r["existing_review_flags"]), 5)
    take(lambda r: EV.rate([r["gold_text"]], [r["text_raw"]]) > 0.30, 5)              # abnormal/broken
    take(lambda r: r["confidence"] is not None and r["confidence"] < 0.4, 5)          # low confidence
    take(lambda r: r["confidence"] is not None and r["confidence"] > 0.9
         and EV.norm_text(r["text_raw"]) != EV.norm_text(r["gold_text"]), 5)          # high conf, wrong
    take(lambda r: True, max(0, n - len(picked)))
    return picked[:n]


# ---------------------------------------------------------------------------
# labeling
# ---------------------------------------------------------------------------


async def label_all(recs: list[dict[str, Any]], *, force: bool, dry_run: bool,
                    concurrency: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from src.agents.nodes.curator import _glossary_block
    from src.config import get_settings

    settings = get_settings()
    glossary = _glossary_block().strip() or "(none)"

    cache: dict[str, dict[str, Any]] = {}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    if CACHE.is_file() and not force:
        for r in _jsonl(CACHE):
            cache[r["prompt_sha256"]] = r

    prompts = [build_prompt(r, glossary) for r in recs]
    hashes = [hashlib.sha256((settings.model_name + "\n" + p).encode()).hexdigest() for p in prompts]

    if dry_run:
        misses = sum(1 for h in hashes if h not in cache)
        return [], {"planned": len(recs), "cache_hits": len(recs) - misses, "would_call": misses}

    llm = None
    sem = asyncio.Semaphore(concurrency)
    stats = {"api_calls": 0, "cache_hits": 0, "failed": 0}
    lock = asyncio.Lock()
    fh = CACHE.open("a", encoding="utf-8")

    async def one(rec: dict[str, Any], prompt: str, h: str) -> dict[str, Any] | None:
        nonlocal llm
        hit = cache.get(h)
        if hit is not None:
            stats["cache_hits"] += 1
            return hit
        async with sem:
            t = time.perf_counter()
            try:
                res: RiskLabel | None = await llm.ainvoke(prompt)
            except Exception as exc:  # network / rate limit / parse
                print(f"  FAIL {rec['segment_id']}: {type(exc).__name__}", flush=True)
                stats["failed"] += 1
                return None
            if res is None:
                print(f"  FAIL {rec['segment_id']}: model returned no tool call", flush=True)
                stats["failed"] += 1
                return None
            row = {
                "prompt_sha256": h,
                "audio_job_id": rec["audio_job_id"],
                "segment_id": rec["segment_id"],
                "labels": res.model_dump(),
                "latency_ms": int((time.perf_counter() - t) * 1000),
                "model": settings.model_name,
                "temperature": 0.0,
                "requested_at": datetime.now(timezone.utc).isoformat(),
            }
            async with lock:
                fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
                fh.flush()
                cache[h] = row
                stats["api_calls"] += 1
                if stats["api_calls"] % 25 == 0:
                    print(f"  ... {stats['api_calls']} API calls", flush=True)
            return row

    todo = [(r, p, h) for r, p, h in zip(recs, prompts, hashes) if h not in cache]
    if todo:
        from src.services.llm import get_structured_llm
        llm = get_structured_llm(RiskLabel, temperature=0.0)
    print(f"  {len(recs) - len(todo)} cached, {len(todo)} to call", flush=True)

    results = await asyncio.gather(*(one(r, p, h) for r, p, h in zip(recs, prompts, hashes)))
    fh.close()
    return list(results), stats


def assemble(recs: list[dict[str, Any]], raws: list[dict[str, Any] | None]) -> list[dict[str, Any]]:
    out = []
    for rec, raw in zip(recs, raws):
        if raw is None:
            continue
        lab = dict(raw["labels"])
        reasons = [str(x) for x in (lab.pop("reasons", None) or [])]
        ev = evidence(rec["text_raw"], rec["gold_text"], rec["deepseek_cleaned"])
        need, source, notes, info = reconcile(lab["need_curator"], ev)

        status_reasons = list(notes)
        if rec["gold_tier"] != "gold":
            status_reasons.append("gold_not_audit_verified")
        if rec["gold_teacher_uncertain"]:
            status_reasons.append("teacher_marked_uncertain")
        status = "REVIEW" if status_reasons else "ACCEPTED"

        out.append({
            "audio_job_id": rec["audio_job_id"],
            "segment_id": rec["segment_id"],
            "segment_db_id": rec["segment_db_id"],
            "source": rec["source"],
            "start_ms": rec["start_ms"],
            "end_ms": rec["end_ms"],
            "speaker_label": rec["speaker_label"],
            "text_raw": rec["text_raw"],
            "gold_text": rec["gold_text"],
            "deepseek_cleaned": rec["deepseek_cleaned"],
            "confidence": rec["confidence"],
            "prev_raw": rec["prev_raw"],
            "next_raw": rec["next_raw"],
            "labels": {**{k: lab[k] for k in
                          ("asr_risk", "technical_risk", "number_risk", "abnormal_risk")},
                       "need_curator": need},
            "need_curator_llm": lab["need_curator"],
            "need_curator_source": source,
            "reasons": reasons,
            "objective_evidence": ev,
            "gold_tier": rec["gold_tier"],
            "gold_teacher_provider": rec["gold_teacher_provider"],
            "gold_teacher_model": rec["gold_teacher_model"],
            "existing_review_flags": rec["existing_review_flags"],
            "label_teacher": raw["model"],
            "label_status": status,
            "label_status_reasons": status_reasons,
            "label_notes": info,
        })
    return out


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def dist(key, pool):
        return dict(Counter(r["labels"][key] for r in pool))
    acc = [r for r in rows if r["label_status"] == "ACCEPTED"]
    return {
        "total": len(rows),
        "accepted": len(acc),
        "review": len(rows) - len(acc),
        "by_tier": dict(Counter(r["gold_tier"] for r in rows)),
        "all": {k: dist(k, rows) for k in
                ("asr_risk", "technical_risk", "number_risk", "abnormal_risk", "need_curator")},
        "accepted_only": {k: dist(k, acc) for k in
                          ("asr_risk", "technical_risk", "number_risk", "abnormal_risk",
                           "need_curator")},
        "need_curator_source": dict(Counter(r["need_curator_source"] for r in rows)),
        "llm_vs_final_need_curator_disagreements":
            sum(1 for r in rows if r["need_curator_llm"] != r["labels"]["need_curator"]),
        "review_reasons": dict(Counter(x for r in rows for x in r["label_status_reasons"])),
        "info_notes": dict(Counter(x for r in rows for x in r["label_notes"])),
        "per_job": {j: len(v) for j, v in sorted(
            defaultdict(list, {j: [r for r in rows if r["audio_job_id"] == j]
                               for j in {x["audio_job_id"] for x in rows}}).items())},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--smoke", action="store_true", help="label a stratified 30-segment sample")
    ap.add_argument("--max-segments", type=int, default=None)
    ap.add_argument("--resume", action="store_true", default=True)
    ap.add_argument("--force", action="store_true", help="ignore cache and re-call every segment")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--gold-only", action="store_true", help="skip the 204 unverified segments")
    a = ap.parse_args()

    recs = load_segments()
    if a.gold_only:
        recs = [r for r in recs if r["gold_tier"] == "gold"]
    if a.smoke:
        recs = smoke_sample(recs, a.max_segments or 30)
    elif a.max_segments:
        recs = recs[: a.max_segments]

    print(f"Risk Assessor V1 — {len(recs)} segments "
          f"({sum(r['gold_tier'] == 'gold' for r in recs)} gold, "
          f"{sum(r['gold_tier'] != 'gold' for r in recs)} unverified)")

    raws, stats = asyncio.run(label_all(recs, force=a.force, dry_run=a.dry_run,
                                        concurrency=a.concurrency))
    if a.dry_run:
        print(json.dumps(stats, indent=2))
        return 0

    rows = assemble(recs, raws)
    OUT.mkdir(parents=True, exist_ok=True)
    tag = "_smoke" if a.smoke else ""
    (OUT / f"risk_labels{tag}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                for r in rows if r["label_status"] == "ACCEPTED"), encoding="utf-8")
    (OUT / f"review_queue{tag}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                for r in rows if r["label_status"] == "REVIEW"), encoding="utf-8")

    summary = summarise(rows)
    print(json.dumps({**summary, "api": stats}, ensure_ascii=False, indent=2))
    (OUT / f"summary{tag}.json").write_text(
        json.dumps({**summary, "api": stats}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if stats.get("failed", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
