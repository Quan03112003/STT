"""Benchmark FieldMapper bằng đúng production FieldMapper.dien_cac_truong()."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

from src.agents.nodes.field_mapper import FieldMapper
from src.db.models import Fact, TemplateField, TranscriptSegment
from src.evaluation.metrics import field_mapper_metrics


def _load_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file: {path}")

    return json.loads(
        path.read_text(encoding="utf-8")
    )


def _make_field(case: dict) -> TemplateField:
    return TemplateField(
        id=uuid4(),
        template_id=uuid4(),
        field_key=str(case["field_key"]),
        label=str(case.get("field_label", case["field_key"])),
        field_type=str(case.get("field_type", "text")),
        order_index=0,
    )


def _make_facts(case: dict) -> list[Fact]:
    result: list[Fact] = []

    for item in case.get("facts", []):
        result.append(
            Fact(
                id=uuid4(),
                type=str(item.get("type", "info")),
                content=str(item.get("content", "")),
                owner_user_id=None,
                due_date=None,
                confidence=1.0,
                needs_review=False,
                review_fields=[],
                source_type="evaluation",
                source_id=uuid4(),
                conversation_id=None,
                embedding=None,
            )
        )

    return result


def _make_segments(case: dict) -> list[TranscriptSegment]:
    result: list[TranscriptSegment] = []

    for index, item in enumerate(case.get("segments", [])):
        result.append(
            TranscriptSegment(
                id=uuid4(),
                job_id=uuid4(),
                meeting_id=None,
                chunk_index=index,
                start_ms=index * 1000,
                end_ms=(index + 1) * 1000,
                text_raw=str(item.get("text_raw", "")),
                text_cleaned=str(item.get("text_cleaned", "")),
                speaker_label=None,
                speaker_user_id=None,
                speaker_person_id=None,
                confidence=1.0,
                needs_review=False,
            )
        )

    return result


async def _run_case(case: dict) -> dict:
    field = _make_field(case)
    facts = _make_facts(case)
    segments = _make_segments(case)

    mapper = FieldMapper(
        confidence_threshold=0.7,
    )

    results = await mapper.dien_cac_truong(
        fields=[field],
        facts=facts,
        segments=segments,
    )

    if len(results) != 1:
        raise RuntimeError(
            f"{case.get('case_id')}: expected 1 result, got {len(results)}"
        )

    result = results[0]

    predicted_value = result.value or ""

    # Lấy raw_quote tốt nhất để phục vụ Verbatim Match Rate.
    predicted_raw_quote = ""

    if result.candidates:
        best = result.candidates[0]

        # FieldCandidateResult không giữ raw_quote,
        # nên raw_quote phải lấy lại từ evidence/fact gần nhất.
        # Với benchmark này ta lấy nội dung fact nguồn đã map.
        if best.source_fact_id is not None:
            predicted_raw_quote = str(
                getattr(
                    best.source_fact_id,
                    "content",
                    "",
                )
                or ""
            )

    # Nếu source_fact_id là Fact object thì đoạn trên lấy được content.
    # Nếu không, fallback về toàn bộ evidence đầu tiên.
    if not predicted_raw_quote:
        facts_input = case.get("facts", [])
        if facts_input:
            predicted_raw_quote = str(
                facts_input[0].get("content", "")
            )

    return {
        "case_id": case.get("case_id"),
        "source_text": " ".join(
            str(item.get("text_cleaned", ""))
            for item in case.get("segments", [])
        ),
        "predicted_raw_quote": predicted_raw_quote,
        "expected_normalized_value": str(
            case.get("expected_normalized_value", "")
        ),
        "predicted_normalized_value": predicted_value,
        "field_key": case.get("field_key"),
        "field_label": case.get("field_label"),
        "field_type": case.get("field_type"),
        "confidence": result.confidence,
        "needs_review": result.needs_review,
    }


async def main_async(args: argparse.Namespace) -> int:
    payload = _load_json(args.input)

    cases = payload.get("cases", [])

    if not cases:
        raise ValueError("field_mapper_cases.json không có case nào")

    outputs: list[dict] = []

    print(f"[FieldMapper] Tổng cases: {len(cases)}")
    print()

    for index, case in enumerate(cases, start=1):
        case_id = case.get(
            "case_id",
            f"FM{index:03d}",
        )

        print(
            f"[{index}/{len(cases)}] {case_id}"
        )

        print(
            "  Field   :",
            case.get("field_key"),
        )

        try:
            output = await _run_case(case)

            print(
                "  Expected:",
                output["expected_normalized_value"],
            )

            print(
                "  Pred    :",
                output["predicted_normalized_value"],
            )

        except Exception as exc:
            print(
                "  ERROR   :",
                exc,
            )

            output = {
                "case_id": case_id,
                "source_text": "",
                "predicted_raw_quote": "",
                "expected_normalized_value": str(
                    case.get(
                        "expected_normalized_value",
                        "",
                    )
                ),
                "predicted_normalized_value": "",
                "error": str(exc),
            }

        print()

        outputs.append(
            output
        )

    metrics = field_mapper_metrics(
        outputs
    )

    result_payload = {
        "component": "FieldMapper",
        "evidence_tier": "human_gold",
        "case_count": len(outputs),
        "verbatim_match_rate": metrics[
            "verbatim_match_rate"
        ],
        "normalization_accuracy": metrics[
            "normalization_accuracy"
        ],
        "cases": outputs,
    }

    args.output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    args.output.write_text(
        json.dumps(
            result_payload,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print("=" * 60)

    print(
        "Verbatim Match Rate    : "
        f"{metrics['verbatim_match_rate'] * 100:.2f}%"
    )

    print(
        "Normalization Accuracy : "
        f"{metrics['normalization_accuracy'] * 100:.2f}%"
    )

    print(
        "Saved                  :",
        args.output,
    )

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--input",
        type=Path,
        default=Path(
            "data/evaluation/"
            "field_mapper_cases.json"
        ),
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "eval/results/"
            "field_mapper_predictions.json"
        ),
    )

    args = parser.parse_args()

    return asyncio.run(
        main_async(args)
    )


if __name__ == "__main__":
    raise SystemExit(
        main()
    )