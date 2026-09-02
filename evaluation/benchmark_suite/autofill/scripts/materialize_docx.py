#!/usr/bin/env python3
"""Materialize DOCX outputs from durable AutoFill record predictions without new LLM calls."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from docx import Document

from evaluation.benchmark_suite.autofill.scripts.run_benchmark import _convert_template
from src.agents.nodes.placeholder_scanner import PlaceholderPosition
from src.services.document_exporter import DocumentExporter


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--golden", type=Path, required=True)
    parser.add_argument("--package-root", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    golden = {
        row.get("record_id") or row.get("case_id"): row
        for row in (
            json.loads(line)
            for line in args.golden.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    predictions = [
        json.loads(line)
        for line in args.predictions.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    artifacts = []
    for prediction in predictions:
        record_id = prediction["record_id"]
        record = golden[record_id]
        original = (args.package_root / record["template"]["source_file"]).read_bytes()
        parsed = []
        for row in prediction["template_parser"]["fields"]:
            position = row.get("vi_tri")
            parsed.append(
                SimpleNamespace(
                    **{
                        **row,
                        "vi_tri": PlaceholderPosition(**position) if position else None,
                    }
                )
            )
        converted = _convert_template(original, parsed)
        values = {
            field.field_key: (
                prediction.get("e2e", {}).get(field.field_key, {}).get("value") or ""
            )
            for field in parsed
        }
        field_types = {field.field_key: field.field_type for field in parsed}
        exported = DocumentExporter().xuat_docx(
            converted,
            values,
            field_types=field_types,
            la_ban_nhap=any(
                row.get("needs_review") for row in prediction.get("e2e", {}).values()
            ),
        )
        output = args.output_dir / f"{record_id}.docx"
        output.write_bytes(exported)
        Document(output)
        artifacts.append(
            {
                "record_id": record_id,
                "path": str(output),
                "sha256": hashlib.sha256(exported).hexdigest(),
                "bytes": len(exported),
                "opens_successfully": True,
            }
        )
    manifest = args.output_dir / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": "autofill_generated_docx_manifest_v1",
                "count": len(artifacts),
                "artifacts": artifacts,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"materialized={len(artifacts)} manifest={manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
