#!/usr/bin/env python3
"""SYSTEM 1 of the router benchmark: the CURRENT production DeepSeek Curator, unchanged.

Calls `agents/nodes/curator._curate_batch_deepseek` directly - the same function the meeting
pipeline calls - so the production prompt, glossary, temperature=0.0, structured-output mode
and retry policy are all exactly what ships. Nothing here rewrites the prompt for the
benchmark; doing so would measure a prompt, not the system.

DeepSeek is an external API that can change under us, so every response is CACHED by prompt
hash and re-used. Re-running this script costs nothing and cannot silently produce different
numbers for the same inputs.

DeepSeek receives exactly what production gives it: RAW segments. It never sees GOLD.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from src.agents.formatting import Segment  # noqa: E402
from src.agents.nodes import curator  # noqa: E402
from src.config import get_settings  # noqa: E402


def prompt_for(batch: list[Segment]) -> str:
    """Byte-identical to what `_curate_batch_deepseek` sends, for hashing and provenance."""
    from src.agents.formatting import as_numbered_transcript

    return curator.CURATOR_PROMPT.format(
        n=len(batch), glossary_block=curator._glossary_block(),
        transcript=as_numbered_transcript(batch, use_cleaned=False))


async def run(blocks: list[dict], cache_path: Path, *, offline: bool) -> tuple[list[dict], dict]:
    settings = get_settings()
    cache: dict[str, dict] = {}
    if cache_path.is_file():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                cache[r["prompt_sha256"]] = r

    out, calls, cached, t0 = [], 0, 0, time.perf_counter()
    for b in blocks:
        segs = [Segment(id=s["id"], start_ms=s["start_ms"], end_ms=s["end_ms"],
                        text_raw=s["text_raw"], confidence=s.get("confidence"))
                for s in b["segments"]]
        ph = hashlib.sha256(prompt_for(segs).encode("utf-8")).hexdigest()
        hit = cache.get(ph)
        if hit is None:
            if offline:
                raise SystemExit(f"cache miss for {b['sample_id']} and --offline was set")
            t = time.perf_counter()
            ordered = await curator._curate_batch_deepseek(segs)
            hit = {"prompt_sha256": ph, "sample_id": b["sample_id"],
                   "ordered": [list(x) for x in ordered],
                   "latency_ms": int((time.perf_counter() - t) * 1000),
                   "model": settings.model_name, "base_url": settings.openai_base_url,
                   "temperature": 0.0,
                   "requested_at": datetime.now(timezone.utc).isoformat()}
            cache[ph] = hit
            with cache_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(hit, ensure_ascii=False, sort_keys=True) + "\n")
            calls += 1
            print(f"  API {b['sample_id']} {hit['latency_ms']}ms", flush=True)
        else:
            cached += 1
        out.append({**b, "deepseek_ordered": [tuple(x) for x in hit["ordered"]],
                    "latency_ms": hit["latency_ms"], "prompt_sha256": ph})

    meta = {
        "model": settings.model_name, "base_url": settings.openai_base_url,
        "temperature": 0.0, "structured_output": "function_calling -> CuratedBatch",
        "prompt": "agents/nodes/curator.CURATOR_PROMPT (production, unmodified)",
        "glossary_terms": len(curator.load_glossary()),
        "curator_prompt_sha256": hashlib.sha256(
            curator.CURATOR_PROMPT.encode("utf-8")).hexdigest(),
        "glossary_sha256": hashlib.sha256(
            "\n".join(curator.load_glossary()).encode("utf-8")).hexdigest(),
        "api_calls_made": calls, "cache_hits": cached,
        "cache_file": str(cache_path.resolve().relative_to(ROOT)),
        "cache_sha256": hashlib.sha256(cache_path.read_bytes()).hexdigest()
        if cache_path.is_file() else None,
        "wall_seconds": round(time.perf_counter() - t0, 2),
        "gold_shown_to_model": False,
    }
    return out, meta


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--blocks", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--offline", action="store_true", help="fail instead of calling the API")
    a = ap.parse_args()

    blocks = [json.loads(l) for l in a.blocks.read_text(encoding="utf-8").splitlines() if l.strip()]
    a.out_dir.mkdir(parents=True, exist_ok=True)
    cache = a.out_dir / "deepseek_cache.jsonl"
    rows, meta = asyncio.run(run(blocks, cache, offline=a.offline))

    (a.out_dir / "deepseek_outputs.jsonl").write_text(
        "".join(json.dumps({"sample_id": r["sample_id"], "source_id": r["source_id"],
                            "prompt_sha256": r["prompt_sha256"],
                            "latency_ms": r["latency_ms"],
                            "ordered": [list(x) for x in r["deepseek_ordered"]]},
                           ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8")
    (a.out_dir / "deepseek_provenance.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    # Never let a key reach an artifact.
    for f in ("deepseek_outputs.jsonl", "deepseek_provenance.json", "deepseek_cache.jsonl"):
        text = (a.out_dir / f).read_text(encoding="utf-8")
        assert not any(m in text for m in ("sk-", "api_key", "Authorization")), f
    print(json.dumps({**meta, "blocks": len(rows)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
