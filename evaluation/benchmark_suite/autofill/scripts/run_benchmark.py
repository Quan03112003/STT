#!/usr/bin/env python3
"""Benchmark production TemplateParser, FieldMapper, MinutesFieldResolver and AutoFill E2E."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import uuid
from collections import Counter
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from docx import Document

from src.agents.nodes.field_mapper import FieldMapper
from src.agents.nodes.template_parser import ParsedField, TemplateFieldParser
from src.db.enums import FactType
from src.db.models import Fact, TemplateField, TranscriptSegment
from src.services.document_exporter import DocumentExporter
from src.services.minutes_field_resolver import MinutesFieldResolver
from src.services.template_jinja_converter import chuyen_sang_jinja, chuyen_sang_jinja_theo_vi_tri

NAMESPACE = uuid.UUID("0ca31e66-a164-42a9-a72b-5a40c20b7ac1")
ACTIONS = ("AUTO_FILL", "REVIEW", "EMPTY")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_commit() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            rows.append(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no}: {exc}") from exc
    return rows


def _append(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return uuid.uuid5(NAMESPACE, value)


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _action(value: str | None, needs_review: bool) -> str:
    if value is None or not str(value).strip():
        return "EMPTY"
    return "REVIEW" if needs_review else "AUTO_FILL"


def _make_field(row: dict[str, Any], template_id: uuid.UUID) -> TemplateField:
    field = row["field"]
    return TemplateField(
        id=_uuid(row["gold_field_id"]),
        template_id=template_id,
        field_key=field["field_key"],
        label=field["label"],
        field_type=field["field_type"],
        detected_by="jinja" if field.get("detected_by") == "jinja" else "heuristic",
        vai_goi_y=field.get("vai_goi_y"),
        order_index=int(field["order_index"]),
    )


def _objects(record: dict[str, Any]) -> tuple[Any, list[Fact], list[TranscriptSegment], dict[uuid.UUID, str]]:
    meeting = record["meeting"]
    source_id = _uuid(meeting["source_id"])
    created_at = datetime.fromisoformat(meeting["created_at"]) if meeting.get("created_at") else None
    job = SimpleNamespace(
        id=source_id,
        title=meeting["title"],
        overview=meeting.get("overview") or "",
        created_at=created_at,
        duration_sec=round(float(meeting.get("total_duration_sec") or 0)),
    )
    facts: list[Fact] = []
    names: dict[uuid.UUID, str] = {}
    for row in meeting.get("gold_facts", []):
        owner_id = _uuid(row["owner_user_id"]) if row.get("owner_user_id") else None
        if owner_id and row.get("owner_name"):
            names[owner_id] = row["owner_name"]
        facts.append(
            Fact(
                id=_uuid(row["gold_fact_id"]),
                type=FactType(row["type"]),
                content=row["content"],
                owner_user_id=owner_id,
                due_date=date.fromisoformat(row["due_date"]) if row.get("due_date") else None,
                confidence=float(row.get("confidence", 1.0)),
                needs_review=bool(row.get("needs_review", False)),
                review_fields=list(row.get("review_fields", [])),
                source_type="audio_job",
                source_id=source_id,
                conversation_id=None,
                embedding=None,
            )
        )
    segments: list[TranscriptSegment] = []
    for index, item in enumerate(
        segment for block in meeting.get("blocks", []) for segment in block.get("segments", [])
    ):
        speaker_id = _uuid(item["speaker_user_id"]) if item.get("speaker_user_id") else None
        if speaker_id and item.get("speaker_label"):
            names[speaker_id] = item["speaker_label"]
        segments.append(
            TranscriptSegment(
                id=_uuid(item.get("transcript_segment_id") or item["segment_id"]),
                job_id=source_id,
                meeting_id=None,
                chunk_index=index,
                start_ms=int(item["start_ms"]),
                end_ms=int(item["end_ms"]),
                text_raw=item.get("text_raw", ""),
                text_cleaned=item.get("text_cleaned", ""),
                speaker_label=item.get("speaker_label"),
                speaker_user_id=speaker_id,
                speaker_person_id=None,
                confidence=1.0,
                needs_review=False,
            )
        )
    return job, facts, segments, names


def _result_dict(result: Any, fact_id_to_gold: dict[uuid.UUID, str], facts_by_id: dict[uuid.UUID, Fact]) -> dict[str, Any]:
    source_ids: set[str] = set()
    if result.source_fact_id in fact_id_to_gold:
        source_ids.add(fact_id_to_gold[result.source_fact_id])
    value_norm = _norm(result.value)
    for fact_id, fact in facts_by_id.items():
        if value_norm and _norm(fact.content) in value_norm:
            source_ids.add(fact_id_to_gold[fact_id])
    return {
        "field_key": result.field_key,
        "value": result.value,
        "needs_review": result.needs_review,
        "action": _action(result.value, result.needs_review),
        "confidence": result.confidence,
        "evidence_strength": getattr(result.evidence_strength, "value", str(result.evidence_strength)),
        "reason_code": getattr(result.reason_code, "value", str(result.reason_code)),
        "source_gold_fact_ids": sorted(source_ids),
    }


def _parser_route(parsed: list[ParsedField]) -> str:
    if any(field.detected_by == "jinja" for field in parsed):
        return "jinja"
    if any(field.vi_tri is not None for field in parsed):
        return "minutes_section_scanner"
    return "placeholder_scanner"


def _parsed_field_dict(field: ParsedField) -> dict[str, Any]:
    """Serialize the production slot-based value object without assuming ``__dict__``."""

    position = field.vi_tri
    if position is not None and is_dataclass(position):
        position = asdict(position)
    return {
        "field_key": field.field_key,
        "label": field.label,
        "field_type": field.field_type,
        "order_index": field.order_index,
        "detected_by": field.detected_by,
        "vai_goi_y": field.vai_goi_y,
        "hit_index": field.hit_index,
        "vi_tri": position,
    }


def _convert_template(original: bytes, parsed: list[ParsedField]) -> bytes:
    if any(field.detected_by == "jinja" for field in parsed):
        return original
    multiline = {field.field_key for field in parsed if field.field_type == "list"}
    positions = [(field.vi_tri, field.field_key) for field in parsed if field.vi_tri is not None]
    if positions:
        return chuyen_sang_jinja_theo_vi_tri(original, positions, khoa_nhieu_dong=multiline) or original
    hits = {field.hit_index: field.field_key for field in parsed if field.hit_index is not None}
    return chuyen_sang_jinja(original, hits, khoa_nhieu_dong=multiline) or original


def _document_shape(data: bytes) -> dict[str, Any]:
    from io import BytesIO

    doc = Document(BytesIO(data))
    return {
        "paragraphs": len(doc.paragraphs),
        "tables": [[len(table.rows), max((len(row.cells) for row in table.rows), default=0)] for table in doc.tables],
        "sections": [
            [section.page_width, section.page_height, section.left_margin, section.right_margin]
            for section in doc.sections
        ],
    }


def _doc_text(data: bytes) -> str:
    from io import BytesIO

    doc = Document(BytesIO(data))
    return "\n".join(
        [paragraph.text for paragraph in doc.paragraphs]
        + [cell.text for table in doc.tables for row in table.rows for cell in row.cells]
    )


def _render_check(data: bytes) -> tuple[bool, str | None]:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return False, "soffice/libreoffice unavailable"
    with tempfile.TemporaryDirectory(prefix="vina-autofill-") as directory:
        root = Path(directory)
        source = root / "output.docx"
        source.write_bytes(data)
        process = subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(root), str(source)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        pdf = root / "output.pdf"
        return process.returncode == 0 and pdf.exists() and pdf.stat().st_size > 0, (process.stderr.strip() or None)


async def _run_record(record: dict[str, Any], package_root: Path) -> dict[str, Any]:
    template_path = package_root / record["template"]["source_file"]
    original = template_path.read_bytes()
    started = time.perf_counter()
    parsed = await TemplateFieldParser().phan_tich(original)
    parser_ms = (time.perf_counter() - started) * 1000
    template_id = _uuid(record["template"]["template_id"])
    gold_fields = [_make_field(row, template_id) for row in record["gold_fields"]]
    job, facts, segments, names = _objects(record)
    fact_id_to_gold = {_uuid(row["gold_fact_id"]): row["gold_fact_id"] for row in record["meeting"]["gold_facts"]}
    facts_by_id = {fact.id: fact for fact in facts}

    resolver = MinutesFieldResolver(
        job=job,
        facts=facts,
        segments=segments,
        summary_items=[],
        ten_nguoi=names,
        trich_dan=[],
    )
    started = time.perf_counter()
    resolver_results, _ = resolver.giai_quyet(gold_fields)
    resolver_ms = (time.perf_counter() - started) * 1000
    resolver_by_key = {
        result.field_key: _result_dict(result, fact_id_to_gold, facts_by_id)
        for result in resolver_results
    }

    production_fields = [
        TemplateField(
            id=uuid.uuid5(NAMESPACE, f"{record['template']['template_id']}:{field.field_key}"),
            template_id=template_id,
            field_key=field.field_key,
            label=field.label,
            field_type=field.field_type,
            detected_by=field.detected_by,
            vai_goi_y=field.vai_goi_y,
            order_index=field.order_index,
        )
        for field in parsed
    ]
    e2e_resolver, leftovers = resolver.giai_quyet(production_fields)
    started = time.perf_counter()
    mapped = await FieldMapper(confidence_threshold=0.7).dien_cac_truong(leftovers, facts, segments)
    mapper_ms = (time.perf_counter() - started) * 1000
    mapped_by_key = {
        result.field_key: _result_dict(result, fact_id_to_gold, facts_by_id) for result in mapped
    }
    e2e_by_key = {
        result.field_key: _result_dict(result, fact_id_to_gold, facts_by_id)
        for result in e2e_resolver
    }
    e2e_by_key.update(mapped_by_key)

    converted = _convert_template(original, parsed)
    values = {field.field_key: (e2e_by_key.get(field.field_key, {}).get("value") or "") for field in parsed}
    field_types = {field.field_key: field.field_type for field in parsed}
    exported = DocumentExporter().xuat_docx(
        converted,
        values,
        field_types=field_types,
        la_ban_nhap=any(row.get("needs_review") for row in e2e_by_key.values()),
    )
    opened = True
    open_error = None
    try:
        rendered_shape = _document_shape(exported)
    except Exception as exc:
        opened = False
        open_error = str(exc)
        rendered_shape = {}
    rendered, render_error = _render_check(exported) if opened else (False, open_error)
    text = _doc_text(exported) if opened else ""
    nonempty_expected = [
        row["expected"]["filled_field"]["value"]
        for row in record["gold_fields"]
        if row["expected"]["filled_field"]["value"]
    ]
    placed = sum(_norm(value) in _norm(text) for value in nonempty_expected)
    remaining_placeholders = len(re.findall(r"{{\s*[^}]+\s*}}", text))
    return {
        "record_id": record.get("record_id") or record.get("case_id") or record["meeting"]["source_id"] + ":" + record["template"]["template_id"],
        "meeting_id": record["meeting"]["source_id"],
        "template_id": record["template"]["template_id"],
        "status": "ok",
        "latency_ms": {"template_parser": round(parser_ms, 3), "minutes_resolver": round(resolver_ms, 3), "field_mapper": round(mapper_ms, 3)},
        "template_parser": {
            "predicted_route": _parser_route(parsed),
            "expected_route": record["template"]["expected_parser_route"],
            "fields": [_parsed_field_dict(field) for field in parsed],
        },
        "minutes_resolver": resolver_by_key,
        "field_mapper": mapped_by_key,
        "e2e": e2e_by_key,
        "document": {
            "opens_successfully": opened,
            "renders_successfully": rendered,
            "render_error": render_error,
            "shape_preserved": _document_shape(converted) == rendered_shape if opened else False,
            "correct_field_placement_count": placed,
            "nonempty_expected_count": len(nonempty_expected),
            "remaining_placeholders": remaining_placeholders,
        },
    }


def _run_resolver_record(record: dict[str, Any]) -> dict[str, Any]:
    """Run only the production deterministic resolver; never invokes an external model."""

    template_id = _uuid(record["template"]["template_id"])
    gold_fields = [_make_field(row, template_id) for row in record["gold_fields"]]
    job, facts, segments, names = _objects(record)
    fact_id_to_gold = {
        _uuid(row["gold_fact_id"]): row["gold_fact_id"]
        for row in record["meeting"]["gold_facts"]
    }
    facts_by_id = {fact.id: fact for fact in facts}
    resolver = MinutesFieldResolver(
        job=job,
        facts=facts,
        segments=segments,
        summary_items=[],
        ten_nguoi=names,
        trich_dan=[],
    )
    started = time.perf_counter()
    results, _ = resolver.giai_quyet(gold_fields)
    record_id = (
        record.get("record_id")
        or record.get("case_id")
        or record["meeting"]["source_id"] + ":" + record["template"]["template_id"]
    )
    return {
        "record_id": record_id,
        "meeting_id": record["meeting"]["source_id"],
        "template_id": record["template"]["template_id"],
        "status": "ok",
        "mode": "deterministic_only",
        "latency_ms": {"minutes_resolver": round((time.perf_counter() - started) * 1000, 3)},
        "minutes_resolver": {
            result.field_key: _result_dict(result, fact_id_to_gold, facts_by_id)
            for result in results
        },
    }


def _safe_div(a: int | float, b: int | float) -> float:
    return float(a / b) if b else 0.0


def _classification_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    confusion = Counter((row["expected_action"], row["predicted_action"]) for row in rows)
    per_class = {}
    for action in ACTIONS:
        tp = confusion[action, action]
        fp = sum(confusion[other, action] for other in ACTIONS if other != action)
        fn = sum(confusion[action, other] for other in ACTIONS if other != action)
        precision = _safe_div(tp, tp + fp)
        recall = _safe_div(tp, tp + fn)
        per_class[action] = {"precision": precision, "recall": recall, "f1": _safe_div(2 * precision * recall, precision + recall), "support": tp + fn}
    return {
        "action_accuracy": _safe_div(sum(row["expected_action"] == row["predicted_action"] for row in rows), len(rows)),
        "action_macro_f1": sum(per_class[action]["f1"] for action in ACTIONS) / len(ACTIONS),
        "per_action": per_class,
    }


def _field_rows(records: list[dict[str, Any]], outputs: dict[str, dict[str, Any]], layer: str, resolver_filter: str | None = None) -> list[dict[str, Any]]:
    rows = []
    for record in records:
        record_id = record.get("record_id") or record.get("case_id") or record["meeting"]["source_id"] + ":" + record["template"]["template_id"]
        predicted = outputs[record_id].get(layer, {})
        for gold in record["gold_fields"]:
            if resolver_filter and gold["expected"]["resolver"] != resolver_filter:
                continue
            expected = gold["expected"]["filled_field"]
            got = predicted.get(gold["field"]["field_key"], {})
            rows.append(
                {
                    "record_id": record_id,
                    "gold_field_id": gold["gold_field_id"],
                    "field_key": gold["field"]["field_key"],
                    "field_type": gold["field"]["field_type"],
                    "expected_action": expected["action"],
                    "predicted_action": got.get("action", "EMPTY"),
                    "expected_value": expected.get("value"),
                    "predicted_value": got.get("value"),
                    "expected_source_fact_ids": expected.get("source_gold_fact_ids", []),
                    "predicted_source_fact_ids": got.get("source_gold_fact_ids", []),
                    "reason_code": got.get("reason_code"),
                }
            )
    return rows


def _value_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    expected_nonempty = [row for row in rows if row["expected_action"] != "EMPTY"]
    auto = [row for row in rows if row["predicted_action"] == "AUTO_FILL"]
    wrong_auto = [row for row in auto if row["expected_action"] != "AUTO_FILL" or _norm(row["predicted_value"]) != _norm(row["expected_value"])]
    review_to_auto = [row for row in rows if row["expected_action"] == "REVIEW" and row["predicted_action"] == "AUTO_FILL"]
    unsupported = [row for row in rows if row["predicted_action"] != "EMPTY" and row["expected_action"] == "EMPTY"]
    result = _classification_metrics(rows)
    result.update(
        {
            "exact_value_accuracy": _safe_div(sum(row["predicted_value"] == row["expected_value"] for row in rows), len(rows)),
            "normalized_value_accuracy": _safe_div(sum(_norm(row["predicted_value"]) == _norm(row["expected_value"]) for row in rows), len(rows)),
            "nonempty_value_accuracy": _safe_div(sum(_norm(row["predicted_value"]) == _norm(row["expected_value"]) for row in expected_nonempty), len(expected_nonempty)),
            "auto_fill_coverage": _safe_div(len(auto), len(rows)),
            "review_rate": _safe_div(sum(row["predicted_action"] == "REVIEW" for row in rows), len(rows)),
            "empty_rate": _safe_div(sum(row["predicted_action"] == "EMPTY" for row in rows), len(rows)),
            "wrong_auto_fill_rate": _safe_div(len(wrong_auto), len(auto)),
            "wrong_auto_fill_count": len(wrong_auto),
            "review_to_auto_fill_violation_rate": _safe_div(len(review_to_auto), sum(row["expected_action"] == "REVIEW" for row in rows)),
            "unsupported_value_rate": _safe_div(len(unsupported), sum(row["predicted_action"] != "EMPTY" for row in rows)),
            "evidence_binding_accuracy": _safe_div(sum(set(row["predicted_source_fact_ids"]) == set(row["expected_source_fact_ids"]) for row in rows), len(rows)),
        }
    )
    return result


def _parser_metrics(records: list[dict[str, Any]], outputs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    gold_count = pred_count = matched = 0
    key_correct = type_correct = role_correct = role_support = 0
    route = Counter()
    for record in records:
        record_id = record.get("record_id") or record.get("case_id") or record["meeting"]["source_id"] + ":" + record["template"]["template_id"]
        output = outputs[record_id]["template_parser"]
        route[output["expected_route"], output["predicted_route"]] += 1
        gold = {row["field"]["field_key"]: row["field"] for row in record["gold_fields"]}
        pred = {row["field_key"]: row for row in output["fields"]}
        gold_count += len(gold)
        pred_count += len(pred)
        overlap = set(gold) & set(pred)
        matched += len(overlap)
        key_correct += len(overlap)
        for key in overlap:
            type_correct += pred[key]["field_type"] == gold[key]["field_type"]
            if gold[key].get("vai_goi_y"):
                role_support += 1
                role_correct += pred[key].get("vai_goi_y") == gold[key].get("vai_goi_y")
    precision = _safe_div(matched, pred_count)
    recall = _safe_div(matched, gold_count)
    return {
        "gold_fields": gold_count,
        "predicted_fields": pred_count,
        "field_detection_precision": precision,
        "field_detection_recall": recall,
        "field_detection_f1": _safe_div(2 * precision * recall, precision + recall),
        "field_key_exact_accuracy": _safe_div(key_correct, gold_count),
        "field_type_accuracy": _safe_div(type_correct, matched),
        "role_accuracy": _safe_div(role_correct, role_support) if role_support else None,
        "role_support": role_support,
        "parser_route_accuracy": _safe_div(sum(count for (expected, predicted), count in route.items() if expected == predicted), sum(route.values())),
        "route_confusion": {f"{expected}->{predicted}": count for (expected, predicted), count in route.items()},
    }


async def main_async(args: argparse.Namespace) -> int:
    records = _load_jsonl(args.golden)
    if args.max_records:
        records = records[: args.max_records]
    args.results.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "autofill_benchmark_run_v1",
        "golden_path": str(args.golden),
        "golden_sha256": _sha256(args.golden),
        "git_commit": _git_commit(),
        "records": len(records),
        "mode": "deterministic_only" if args.deterministic_only else "full_production",
        "policy": "frozen embedded facts/transcripts/templates; no refresh",
    }
    manifest_path = args.results / "manifest.json"
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
        raise RuntimeError("manifest mismatch; use a new results directory")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    prediction_path = args.results / "record_predictions.jsonl"
    existing = {row["record_id"]: row for row in _load_jsonl(prediction_path)} if prediction_path.exists() else {}
    for index, record in enumerate(records, 1):
        record_id = record.get("record_id") or record.get("case_id") or record["meeting"]["source_id"] + ":" + record["template"]["template_id"]
        if existing.get(record_id, {}).get("status") == "ok":
            continue
        print(f"AutoFill {index}/{len(records)}: {record_id}", flush=True)
        try:
            row = (
                _run_resolver_record(record)
                if args.deterministic_only
                else await _run_record(record, args.package_root)
            )
        except Exception as exc:
            row = {"record_id": record_id, "status": "error", "error_type": type(exc).__name__, "error": str(exc)}
        _append(prediction_path, row)
        existing[record_id] = row
    errors = [row for row in existing.values() if row.get("status") != "ok"]
    if errors:
        (args.results / "metrics.json").write_text(json.dumps({"status": "INCOMPLETE", "errors": errors}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 1

    if args.deterministic_only:
        resolver_rows = _field_rows(
            records, existing, "minutes_resolver", "minutes_field_resolver"
        )
        metrics = {
            "schema_version": "autofill_benchmark_metrics_v1",
            "status": "PARTIAL_DETERMINISTIC_ONLY",
            "records": len(records),
            "minutes_field_resolver": _value_metrics(resolver_rows),
            "blocked": {
                "template_parser": "BLOCKED_EXTERNAL_LLM_DATA_AUTHORIZATION",
                "field_mapper": "BLOCKED_EXTERNAL_LLM_DATA_AUTHORIZATION",
                "end_to_end": "BLOCKED_EXTERNAL_LLM_DATA_AUTHORIZATION",
            },
        }
        (args.results / "minutes_resolver_predictions.jsonl").write_text(
            "".join(
                json.dumps(row, ensure_ascii=False, default=str) + "\n"
                for row in resolver_rows
            ),
            encoding="utf-8",
        )
        failures = []
        for row in resolver_rows:
            wrong_auto = row["predicted_action"] == "AUTO_FILL" and (
                row["expected_action"] != "AUTO_FILL"
                or _norm(row["predicted_value"]) != _norm(row["expected_value"])
            )
            if wrong_auto:
                failures.append({"priority": 0, "label": "wrong_auto_fill", **row})
            elif row["predicted_action"] != row["expected_action"]:
                failures.append({"priority": 1, "label": "wrong_action", **row})
            elif _norm(row["predicted_value"]) != _norm(row["expected_value"]):
                failures.append({"priority": 2, "label": "wrong_value", **row})
            elif set(row["predicted_source_fact_ids"]) != set(
                row["expected_source_fact_ids"]
            ):
                failures.append({"priority": 3, "label": "wrong_evidence_binding", **row})
        failures.sort(key=lambda row: (row["priority"], row["record_id"], row["gold_field_id"]))
        (args.results / "failures.jsonl").write_text(
            "".join(
                json.dumps(row, ensure_ascii=False, default=str) + "\n"
                for row in failures
            ),
            encoding="utf-8",
        )
        (args.results / "metrics.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(metrics, ensure_ascii=False, indent=2))
        return 0

    parser_metrics = _parser_metrics(records, existing)
    resolver_rows = _field_rows(records, existing, "minutes_resolver", "minutes_field_resolver")
    mapper_rows = _field_rows(records, existing, "field_mapper", "field_mapper")
    e2e_rows = _field_rows(records, existing, "e2e")
    documents = [existing[row.get("record_id") or row.get("case_id") or row["meeting"]["source_id"] + ":" + row["template"]["template_id"]]["document"] for row in records]
    metrics = {
        "schema_version": "autofill_benchmark_metrics_v1",
        "records": len(records),
        "fields": len(e2e_rows),
        "template_parser": parser_metrics,
        "field_mapper": _value_metrics(mapper_rows),
        "minutes_field_resolver": _value_metrics(resolver_rows),
        "end_to_end": {
            **_value_metrics(e2e_rows),
            "field_precision": parser_metrics["field_detection_precision"],
            "field_recall": parser_metrics["field_detection_recall"],
            "field_f1": parser_metrics["field_detection_f1"],
            "correct_field_placement": _safe_div(sum(row["correct_field_placement_count"] for row in documents), sum(row["nonempty_expected_count"] for row in documents)),
            "remaining_placeholders": sum(row["remaining_placeholders"] for row in documents),
            "docx_open_success_rate": _safe_div(sum(row["opens_successfully"] for row in documents), len(documents)),
            "docx_render_success_rate": _safe_div(sum(row["renders_successfully"] for row in documents), len(documents)),
            "layout_preservation_rate": _safe_div(sum(row["shape_preserved"] for row in documents), len(documents)),
        },
    }
    failures = []
    for layer, rows in (("field_mapper", mapper_rows), ("minutes_field_resolver", resolver_rows), ("end_to_end", e2e_rows)):
        for row in rows:
            wrong_auto = row["predicted_action"] == "AUTO_FILL" and (row["expected_action"] != "AUTO_FILL" or _norm(row["predicted_value"]) != _norm(row["expected_value"]))
            if wrong_auto:
                failures.append({"priority": 0, "layer": layer, "label": "wrong_auto_fill", **row})
            elif row["predicted_action"] != row["expected_action"]:
                failures.append({"priority": 1, "layer": layer, "label": "wrong_action", **row})
            elif _norm(row["predicted_value"]) != _norm(row["expected_value"]):
                failures.append({"priority": 2, "layer": layer, "label": "wrong_value", **row})
            elif set(row["predicted_source_fact_ids"]) != set(row["expected_source_fact_ids"]):
                failures.append({"priority": 3, "layer": layer, "label": "wrong_evidence_binding", **row})
    failures.sort(key=lambda row: (row["priority"], row["record_id"], row["gold_field_id"]))
    for name, rows in (
        ("template_parser_predictions.jsonl", [existing[key]["template_parser"] | {"record_id": key} for key in existing]),
        ("field_mapper_predictions.jsonl", mapper_rows),
        ("minutes_resolver_predictions.jsonl", resolver_rows),
        ("e2e_predictions.jsonl", e2e_rows),
        ("failures.jsonl", failures),
    ):
        (args.results / name).write_text("".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in rows), encoding="utf-8")
    (args.results / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--golden", type=Path, required=True)
    parser.add_argument("--package-root", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--max-records", type=int)
    parser.add_argument("--deterministic-only", action="store_true")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
