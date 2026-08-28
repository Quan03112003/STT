#!/usr/bin/env python3
"""Prepare the 82 Workshop segments that carry REAL production `Segment.confidence`.

DIAGNOSTIC ONLY. These rows come from a single `audio_job_id`, so they cannot furnish an
independent calibration/final split and MUST NOT influence the threshold. Their value is
narrow but real: they are the only data in the project where the confidence is the genuine
production number (min word probability over a DIARIZED TURN) rather than a value
recomputed over a gold window, so they are the one available check on whether a threshold
calibrated on Government windows transfers at all.

GOLD here is `teacher_cleaned` (OpenAI gpt-audio-1.5 / Gemini, then human audit_v2) - not
produced by DeepSeek and not by checkpoint-22, so it is independent of both systems compared.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "Finetune/curator_finetune/data/workshop_final_v1/gold_segments.jsonl"
IT85 = ROOT / "Finetune/curator_finetune/data/curator_train_v2_it85/dev_sft.jsonl"
BATCH = 8  # production BATCH_SIZE
# A gap this long is a different stretch of the meeting; batching across it would give the
# model unrelated context, which production avoids via Block boundaries.
BLOCK_GAP_MS = 60_000


def _stamp(ms: int) -> str:
    return f" | {int(ms) // 60000:02d}:{int(ms) // 1000 % 60:02d}"


def build() -> tuple[list[dict], list[dict]]:
    rows = [json.loads(l) for l in SRC.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = sorted((r for r in rows if r.get("confidence") is not None),
                  key=lambda r: r["start_ms"])
    assert rows, "no workshop segment carries production confidence"
    assert len({r["audio_job_id"] for r in rows}) == 1, "expected exactly one audio_job"

    blocks, cur, prev_end = [], [], None
    for r in rows:
        if cur and (len(cur) >= BATCH or r["start_ms"] - prev_end > BLOCK_GAP_MS):
            blocks.append(cur)
            cur = []
        cur.append(r)
        prev_end = r["end_ms"]
    if cur:
        blocks.append(cur)

    system = json.loads(IT85.read_text(encoding="utf-8").splitlines()[0])["messages"][0]["content"]
    canon, prompts = [], []
    job = rows[0]["audio_job_id"]
    for n, blk in enumerate(blocks, 1):
        sid = f"workshop_{job[:8]}_B{n}"
        lines = [f"[{r['segment_id']}{_stamp(r['start_ms'])}] {r['text_raw']}" for r in blk]
        canon.append({
            "sample_id": sid, "source_id": f"workshop_{job}", "block_id": f"B{n}",
            "segments": [{"id": r["segment_id"], "start_ms": r["start_ms"],
                          "end_ms": r["end_ms"], "text_raw": r["text_raw"],
                          "confidence": r["confidence"], "n_words": len(r["text_raw"].split())}
                         for r in blk],
            "gold": [{"id": r["segment_id"], "text": r["teacher_cleaned"]} for r in blk],
        })
        prompts.append({
            "sample_id": sid, "source_id": f"workshop_{job}", "source_type": "workshop",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": "=== CÁC ĐOẠN CẦN SỬA ===\n" + "\n".join(lines)},
                {"role": "assistant", "content": json.dumps(
                    {"segments": [{"id": r["segment_id"], "text": r["teacher_cleaned"]}
                                  for r in blk]}, ensure_ascii=False)},
            ],
        })
    return canon, prompts


if __name__ == "__main__":
    c, p = build()
    print(json.dumps({"blocks": len(c), "segments": sum(len(x["segments"]) for x in c),
                      "audio_jobs": len({x["source_id"] for x in c}),
                      "diagnostic_only": True}, indent=2))
