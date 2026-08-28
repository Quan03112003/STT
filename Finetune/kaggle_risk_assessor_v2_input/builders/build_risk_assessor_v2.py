#!/usr/bin/env python3
"""Risk Assessor V2 — split `need_curator` away from `asr_risk`, add `needs_correction`.

WHY V2 EXISTS
-------------
V1 produced a label shortcut: asr_risk LOW -> need_curator NO (268/286), asr_risk HIGH ->
YES (286/288). A model trained on that would learn "predict ASR risk, copy it into the
routing decision" and never learn the routing question at all. The cause was metric
blindness: V1 decided routing from one normalised WER gain, and `router_eval_core.norm_text`
strips punctuation, so 527 of 720 DeepSeek outputs scored a gain of EXACTLY 0.0. Only 62 of
those actually gained nothing — 476 were punctuation-only work scored as worthless.

V2 answers two independent questions:

  needs_correction  Does RAW need fixing at all?   RAW vs GOLD only. DeepSeek is not consulted.
  need_curator      Is calling THIS DeepSeek Curator better than keeping RAW?
                    RAW vs GOLD vs DEEPSEEK, on content AND structure.

THRESHOLDS ARE READ OFF THE DATA, NOT INVENTED
----------------------------------------------
Every constant below is justified by `scripts/audit_risk_metric_distribution.py` over all
731 Workshop segments. Re-run it to re-derive them.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from pydantic import BaseModel, Field  # noqa: E402

from risk_metrics import compare  # noqa: E402

DATA = ROOT / "Finetune/curator_finetune/data"
V1 = DATA / "risk_assessor_v1"
OUT = DATA / "risk_assessor_v2"
CACHE = OUT / "cache/deepseek_arbitration.jsonl"

# --------------------------------------------------------------------------- thresholds
# needs_correction. 189/731 segments have normalised WER exactly 0 -> RAW and GOLD contain
# the same words, so by the task's own definition nothing needs correcting. Above 0.10
# (p75 of the distribution is 0.1514) more than a tenth of the words differ, which is past
# any plausible filler-word disagreement. The 261 segments in between are genuinely
# undecidable from a number and are the reason the arbitration step exists.
NC_NO_MAX = 0.0
NC_YES_MIN = 0.10

# need_curator.
# p90 of deepseek_gain_wer is 0.0213, so a content gain of 0.03 is an outlier-grade fix.
CUR_BETTER_WER = 0.03
# Only 9 segments fall below -0.02; these are real content damage, not measurement noise.
CUR_WORSE_WER = -0.02
# p75 of punctuation_gain is 0.558, so 0.55 means "top-quartile structural improvement".
CUR_PUNCT_STRONG = 0.55
# At or below this the structure work is indistinguishable from noise.
CUR_PUNCT_NONE = 0.05
# Below this DeepSeek dropped RAW content rather than rewriting it.
CUR_PRESERVE_MIN = 0.90

RISK = Literal["LOW", "MEDIUM", "HIGH"]


class Arbitration(BaseModel):
    """The two targets only. The four risk labels are carried over from V1 unchanged."""

    needs_correction: Literal["YES", "NO"] = Field(
        description="Does the PhoWhisper RAW text need correcting compared with GOLD?")
    need_curator: Literal["YES", "NO"] = Field(
        description="Is calling the current DeepSeek Curator better than keeping RAW?")
    benefit_is_ambiguous: bool = Field(
        default=False,
        description="True if the benefit of calling DeepSeek is genuinely too unclear to call.")
    reasons: list[str] = Field(default_factory=list, description="short English justifications")


PROMPT = """You are arbitrating two labels for a Vietnamese ASR Risk Assessor training set.

The Risk Assessor never rewrites transcripts. It only decides whether a PhoWhisper segment
should be routed to a stronger DeepSeek Curator.

Objective metrics have already decided the easy cases. This segment reached you because the
metrics are ambiguous. Decide the two labels below.

LABEL 1 — needs_correction (YES/NO)
Does the RAW text need correcting compared with GOLD? Judge RAW against GOLD ONLY.
Ignore the DeepSeek output completely for this label.
- YES if RAW has a wrong technical term, a wrong number, a wrong name, or any difference
  that changes meaning or readability in a way that matters.
- NO if RAW and GOLD say the same thing and only differ by filler words, hesitation,
  a dropped "cái"/"là"/"thì", or punctuation.

LABEL 2 — need_curator (YES/NO)
With the CURRENT DeepSeek Curator, is calling DeepSeek actually better than keeping RAW?
Judge by comparing RAW-vs-GOLD against DEEPSEEK-vs-GOLD.
- YES if DeepSeek moves the text meaningfully closer to GOLD, in content OR in sentence
  structure (punctuation and capitalisation are real production value, not cosmetics).
