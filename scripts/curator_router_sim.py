"""Replay the production router + guard over cached Qwen candidates.

The whole point of caching one generation pass is that routing is a PURE FUNCTION of
(confidence, candidate, guard, RAW): every threshold can therefore be replayed offline and
deterministically, instead of paying for a GPU pass per threshold.

The guard used here is imported from `src.agents.nodes.curator_guard` - the SAME module the
production Curator node calls. A benchmark-local reimplementation would let the measured
safety diverge from the shipped safety, which is exactly the failure task spec §22 forbids.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import router_eval_core as E  # noqa: E402

from src.agents.nodes.curator import _allowed_terms  # noqa: E402
from src.agents.nodes.curator_guard import guard_batch  # noqa: E402

ROUTE_NONE = "ROUTE_NONE"
ROUTE_ALL = "ROUTE_ALL"


@dataclass
class SystemResult:
    name: str
    records: list[dict]
    stats: dict


def parse_candidates(block: dict, key: str = "qwen_output") -> list[tuple[str, str]]:
    """Model output as ORDERED (id, text) pairs; empty when the JSON is unusable."""
    _obj, predicted, _direct = E.parse_output(block.get(key) or "")
    return [(str(s.get("id")), str(s.get("text", ""))) for s in predicted]


def route_ids(block: dict, threshold) -> set[str]:
    """Segments allowed to TRY the model. `None` confidence never routes (fail-safe to RAW)."""
    if threshold == ROUTE_NONE:
        return set()
    segs = block["segments"]
    if threshold == ROUTE_ALL:
        return {s["id"] for s in segs}
    return {s["id"] for s in segs
            if s.get("confidence") is not None and float(s["confidence"]) < threshold}


def run_system(blocks: list[dict], threshold, *, key: str = "qwen_output",
               use_guard: bool = True, name: str = "") -> SystemResult:
    """Produce the FINAL output of one architecture over every block."""
    allowed = _allowed_terms()
    records, st = [], {
        "blocks": 0, "segments": 0, "routed": 0, "candidates": 0,
        "guard_accepted": 0, "guard_rejected": 0, "batch_structure_failures": 0,
        "final_raw": 0, "final_cleaned": 0, "reject_reasons": {},
    }
    for b in blocks:
        segs = b["segments"]
        raw_by_id = {s["id"]: s["text_raw"] for s in segs}
        order = [s["id"] for s in segs]
        targets = route_ids(b, threshold)
        st["blocks"] += 1
        st["segments"] += len(segs)
        st["routed"] += len(targets)

        final = dict(raw_by_id)
        if targets:
            cand = parse_candidates(b, key)
            st["candidates"] += sum(1 for i, _ in cand if i in targets)
            if use_guard:
                v = guard_batch(raw_by_id, order, cand, allowed, target_ids=targets)
                if not v.structure_ok:
                    st["batch_structure_failures"] += 1
                for sv in v.segments:
                    if sv.segment_id not in targets:
                        continue
                    if sv.accepted:
                        st["guard_accepted"] += 1
                        final[sv.segment_id] = sv.text
                    else:
                        st["guard_rejected"] += 1
                        for r in sv.reasons:
                            head = r.split(" ")[0]
                            st["reject_reasons"][head] = st["reject_reasons"].get(head, 0) + 1
            else:
                # MODEL-ONLY view: commit whatever the model produced for routed ids, with no
                # safety net. Reported separately so "the model improved" is never confused
                # with "the guard reverted the damage".
                cm = dict(cand)
                for sid in targets:
                    if cm.get(sid, "").strip():
                        final[sid] = cm[sid]

        for sid in order:
            (st.__setitem__("final_cleaned", st["final_cleaned"] + 1)
             if final[sid] != raw_by_id[sid] else
             st.__setitem__("final_raw", st["final_raw"] + 1))

        records.append({
            "sample_id": b["sample_id"], "source_type": "government",
            "source_id": b["source_id"],
            "final_output": json.dumps(
                {"segments": [{"id": i, "text": final[i]} for i in order]}, ensure_ascii=False),
            "raw_segments": [{"id": i, "text": raw_by_id[i]} for i in order],
            "gold_segments": [{"id": g["id"], "text": g["text"]} for g in b["gold"]],
            "routed_ids": sorted(targets),
            "final_by_id": {i: final[i] for i in order},
        })
    st["routed_pct"] = round(100 * st["routed"] / max(1, st["segments"]), 2)
    st["guard_reject_rate"] = round(st["guard_rejected"] / max(1, st["routed"]), 4)
    return SystemResult(name or str(threshold), records, st)


def score(result: SystemResult) -> dict:
    """Quality + structure + content-safety, using the extracted verbatim evaluator."""
    recs = result.records
    refs = [E.joined(r["gold_segments"]) for r in recs]
    hyps = [E.joined([{"text": t} for t in r["final_by_id"].values()]) for r in recs]
    audit, structural = E.audit_records(recs, "final_output")
    sev = E.counts([a for a in audit])
    exact = sum(1 for r in recs
                for sid, t in r["final_by_id"].items()
                if E.norm_text(t) == E.norm_text(
                    next(g["text"] for g in r["gold_segments"] if g["id"] == sid)))
    n_seg = sum(len(r["final_by_id"]) for r in recs)
    return {
        "wer": round(E.rate(refs, hyps), 4),
        "cer": round(E.rate(refs, hyps, chars=True), 4),
        "segment_exact_match_rate": round(exact / max(1, n_seg), 4),
        "structure": {k: round(structural[f"{k}_rate"], 4) for k in
                      ("segment_count_match", "segment_id_match", "segment_order_match", "all_three")},
        "severe": sum(1 for a in audit if a["severity"] == "severe"),
        "major": sum(1 for a in audit if a["severity"] == "major"),
        "minor": sum(1 for a in audit if a["severity"] == "minor"),
        "by_severity": sev,
        "unsupported_entities": E.tally(audit, "entities"),
        "unsupported_numbers_or_codes": (E.tally(audit, "numbers") + E.tally(audit, "document_codes")
                                         + sum(a["unsupported"]["percent"] for a in audit)),
        "unsupported_clauses": E.tally(audit, "clauses"),
        "router": result.stats,
        "_audit": audit,
    }


def per_segment_delta(blocks: list[dict], key: str = "qwen_output") -> list[dict]:
    """Per-segment RAW vs model-candidate error, ignoring routing entirely.

    Needed for the question "does confidence predict where the MODEL helps", which is not the
    same question as "does confidence predict where RAW is wrong".
    """
    allowed = _allowed_terms()
    out = []
    for b in blocks:
        segs = b["segments"]
        raw_by_id = {s["id"]: s["text_raw"] for s in segs}
        gold_by_id = {g["id"]: g["text"] for g in b["gold"]}
        order = [s["id"] for s in segs]
        cand = dict(parse_candidates(b, key))
        v = guard_batch(raw_by_id, order, parse_candidates(b, key), allowed,
                        target_ids=set(order))
        verdicts = {sv.segment_id: sv for sv in v.segments}
        for s in segs:
            sid = s["id"]
            raw, gold = raw_by_id[sid], gold_by_id[sid]
            model = cand.get(sid, "")
            raw_err = E.rate([gold], [raw])
            model_err = E.rate([gold], [model]) if model.strip() else None
            sv = verdicts.get(sid)
            guarded = sv.text if sv else raw
            out.append({
                "sample_id": b["sample_id"], "source_id": b["source_id"], "segment_id": sid,
                "confidence": s.get("confidence"), "n_words": s.get("n_words"),
                "raw": raw, "gold": gold, "model": model, "guarded": guarded,
                "raw_wer": round(raw_err, 6),
                "model_wer": None if model_err is None else round(model_err, 6),
                "guarded_wer": round(E.rate([gold], [guarded]), 6),
                "delta_model": None if model_err is None else round(model_err - raw_err, 6),
                "guard_accepted": bool(sv and sv.accepted),
                "guard_reasons": list(sv.reasons) if sv else ["no_candidate"],
            })
    return out


def classify(delta, eps: float = 1e-9) -> str:
    if delta is None:
        return "NO_CANDIDATE"
    if delta < -eps:
        return "QWEN_WIN"
    if delta > eps:
        return "QWEN_REGRESSION"
    return "QWEN_TIE"
