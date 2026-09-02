#!/usr/bin/env python3
"""Validate Benchmark Suite JSON/JSONL, registry references, hashes and report anchors."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

SUITE = Path(__file__).resolve().parents[1]
REPO = SUITE.parents[1]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve(value: str) -> Path:
    candidate = SUITE / value
    return candidate if candidate.exists() else REPO / value


def main() -> int:
    errors: list[str] = []
    for path in SUITE.rglob("*.json"):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"invalid JSON {path}: {exc}")
    for path in SUITE.rglob("*.jsonl"):
        for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not raw.strip():
                continue
            try:
                json.loads(raw)
            except Exception as exc:
                errors.append(f"invalid JSONL {path}:{line_no}: {exc}")

    registry = json.loads((SUITE / "benchmark_registry.json").read_text(encoding="utf-8"))
    for name, component in registry["components"].items():
        for key in ("golden_path", "result_path", "report_path"):
            path = _resolve(component[key])
            if not path.exists():
                errors.append(f"{name}.{key} missing: {path}")
        golden = _resolve(component["golden_path"])
        if golden.exists() and _sha256(golden) != component["golden_sha256"]:
            errors.append(f"{name}: Golden SHA256 mismatch")
        for artifact in component.get("artifact_provenance", []):
            local = artifact.get("path")
            if local and not _resolve(local).exists():
                errors.append(f"{name}: generated artifact missing: {local}")

    report_anchors = {
        "fact_extractor/BENCHMARK.md": ["0.1165", "0.2892", "0.1661", "0.8835"],
        "autofill/BENCHMARK.md": ["0.7008", "0.2917", "0.4800 (24/50)", "0.4483"],
        "rag/BENCHMARK.md": ["0.9714", "0.3333", "RESUMABLE_EXTERNAL_QUOTA_BLOCKER"],
        "query_rewriter/BENCHMARK.md": ["0.9180", "0.9432"],
        "template_parser/BENCHMARK.md": ["1.0000", "0.6970", "0.9697", "0.9851"],
        "risk_assessor/BENCHMARK.md": ["1.0000", "0.4762", "0.8182"],
        "curator/BENCHMARK.md": ["0.0871", "0.0708", "SHADOW"],
    }
    for relative, anchors in report_anchors.items():
        text = (SUITE / relative).read_text(encoding="utf-8")
        for anchor in anchors:
            if anchor not in text:
                errors.append(f"{relative}: missing metric/status anchor {anchor!r}")

    if errors:
        print("Benchmark Suite validation FAILED")
        for error in errors:
            print(" -", error)
        return 1
    print(
        "Benchmark Suite validation OK: "
        f"{len(registry['components'])} components, JSON/JSONL valid, paths and hashes resolved"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