- NO if RAW is already good enough, if DeepSeek changes nothing worth paying for, or if
  DeepSeek makes it worse.
- These two labels are INDEPENDENT. A segment can need correction while this particular
  Curator fails to deliver it: that is needs_correction YES with need_curator NO.
- Do NOT infer need_curator from how bad the ASR is. Judge only what DeepSeek delivered.

Set benefit_is_ambiguous = true if you genuinely cannot tell whether calling DeepSeek pays off.

=== OBJECTIVE METRICS (lower WER/CER is closer to GOLD; similarity is 0..1) ===
RAW      -> GOLD : WER {rw:.4f}  CER {rc:.4f}  similarity {rs:.4f}  punctuation-match {rp:.4f}
DEEPSEEK -> GOLD : WER {dw}  CER {dc}  similarity {ds}  punctuation-match {dp}
DeepSeek gains   : WER {gw}  CER {gc}  similarity {gs}  punctuation {gp}
DeepSeek kept {cp} of RAW's content words.

Note: the WER/CER above are computed after casefolding and stripping punctuation, so they
CANNOT see punctuation or capitalisation work. The punctuation-match and similarity figures
are computed on the raw strings and can. A WER gain of exactly 0.0 with a large punctuation
gain means DeepSeek did structural work only.

=== SEGMENT {segment_id} ===
CONFIDENCE: {confidence}
PREVIOUS RAW: {prev_raw}
NEXT RAW: {next_raw}

PHOWHISPER RAW:
{raw}

AUDIO-VERIFIED GOLD:
{gold}

