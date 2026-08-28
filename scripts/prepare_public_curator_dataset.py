"""Select and package Public Curator Dataset V1 without running PhoWhisper.

Stage A is deliberately CPU-only. Official references are copied verbatim into a
manifest; the optional normalized form is deterministic and stored separately.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import tempfile
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = REPO_ROOT / "Finetune/curator_finetune/data/public_v1"
SELECTED_DIR = DATA_ROOT / "selected"
MANIFEST_DIR = DATA_ROOT / "manifests"
SELECTED_MANIFEST = MANIFEST_DIR / "selected_samples.jsonl"
DATASET_MANIFEST = MANIFEST_DIR / "manifest.json"

TARGET_SECONDS = {
    "common_voice": 3 * 3600,
    "fleurs": 3 * 3600,
    "vivos": 2 * 3600,
    "vietspeech": 1 * 3600,
}
LICENSES = {
    "common_voice": "CC0-1.0",
    "fleurs": "CC-BY-4.0",
    "vivos": "CC-BY-NC-SA-4.0 (academic/non-commercial use)",
    "vietspeech": "Apache-2.0; gated Hugging Face access",
}
SOURCE_PREFIX = {
    "common_voice": "cv",
    "fleurs": "fleurs",
    "vivos": "vivos",
    "vietspeech": "vietspeech",
}
# Requested implementation/execution order: easiest online smoke source first.
SOURCE_ORDER = ("fleurs", "vivos", "common_voice", "vietspeech")
MIN_DURATION = 2.0
MAX_DURATION = 25.0


@dataclass(slots=True)
class Candidate:
    source: str
    source_key: str
    source_split: str
    speaker_id: str | None
    reference_original: str
    duration_seconds: float
    audio_path: str | None = None
    audio_bytes: bytes | None = None
    metadata: dict[str, Any] | None = None


def _normalize_for_eval(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _safe_token(value: str) -> str:
    token = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return token[:80] or hashlib.sha256(value.encode()).hexdigest()[:16]


def _sample_id(candidate: Candidate) -> str:
    if candidate.source == "fleurs":
        fleurs_id = (candidate.metadata or {}).get("fleurs_id")
        if fleurs_id is None:
            raise ValueError("FLEURS candidate is missing official id")
        return f"fleurs_{int(fleurs_id):06d}"
    if candidate.source == "vivos":
        return f"vivos_{_safe_token(candidate.source_key)}"
    digest = hashlib.sha256(
        f"{candidate.source}\0{candidate.source_split}\0{candidate.source_key}".encode()
    ).hexdigest()[:12]
    return f"{SOURCE_PREFIX[candidate.source]}_{_safe_token(candidate.source_key)}_{digest}"


def _ffmpeg() -> str:
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError("FFmpeg is required to validate/package audio") from exc


def _probe_duration(path: Path) -> float:
    command = [
        _ffmpeg(),
        "-v",
        "error",
        "-i",
        str(path),
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(command, capture_output=True, timeout=90, check=False)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace")[-500:])
    probe = shutil.which("ffprobe")
    if not probe:
        # FFmpeg decoded successfully; wave duration is handled before this fallback.
        raise RuntimeError("ffprobe is required to measure this source audio")
    result = subprocess.run(
        [probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    duration = float(result.stdout.strip())
    if not math.isfinite(duration):
        raise ValueError("non-finite audio duration")
    return duration


def _materialize_audio(candidate: Candidate, directory: Path) -> Path:
    if candidate.audio_path:
        path = Path(candidate.audio_path)
        if not path.is_file():
            raise FileNotFoundError(path)
        return path
    if candidate.audio_bytes is None:
        raise ValueError("candidate has neither audio_path nor audio_bytes")
    suffix = str((candidate.metadata or {}).get("audio_suffix") or ".audio")
    path = directory / f"source{suffix}"
    path.write_bytes(candidate.audio_bytes)
    return path


def _package(candidate: Candidate, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="public_curator_") as temp:
        source = _materialize_audio(candidate, Path(temp))
        result = subprocess.run(
            [
                _ffmpeg(),
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "flac",
                str(output),
            ],
            capture_output=True,
            timeout=120,
            check=False,
        )
        if result.returncode:
            output.unlink(missing_ok=True)
            raise ValueError(result.stderr.decode(errors="replace")[-500:])
    _probe_duration(output)


def _audio_payload(value: Any) -> tuple[str | None, bytes | None, str]:
    if isinstance(value, dict):
        path = value.get("path")
        data = value.get("bytes")
        suffix = Path(str(path)).suffix if path else ".audio"
        return (str(path) if path and Path(str(path)).is_file() else None, data, suffix)
    path = getattr(value, "path", None)
    data = getattr(value, "bytes", None)
    suffix = Path(str(path)).suffix if path else ".audio"
    return (str(path) if path and Path(str(path)).is_file() else None, data, suffix)


def _discover_root(explicit: str | None, names: tuple[str, ...]) -> Path | None:
    if explicit:
        path = Path(explicit).expanduser().resolve()
        return path if path.exists() else None
    candidates = [REPO_ROOT / name for name in names]
    candidates.extend(DATA_ROOT / name for name in names)
    return next(
        (
            path
            for path in candidates
            if path.is_file() or (path.is_dir() and next(path.iterdir(), None) is not None)
        ),
        None,
    )


def _common_voice_candidates(root: Path, rejected: Counter[str]) -> Iterator[Candidate]:
    metadata_path = next((root / name for name in ("validated.tsv", "train.tsv") if (root / name).is_file()), None)
    if metadata_path is None:
        metadata_path = next(iter(root.rglob("validated.tsv")), None)
    if metadata_path is None:
        raise RuntimeError(f"No validated.tsv/train.tsv found under {root}")
    clips = metadata_path.parent / "clips"
    with metadata_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fields = set(reader.fieldnames or ())
        text_field = next((name for name in ("sentence", "text", "transcript") if name in fields), None)
        path_field = next((name for name in ("path", "filename", "audio") if name in fields), None)
        if not text_field or not path_field:
            raise RuntimeError(f"Unsupported Common Voice columns: {sorted(fields)}")
        for row in reader:
            reference = row.get(text_field) or ""
            relative = row.get(path_field) or ""
            audio = clips / relative
            if not audio.is_file():
                audio = metadata_path.parent / relative
            if not reference.strip() or not audio.is_file():
                rejected["missing_reference_or_audio"] += 1
                continue
            try:
                duration = _probe_duration(audio)
            except Exception:
                rejected["decode_error"] += 1
                continue
            yield Candidate(
                "common_voice",
                relative,
                metadata_path.stem,
                row.get("client_id") or row.get("speaker_id"),
                reference,
                duration,
                audio_path=str(audio),
                metadata={"original_fields": sorted(fields)},
            )


def _vivos_candidates(root: Path, rejected: Counter[str]) -> Iterator[Candidate]:
    train = root / "train"
    if not train.is_dir() and (root / "vivos/train").is_dir():
        train = root / "vivos/train"
    prompts = train / "prompts.txt"
    if not prompts.is_file():
        found = [path for path in root.rglob("prompts.txt") if path.parent.name.lower() == "train"]
        prompts = found[0] if found else prompts
        train = prompts.parent
    if not prompts.is_file():
        raise RuntimeError(f"No VIVOS train/prompts.txt found under {root}")
    for raw_line in prompts.read_text(encoding="utf-8-sig").splitlines():
        parts = raw_line.split(maxsplit=1)
        if len(parts) != 2:
            rejected["invalid_prompt"] += 1
            continue
        utterance_id, reference = parts
        speaker = utterance_id.split("_", 1)[0]
        possible = [train / "waves" / speaker / f"{utterance_id}.wav"]
        possible.extend(train.glob(f"waves/*/{utterance_id}.wav"))
        audio = next((path for path in possible if path.is_file()), None)
        if audio is None:
            rejected["missing_audio"] += 1
            continue
        try:
            duration = _probe_duration(audio)
        except Exception:
            rejected["decode_error"] += 1
            continue
        yield Candidate(
            "vivos",
            utterance_id,
            "train",
            speaker,
            reference,
            duration,
            audio_path=str(audio),
            metadata={"utterance_id": utterance_id},
        )


def _hf_stream(dataset_name: str, config: str | None, split: str, token: str | None):
    try:
        from datasets import Audio, load_dataset
    except ImportError as exc:
        raise RuntimeError("Install project dependencies: pip install -r requirements.txt") from exc
    kwargs: dict[str, Any] = {"split": split, "streaming": True}
    if token:
        kwargs["token"] = token
    dataset = load_dataset(dataset_name, config, **kwargs)
    try:
        dataset = dataset.cast_column("audio", Audio(decode=False))
    except Exception:
        pass
    return dataset


def _local_fleurs_candidates(
    parquet_path: Path, rejected: Counter[str], reference_field: str = "raw_transcription"
) -> Iterator[Candidate]:
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("pyarrow is required to read the local FLEURS parquet") from exc

    parquet_file = pq.ParquetFile(parquet_path)
    columns = set(parquet_file.schema_arrow.names)
    required = {"id", "path", "num_samples", "audio", "raw_transcription", "transcription"}
    missing = required - columns
    if missing:
        raise RuntimeError(f"Local FLEURS parquet is missing columns: {sorted(missing)}")

    metadata_columns = [
        name
        for name in ("id", "path", "num_samples", "transcription", "raw_transcription", "gender", "language")
        if name in columns
    ]
    table = parquet_file.read(columns=metadata_columns)
    audio_type = str(parquet_file.schema_arrow.field("audio").type)
    print(
        f"Local FLEURS parquet : {parquet_path}\n"
        f"  rows               : {table.num_rows}\n"
        f"  columns            : {sorted(columns)}\n"
        f"  audio              : {audio_type} (embedded, decoded lazily for selected rows only)\n"
        f"  reference_original : {reference_field}\n"
        f"  eval reference     : transcription (lowercased, unpunctuated)\n"
        "  speaker metadata   : UNAVAILABLE (no speaker_id column; `gender` retained in metadata)\n"
        "  network            : none - pyarrow local read, huggingface.co is never contacted"
    )
    for index, row in enumerate(table.to_pylist()):
        reference = row.get(reference_field) or ""
        reference_normalized = row.get("transcription") or ""
        num_samples = row.get("num_samples")
        duration = float(num_samples) / 16000 if num_samples else 0.0
        if not reference.strip():
            rejected["missing_reference_or_audio"] += 1
            continue
        if not duration:
            rejected["missing_duration"] += 1
            continue
        row_id = row.get("id", index)
        source_path = row.get("path") or str(index)
        # FLEURS `id` identifies the SENTENCE, not the recording: 2994 rows cover 1482
        # sentences read by up to three speakers. Keying dedup on `id` would report
        # distinct recordings as `duplicate_audio`; `path` is unique per recording, so
        # same-sentence repeats are instead rejected by the reference filter, which is
        # what they actually are.
        yield Candidate(
            "fleurs",
            str(source_path),
            "train",
            None,
            reference,
            duration,
            metadata={
                "gender": row.get("gender"),
                "language": row.get("language"),
                "raw_transcription": row.get("raw_transcription"),
                "reference_normalized_for_eval": reference_normalized,
                "audio_suffix": ".wav",
                "local_parquet_path": source_path,
                "fleurs_id": row_id,
            },
        )


def _hydrate_local_fleurs_audio(selected: list[Candidate], parquet_path: Path) -> None:
    if not selected:
        return
    import pyarrow.parquet as pq

    requested_paths = {(candidate.metadata or {}).get("local_parquet_path") for candidate in selected}
    table = pq.read_table(
        parquet_path,
        columns=["path", "audio"],
        filters=[("path", "in", sorted(requested_paths))],
    )
    audio_by_path: dict[str, bytes] = {}
    for row in table.to_pylist():
        audio = row.get("audio") or {}
        data = audio.get("bytes") if isinstance(audio, dict) else None
        if data is not None:
            audio_by_path[row["path"]] = data
    for candidate in selected:
        source_path = (candidate.metadata or {}).get("local_parquet_path")
        candidate.audio_bytes = audio_by_path.get(source_path)
        if candidate.audio_bytes is None:
            raise RuntimeError(f"Embedded FLEURS audio is missing for path={source_path}")


def _fleurs_candidates(rejected: Counter[str]) -> Iterator[Candidate]:
    for split in ("train", "validation", "test"):
        dataset = _hf_stream("google/fleurs", "vi_vn", split, None)
        for index, row in enumerate(dataset):
            reference = row.get("transcription") or ""
            num_samples = row.get("num_samples")
            duration = float(num_samples) / 16000 if num_samples else 0.0
            path, data, suffix = _audio_payload(row.get("audio"))
            if not reference.strip() or (not path and data is None):
                rejected["missing_reference_or_audio"] += 1
                continue
            if not duration:
                with tempfile.TemporaryDirectory(prefix="fleurs_probe_") as temp:
                    probe = Candidate(
                        "fleurs", str(index), split, None, reference, 0, path, data, {"audio_suffix": suffix}
                    )
                    try:
                        duration = _probe_duration(_materialize_audio(probe, Path(temp)))
                    except Exception:
                        rejected["decode_error"] += 1
                        continue
            yield Candidate(
                "fleurs",
                str(row.get("id", index)),
                split,
                str(row.get("speaker_id")) if row.get("speaker_id") is not None else None,
                reference,
                duration,
                path,
                data,
                {"gender": row.get("gender"), "audio_suffix": suffix},
            )
        if split == "train":
            # The official train split is normally sufficient. Selection can request
            # another split only after consuming this iterator to exhaustion.
            continue


def _vietspeech_candidates(rejected: Counter[str]) -> Iterator[Candidate]:
    token = os.getenv("HF_TOKEN")
    if not token:
        raise RuntimeError(
            "VietSpeech requires gated Hugging Face access; accept NhutP/VietSpeech and set HF_TOKEN"
        )
    try:
        dataset = _hf_stream("NhutP/VietSpeech", None, "train", token)
        for index, row in enumerate(dataset):
            reference = row.get("transcription") or ""
            path, data, suffix = _audio_payload(row.get("audio"))
            if not reference.strip() or (not path and data is None):
                rejected["missing_reference_or_audio"] += 1
                continue
            candidate = Candidate(
                "vietspeech",
                str(row.get("id", index)),
                "train",
                str(row.get("speaker_id")) if row.get("speaker_id") is not None else None,
                reference,
                0.0,
                path,
                data,
                {"audio_suffix": suffix},
            )
            with tempfile.TemporaryDirectory(prefix="vietspeech_probe_") as temp:
                try:
                    candidate.duration_seconds = _probe_duration(_materialize_audio(candidate, Path(temp)))
                except Exception:
                    rejected["decode_error"] += 1
                    continue
            yield candidate
    except Exception as exc:
        message = str(exc).lower()
        if any(word in message for word in ("gated", "authorized", "authentication", "401", "403")):
            raise RuntimeError("VietSpeech access is gated. Accept the dataset conditions and set HF_TOKEN.") from exc
        raise


def _filter_candidates(candidates: Iterable[Candidate], rejected: Counter[str]) -> Iterator[Candidate]:
    seen_audio: set[str] = set()
    seen_speaker_text: set[tuple[str, str]] = set()
    for candidate in candidates:
        reference = candidate.reference_original
        if not reference.strip() or len(reference.strip()) < 2:
            rejected["reference_too_short"] += 1
            continue
        if not MIN_DURATION <= candidate.duration_seconds <= MAX_DURATION:
            rejected["duration_out_of_range"] += 1
            continue
        audio_key = candidate.source_key
        pair = (candidate.speaker_id or "", reference)
        if audio_key in seen_audio:
            rejected["duplicate_audio"] += 1
            continue
        if pair in seen_speaker_text:
            rejected["duplicate_speaker_reference"] += 1
            continue
        seen_audio.add(audio_key)
        seen_speaker_text.add(pair)
        yield candidate


def _balanced_select(
    candidates: list[Candidate], target_seconds: float, seed: int, max_samples: int | None
) -> list[Candidate]:
    rng = random.Random(seed)
    speakers: dict[str, list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        speakers[candidate.speaker_id or "__unknown__"].append(candidate)
    for values in speakers.values():
        rng.shuffle(values)
    speaker_order = sorted(speakers)
    rng.shuffle(speaker_order)
    queues = {speaker: deque(speakers[speaker]) for speaker in speaker_order}
    selected: list[Candidate] = []
    total = 0.0
    while queues and total < target_seconds:
        progressed = False
        for speaker in list(speaker_order):
            queue = queues.get(speaker)
            if not queue:
                queues.pop(speaker, None)
                continue
            candidate = queue.popleft()
            selected.append(candidate)
            total += candidate.duration_seconds
            progressed = True
            if max_samples is not None and len(selected) >= max_samples:
                return selected
            if total >= target_seconds:
                return selected
        if not progressed:
            break
    return selected


def _read_existing() -> dict[str, dict[str, Any]]:
    if not SELECTED_MANIFEST.is_file():
        return {}
    records = {}
    for line in SELECTED_MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            records[record["sample_id"]] = record
    return records


def _source_iterator(source: str, args: argparse.Namespace, rejected: Counter[str]) -> Iterable[Candidate]:
    if source == "fleurs":
        if args.fleurs_parquet:
            parquet_path = args.fleurs_parquet.expanduser().resolve()
            if not parquet_path.is_file():
                raise RuntimeError(f"Local FLEURS parquet does not exist: {parquet_path}")
            # Belt and braces: this path reads the parquet with pyarrow and never imports
            # `datasets`, but the offline switches make an accidental hub call fail loudly
            # instead of silently redownloading FLEURS.
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("HF_DATASETS_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            return _local_fleurs_candidates(parquet_path, rejected, args.fleurs_reference_field)
        return _fleurs_candidates(rejected)
    if source == "vietspeech":
        return _vietspeech_candidates(rejected)
    if source == "common_voice":
        root = _discover_root(args.common_voice_root, ("common_voice", "common_voice_vi", "cv-corpus-26.0-2026-vi"))
        if root is None:
            raise RuntimeError("Common Voice 26.0 Vietnamese is not local; pass --common-voice-root PATH")
        return _common_voice_candidates(root, rejected)
    root = _discover_root(args.vivos_root, ("vivos", "VIVOS"))
    if root is None:
        raise RuntimeError("VIVOS is not local; download the official corpus and pass --vivos-root PATH")
    return _vivos_candidates(root, rejected)


def _stats(records: list[dict[str, Any]]) -> dict[str, float | int]:
    durations = [float(record["duration_seconds"]) for record in records]
    if not durations:
        return {"count": 0, "hours": 0.0, "min": 0.0, "median": 0.0, "mean": 0.0, "max": 0.0}
    return {
        "count": len(durations),
        "hours": sum(durations) / 3600,
        "min": min(durations),
        "median": statistics.median(durations),
        "mean": statistics.mean(durations),
        "max": max(durations),
    }


def run(args: argparse.Namespace) -> int:
    for directory in (
        *[DATA_ROOT / source for source in SOURCE_ORDER],
        SELECTED_DIR,
        MANIFEST_DIR,
        DATA_ROOT / "phowhisper_output",
    ):
        directory.mkdir(parents=True, exist_ok=True)
    sources = SOURCE_ORDER if args.source == "all" else (args.source,)
    existing = _read_existing() if args.resume else {}
    all_records = list(existing.values()) if args.resume else []
    summaries: dict[str, Any] = {}
    failures: dict[str, str] = {}

    for source in sources:
        rejected: Counter[str] = Counter()
        candidates: list[Candidate] = []
        try:
            iterator = _filter_candidates(_source_iterator(source, args, rejected), rejected)
            for candidate in iterator:
                candidates.append(candidate)
                if len(candidates) >= args.inspect_limit:
                    break
        except Exception as exc:
            failures[source] = str(exc)
            print(f"{source:14}: unavailable — {exc}")
            continue
        target = min(TARGET_SECONDS[source], args.test_seconds or TARGET_SECONDS[source])
        selected = _balanced_select(candidates, target, args.seed, args.max_samples_per_source)
        if source == "fleurs" and args.fleurs_parquet and not args.dry_run:
            _hydrate_local_fleurs_audio(selected, args.fleurs_parquet.expanduser().resolve())
        summaries[source] = {
            "candidates_inspected": len(candidates),
            "estimated_selected_samples": len(selected),
            "estimated_hours": sum(item.duration_seconds for item in selected) / 3600,
            "rejected": dict(rejected),
        }
        print(
            f"{source:14}: candidates={len(candidates):5d} selected={len(selected):5d} "
            f"duration={sum(item.duration_seconds for item in selected) / 3600:.3f}h"
        )
        if args.dry_run:
            continue
        source_records = []
        for candidate in selected:
            sample_id = _sample_id(candidate)
            relative = Path("Finetune/curator_finetune/data/public_v1/selected") / source / f"{sample_id}.flac"
            output = REPO_ROOT / relative
            if args.resume and sample_id in existing and output.is_file():
                source_records.append(existing[sample_id])
                continue
            try:
                _package(candidate, output)
            except Exception:
                rejected["package_error"] += 1
                continue
            record = {
                "sample_id": sample_id,
                "source": source,
                "source_split": candidate.source_split,
                "speaker_id": candidate.speaker_id,
                "audio_path": relative.as_posix(),
                "duration_seconds": round(candidate.duration_seconds, 6),
                "reference_original": candidate.reference_original,
                "reference_normalized_for_eval": (
                    (candidate.metadata or {}).get("reference_normalized_for_eval")
                    or _normalize_for_eval(candidate.reference_original)
                ),
                "license": LICENSES[source],
                "source_key": candidate.source_key,
                "source_metadata": candidate.metadata or {},
            }
            source_records.append(record)
        all_records = [record for record in all_records if record["source"] != source]
        all_records.extend(source_records)
        summaries[source]["rejected"] = dict(rejected)

    if args.dry_run:
        print(json.dumps({"dry_run": True, "sources": summaries, "failures": failures}, ensure_ascii=False, indent=2))
        return 0 if summaries else 2

    all_records.sort(key=lambda record: (SOURCE_ORDER.index(record["source"]), record["sample_id"]))
    if len({record["sample_id"] for record in all_records}) != len(all_records):
        raise RuntimeError("duplicate sample_id detected")
    SELECTED_MANIFEST.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in all_records), encoding="utf-8"
    )
    grouped = {source: [record for record in all_records if record["source"] == source] for source in SOURCE_ORDER}
    manifest = {
        "version": "public_curator_v1",
        "seed": args.seed,
        "target_duration_hours": {source: seconds / 3600 for source, seconds in TARGET_SECONDS.items()},
        "actual_duration_hours": {source: _stats(records)["hours"] for source, records in grouped.items()},
        "total_duration_hours": sum(float(record["duration_seconds"]) for record in all_records) / 3600,
        "sample_counts": {source: len(records) for source, records in grouped.items()},
        "speaker_counts": {
            source: len({record["speaker_id"] for record in records if record["speaker_id"]})
            for source, records in grouped.items()
        },
        "rejected_counts": {source: summaries.get(source, {}).get("rejected", {}) for source in SOURCE_ORDER},
        "duration_statistics_seconds": {source: _stats(records) for source, records in grouped.items()},
        "licenses": LICENSES,
        "source_failures": failures,
        "source_ready_status": {
            source: (
                "SOURCE_READY"
                if grouped[source]
                else "SOURCE_BLOCKED_EXTERNAL_ACCESS"
                if source in failures
                else "SOURCE_DATA_FAIL"
            )
            for source in SOURCE_ORDER
        },
        "stage_a_complete": all(bool(grouped[source]) for source in SOURCE_ORDER),
        "created_at": datetime.now(UTC).isoformat(),
        "stage_a_only": True,
        "phowhisper_run": False,
    }
    DATASET_MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote {len(all_records)} samples to {SELECTED_MANIFEST.relative_to(REPO_ROOT)}")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("all", *SOURCE_ORDER), default="all")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--common-voice-root")
    parser.add_argument("--vivos-root")
    parser.add_argument(
        "--fleurs-parquet",
        type=Path,
        help="Local FLEURS vi_vn train parquet; when set, Hugging Face network/streaming is bypassed",
    )
    parser.add_argument(
        "--fleurs-reference-field",
        choices=("raw_transcription", "transcription"),
        default="raw_transcription",
        help=(
            "Local-parquet reference_original column. `raw_transcription` keeps official "
            "casing and punctuation, which the Curator target requires; `transcription` is "
            "the lowercased unpunctuated ASR-scoring form. Both are always recorded."
        ),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--inspect-limit", type=int, default=5000, help="Maximum qualified candidates inspected per source"
    )
    parser.add_argument("--max-samples-per-source", type=int, help="Safety cap for a small Stage-A test subset")
    parser.add_argument("--test-seconds", type=float, help="Temporary per-source duration cap for a small test subset")
    args = parser.parse_args()
    if args.inspect_limit <= 0 or (args.max_samples_per_source is not None and args.max_samples_per_source <= 0):
        parser.error("limits must be positive")
    if args.test_seconds is not None and args.test_seconds <= 0:
        parser.error("--test-seconds must be positive")
    return args


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
