"""Government Batch A: production PhoWhisper -> RAW (Curator input).

Reads audio_selected/ (post audio-audit), calls the SAME production entry point used by
the meeting pipeline (`transcribe_file_modal`), and stores the DIRECT PhoWhisper token
text as `text_raw`. Deterministic production cleanup is deliberately NOT applied: the
Curator must learn RAW -> GOLD, so RAW has to be the unrepaired model output.

No gold alignment, no OpenAI/Gemini, no fine-tuning here.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

GOV = REPO_ROOT / "Finetune/curator_finetune/data/government_v1"
DEFAULT_INPUT = GOV / "audio_selected_manifest.jsonl"
DEFAULT_OUTPUT = GOV / "phowhisper_output/government_raw_v1.jsonl"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _atomic_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8"
    )
    tmp.replace(path)


def run(args: argparse.Namespace) -> int:
    selected = _read_jsonl(args.input)
    if len({r["id"] for r in selected}) != len(selected):
        raise RuntimeError("manifest contains duplicate ids")

    existing = (
        {r["id"]: r for r in _read_jsonl(args.output)}
        if args.resume and args.output.is_file()
        else {}
    )
    pending = [
        r for r in selected
        if not (args.resume and existing.get(r["id"], {}).get("phowhisper_status") == "success")
    ]
    if args.only:
        wanted = set(args.only.split(","))
        pending = [r for r in pending if r["id"] in wanted]
    pending.sort(key=lambda r: r["selected_duration_s"])  # shortest first: fail fast, cheap

    limited: list[dict[str, Any]] = []
    budget = args.max_audio_hours * 3600 if args.max_audio_hours is not None else None
    total = 0.0
    for r in pending:
        d = float(r["selected_duration_s"])
        if args.max_files is not None and len(limited) >= args.max_files:
            break
        if budget is not None and limited and total + d > budget:
            break
        limited.append(r)
        total += d

    print("Government Batch A - PhoWhisper RAW plan")
    print(f"  manifest entries : {len(selected)}")
    print(f"  already done     : {len(selected) - len(pending)}")
    print(f"  to run now       : {len(limited)}")
    print(f"  audio to run     : {total/60:.2f} min ({total/3600:.3f} h)")
    if args.dry_run:
        print("Dry run: Modal/PhoWhisper NOT called.")
        return 0
    if not limited:
        print("Nothing to do.")
        return 0

    from src.config import get_settings
    from src.services.stt_modal import transcribe_file_modal

    settings = get_settings()
    print(f"  backend          : {settings.stt_backend} / {settings.modal_app_name}")

    results = dict(existing)
    ok = fail = 0
    t_start = time.perf_counter()
    for i, row in enumerate(limited, 1):
        rid = row["id"]
        audio_path = GOV / row["selected_file"]
        base = {
            "id": rid,
            "source": "government_v1",
            "audio_path": str(audio_path.relative_to(REPO_ROOT)),
            "source_audio_path": row["source_file"],
            "duration_seconds": row["selected_duration_s"],
            "audio_action": row["action"],
            "removed_seconds": row["removed_s"],
            "sha256_16": row["sha256_16"],
        }
        print(f"[{i}/{len(limited)}] {rid} ({row['selected_duration_s']/60:.1f} min) ...", flush=True)
        t0 = time.perf_counter()
        try:
            words, _production_cleaned, measured, metrics = transcribe_file_modal(audio_path)
            text_raw = " ".join(w.text.strip() for w in words if w.text.strip()).strip()
            if not text_raw:
                raise RuntimeError("PhoWhisper returned no raw words")
            # Word timings are required downstream to locate and trim reporter-narration
            # lead-ins; per-word confidence gates which spans need human GOLD review.
            timed = [
                {"t": w.text.strip(), "s": round(float(w.start), 2), "e": round(float(w.end), 2),
                 "c": (round(float(w.confidence), 4) if w.confidence is not None else None)}
                for w in words if w.text.strip()
            ]
            confs = [w["c"] for w in timed if w["c"] is not None]
            base.update(
                text_raw=text_raw,
                words=timed,
                raw_char_count=len(text_raw),
                raw_word_count=len(text_raw.split()),
                mean_word_confidence=round(sum(confs)/len(confs), 4) if confs else None,
                low_conf_word_fraction=(
                    round(sum(1 for c in confs if c < 0.5)/len(confs), 4) if confs else None
                ),
                phowhisper_status="success",
                phowhisper_audio_duration_seconds=measured,
                phowhisper_model=metrics.get("model"),
                phowhisper_language=metrics.get("language"),
                phowhisper_wall_seconds=round(time.perf_counter() - t0, 2),
                phowhisper_config={
                    "backend": settings.stt_backend,
                    "model": metrics.get("model") or settings.whisper_model_size,
                    "beam_size": settings.whisper_beam_size,
                    "language": metrics.get("language"),
                    "raw_text_source": "modal_transcribe_stream.words",
                    "postprocess_applied_to_text_raw": False,
                },
            )
            ok += 1
            print(f"      OK {len(text_raw)} chars in {base['phowhisper_wall_seconds']}s", flush=True)
        except Exception as exc:  # noqa: BLE001
            base.update(phowhisper_status="failed", error=f"{type(exc).__name__}: {exc}"[:500])
            fail += 1
            print(f"      FAILED: {type(exc).__name__}: {exc}"[:300], flush=True)
        results[rid] = base
        _atomic_jsonl(args.output, [results[k] for k in sorted(results)])

    print(f"\nDone: {ok} ok, {fail} failed in {(time.perf_counter()-t_start)/60:.1f} min")
    out_abs = args.output if args.output.is_absolute() else (Path.cwd() / args.output)
    try:
        shown = out_abs.resolve().relative_to(REPO_ROOT)
    except ValueError:
        shown = args.output
    print(f"Output: {shown}")
    return 0 if fail == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    ap.add_argument("--max-files", type=int, default=None)
    ap.add_argument("--max-audio-hours", type=float, default=None)
    ap.add_argument("--only", type=str, default=None, help="comma-separated ids")
    ap.add_argument("--resume", action="store_true", default=True)
    ap.add_argument("--no-resume", dest="resume", action="store_false")
    ap.add_argument("--dry-run", action="store_true")
    return run(ap.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