DEEPSEEK CURATOR OUTPUT:
{deepseek}
"""


# --------------------------------------------------------------------------- objective rules


def decide_needs_correction(m: dict[str, Any]) -> tuple[str | None, str]:
    if m["raw_to_gold_wer"] <= NC_NO_MAX:
        return "NO", "objective:raw_content_identical_to_gold"
    if m["raw_to_gold_wer"] > NC_YES_MIN:
        return "YES", "objective:raw_content_clearly_differs_from_gold"
    return None, "ambiguous:small_content_difference"


def decide_need_curator(m: dict[str, Any]) -> tuple[str | None, str]:
    if not m["has_deepseek"]:
        return None, "ambiguous:no_deepseek_output"
    if m["deepseek_gain_wer"] <= CUR_WORSE_WER:
        # Case 3: the Curator damaged the content. Whether RAW still needs work or not,
        # routing to THIS Curator is not the answer.
        return "NO", "objective:deepseek_damaged_content"
    if m["deepseek_gain_wer"] >= CUR_BETTER_WER:
        return "YES", "objective:deepseek_clearly_fixed_content"
    if m["deepseek_content_preserved"] < CUR_PRESERVE_MIN and m["deepseek_gain_wer"] <= 0:
        # Dropped RAW content without buying anything back.
        return "NO", "objective:deepseek_dropped_content"
    if (m["punctuation_gain"] >= CUR_PUNCT_STRONG and m["deepseek_gain_wer"] >= 0
            and m["deepseek_gain_similarity"] > 0):
        # Case 4 delivering value: content untouched, but the sentence structure now matches
        # GOLD. Invisible to WER, and the single most common thing this Curator actually does.
        return "YES", "objective:deepseek_delivered_structure"
    if m["punctuation_gain"] <= CUR_PUNCT_NONE and m["deepseek_gain_similarity"] <= 0:
        return "NO", "objective:deepseek_delivered_nothing"
    return None, "ambiguous:partial_or_conflicting_signals"


# --------------------------------------------------------------------------- data


def jl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_v1() -> list[dict[str, Any]]:
    rows = jl(V1 / "risk_labels.jsonl") + jl(V1 / "review_queue.jsonl")
    rows.sort(key=lambda r: (r["audio_job_id"], r["start_ms"], r["segment_id"]))
    if len({(r["audio_job_id"], r["segment_id"]) for r in rows}) != len(rows):
        raise SystemExit("STOP: duplicate segment keys in risk_assessor_v1")
    return rows


def build_prompt(r: dict[str, Any], m: dict[str, Any]) -> str:
    f4 = lambda v: "n/a" if v is None else f"{v:.4f}"  # noqa: E731
    return PROMPT.format(
        rw=m["raw_to_gold_wer"], rc=m["raw_to_gold_cer"], rs=m["raw_to_gold_similarity"],
        rp=m["raw_to_gold_punct_similarity"],
        dw=f4(m["deepseek_to_gold_wer"]), dc=f4(m["deepseek_to_gold_cer"]),
        ds=f4(m["deepseek_to_gold_similarity"]), dp=f4(m["deepseek_to_gold_punct_similarity"]),
        gw=f4(m["deepseek_gain_wer"]), gc=f4(m["deepseek_gain_cer"]),
        gs=f4(m["deepseek_gain_similarity"]), gp=f4(m["punctuation_gain"]),
        cp=f4(m["deepseek_content_preserved"]),
        segment_id=r["segment_id"],
        confidence="unavailable" if r["confidence"] is None else f"{r['confidence']:.4f}",
        prev_raw=r.get("prev_raw") or "(none)", next_raw=r.get("next_raw") or "(none)",
        raw=r["text_raw"], gold=r["gold_text"], deepseek=r["deepseek_cleaned"] or "(not available)")


# --------------------------------------------------------------------------- arbitration


async def arbitrate(jobs: list[tuple[dict, dict, str]], *, force: bool, concurrency: int
                    ) -> tuple[dict[str, dict], dict[str, int]]:
    from src.config import get_settings

    settings = get_settings()
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    cache: dict[str, dict] = {}
    if CACHE.is_file() and not force:
        for r in jl(CACHE):
            cache[r["prompt_sha256"]] = r

    todo = [(r, m, h) for r, m, h in jobs if h not in cache]
    stats = {"api_calls": 0, "cache_hits": len(jobs) - len(todo), "failed": 0}
    print(f"  arbitration: {stats['cache_hits']} cached, {len(todo)} to call", flush=True)
    if not todo:
        return cache, stats

    from src.services.llm import get_structured_llm

    llm = get_structured_llm(Arbitration, temperature=0.0)
    sem, lock = asyncio.Semaphore(concurrency), asyncio.Lock()
    fh = CACHE.open("a", encoding="utf-8")

    async def one(r, m, h):
        async with sem:
            t = time.perf_counter()
            try:
                res: Arbitration | None = await llm.ainvoke(build_prompt(r, m))
            except Exception as exc:  # network / rate limit / parse
                print(f"  FAIL {r['segment_id']}: {type(exc).__name__}", flush=True)
                stats["failed"] += 1
                return
            if res is None:
                print(f"  FAIL {r['segment_id']}: no tool call", flush=True)
                stats["failed"] += 1
                return
            row = {"prompt_sha256": h, "audio_job_id": r["audio_job_id"],
                   "segment_id": r["segment_id"], "arbitration": res.model_dump(),
                   "latency_ms": int((time.perf_counter() - t) * 1000),
                   "model": settings.model_name, "temperature": 0.0,
                   "requested_at": datetime.now(timezone.utc).isoformat()}
            async with lock:
                fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
                fh.flush()
                cache[h] = row
                stats["api_calls"] += 1
                if stats["api_calls"] % 50 == 0:
                    print(f"  ... {stats['api_calls']} calls", flush=True)

    await asyncio.gather(*(one(r, m, h) for r, m, h in todo))
    fh.close()
    return cache, stats


# --------------------------------------------------------------------------- assemble


def assemble(rows, mets, cache, hashes) -> list[dict[str, Any]]:
    out = []
    for r, m, h in zip(rows, mets, hashes):
        nc, nc_src = decide_needs_correction(m)
        cur, cur_src = decide_need_curator(m)
        arb = (cache.get(h) or {}).get("arbitration")
        reasons, ambiguous = [], False
        if arb:
            reasons = [str(x) for x in (arb.get("reasons") or [])]
            ambiguous = bool(arb.get("benefit_is_ambiguous"))

        review: list[str] = []
        if nc is None:
            if arb:
                nc, nc_src = arb["needs_correction"], "llm:" + nc_src
            else:
                nc, nc_src, review = "YES", "fallback:unarbitrated", review + ["arbitration_missing"]
        elif arb and arb["needs_correction"] != nc:
            # The measurement wins — it looked at exactly the two texts this label is defined
            # over — but a disagreement is worth a human eye.
            review.append(f"llm_said_needs_correction_{arb['needs_correction']}_metrics_said_{nc}")

        if cur is None:
            if arb:
                cur, cur_src = arb["need_curator"], "llm:" + cur_src
                if ambiguous:
                    review.append("benefit_too_ambiguous")
            else:
                cur, cur_src, review = "NO", "fallback:unarbitrated", review + ["arbitration_missing"]
        elif arb and arb["need_curator"] != cur:
            review.append(f"llm_said_need_curator_{arb['need_curator']}_metrics_said_{cur}")

        if not m["has_deepseek"]:
            review.append("no_deepseek_output_to_judge_routing")
        if r["gold_tier"] != "gold":
            review.append("gold_not_audit_verified")
        if r.get("gold_teacher_provider") is None and r["gold_tier"] == "gold":
            pass

        v1 = r["labels"]
        out.append({
            "audio_job_id": r["audio_job_id"], "segment_id": r["segment_id"],
            "segment_db_id": r.get("segment_db_id"), "source": r.get("source", "workshop"),
            "start_ms": r["start_ms"], "end_ms": r["end_ms"],
            "speaker_label": r.get("speaker_label"), "confidence": r.get("confidence"),
            "text_raw": r["text_raw"], "gold_text": r["gold_text"],
            "deepseek_cleaned": r["deepseek_cleaned"],
            "prev_raw": r.get("prev_raw", ""), "next_raw": r.get("next_raw", ""),
            "labels": {
                "asr_risk": v1["asr_risk"], "technical_risk": v1["technical_risk"],
                "number_risk": v1["number_risk"], "abnormal_risk": v1["abnormal_risk"],
                "needs_correction": nc, "need_curator": cur,
            },
            "needs_correction_source": nc_src,
            "need_curator_source": cur_src,
            "metrics": m,
            "arbitration_reasons": reasons,
            "v1_need_curator": v1["need_curator"],
            "gold_tier": r["gold_tier"],
            "gold_teacher_provider": r.get("gold_teacher_provider"),
            "gold_teacher_model": r.get("gold_teacher_model"),
            "existing_review_flags": r.get("existing_review_flags", []),
            "risk_label_teacher": r.get("label_teacher", "deepseek-chat"),
            "arbitration_teacher": (cache.get(h) or {}).get("model"),
            "label_status": "REVIEW" if review else "ACCEPTED",
            "label_status_reasons": review,
        })
    return out


def summarise(rows) -> dict[str, Any]:
    acc = [r for r in rows if r["label_status"] == "ACCEPTED"]
    keys = ("asr_risk", "technical_risk", "number_risk", "abnormal_risk",
            "needs_correction", "need_curator")

    def shortcut(pool):
        c = Counter((r["labels"]["asr_risk"], r["labels"]["need_curator"]) for r in pool)
        return {f"asr {a} -> curator {b}": n for (a, b), n in sorted(c.items())}

    return {
        "total": len(rows), "accepted": len(acc), "review": len(rows) - len(acc),
        "by_tier": dict(Counter(r["gold_tier"] for r in rows)),
        "all": {k: dict(Counter(r["labels"][k] for r in rows)) for k in keys},
        "accepted_only": {k: dict(Counter(r["labels"][k] for r in acc)) for k in keys},
        "needs_correction_source": dict(Counter(r["needs_correction_source"] for r in rows)),
        "need_curator_source": dict(Counter(r["need_curator_source"] for r in rows)),
        "decided_by": {
            "needs_correction": dict(Counter(r["needs_correction_source"].split(":")[0] for r in rows)),
            "need_curator": dict(Counter(r["need_curator_source"].split(":")[0] for r in rows))},
        "cross_tab_needs_correction_x_need_curator": {
            f"correction {a} / curator {b}": n for (a, b), n in
            sorted(Counter((r["labels"]["needs_correction"], r["labels"]["need_curator"])
                           for r in rows).items())},
        "shortcut_check_all": shortcut(rows),
        "shortcut_check_accepted": shortcut(acc),
        "v1_vs_v2_need_curator_changed": sum(
            1 for r in rows if r["v1_need_curator"] != r["labels"]["need_curator"]),
        "review_reasons": dict(Counter(x for r in rows for x in r["label_status_reasons"])),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-segments", type=int, default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--concurrency", type=int, default=6)
    a = ap.parse_args()

    rows = load_v1()
    if a.max_segments:
        rows = rows[: a.max_segments]
    mets = [compare(r["text_raw"], r["gold_text"], r["deepseek_cleaned"]) for r in rows]
    hashes = [hashlib.sha256(("v2|" + build_prompt(r, m)).encode()).hexdigest()
              for r, m in zip(rows, mets)]

    grey = [(r, m, h) for r, m, h in zip(rows, mets, hashes)
            if decide_needs_correction(m)[0] is None or decide_need_curator(m)[0] is None]
    print(f"Risk Assessor V2 — {len(rows)} segments, {len(grey)} need arbitration "
          f"({len(rows) - len(grey)} fully decided by metrics)")
    if a.dry_run:
        print(json.dumps({
            "needs_correction": dict(Counter(decide_needs_correction(m)[1] for m in mets)),
            "need_curator": dict(Counter(decide_need_curator(m)[1] for m in mets)),
            "would_call": len(grey)}, indent=2))
        return 0

    cache, stats = asyncio.run(arbitrate(grey, force=a.force, concurrency=a.concurrency))
    out = assemble(rows, mets, cache, hashes)

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "risk_labels.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                for r in out if r["label_status"] == "ACCEPTED"), encoding="utf-8")
    (OUT / "review_queue.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                for r in out if r["label_status"] == "REVIEW"), encoding="utf-8")
    s = {**summarise(out), "api": stats}
    (OUT / "summary_workshop.json").write_text(
        json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
