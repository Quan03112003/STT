"""Assemble model predictions into one Evaluation Strategy input artifact."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _load(path: Path) -> dict:
    """Load JSON file."""
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file: {path}")

    return json.loads(
        path.read_text(
            encoding="utf-8"
        )
    )


def _segments(payload: dict) -> list[dict]:
    """Flatten tất cả segments từ các blocks."""
    return [
        segment
        for block in payload.get("blocks", [])
        for segment in block.get("segments", [])
    ]


def _evidence_cases(items: list[dict]) -> list[dict]:
    """Chuyển evidence của Analyst/FactExtractor thành evaluation cases."""
    return [
        {
            "segment_id": evidence["segment_id"],
            "quote": evidence["quote"],
        }
        for item in items
        for evidence in item.get("evidence", [])
        if evidence.get("segment_id")
        and evidence.get("quote")
    ]


# ============================================================
# HUMAN GROUND TRUTH
# ============================================================


def _load_human_reference(
    project_root: Path,
    stem: str,
) -> tuple[str, int, int]:
    """
    Load transcript Ground Truth do người review nhập.

    Expected path:
        data/evaluation/ground_truth/<stem>.json
    """
    path = (
        project_root
        / "data"
        / "evaluation"
        / "ground_truth"
        / f"{stem}.json"
    )

    if not path.exists():
        print(
            "[WARN] Không tìm thấy Ground Truth:",
            path,
        )
        return "", 0, 0

    payload = _load(path)
    segments = payload.get("segments", [])

    references: list[str] = []

    for segment in segments:
        reference = str(
            segment.get(
                "human_reference",
                "",
            )
        ).strip()

        if reference:
            references.append(reference)

    full_reference = " ".join(
        references
    ).strip()

    return (
        full_reference,
        len(references),
        len(segments),
    )


def _validate_ground_truth(
    labeled_count: int,
    total_count: int,
    stem: str,
) -> None:
    """Cảnh báo nếu Ground Truth chưa đầy đủ."""
    if total_count <= 0:
        print(
            f"[WARN] {stem}: "
            "Ground Truth không có segment."
        )
        return

    coverage = (
        labeled_count
        / total_count
    )

    print(
        f"[ground-truth] {stem}: "
        f"{labeled_count}/{total_count} segments "
        f"({coverage * 100:.2f}%)"
    )

    if labeled_count < total_count:
        print(
            "[WARN] Ground Truth chưa đầy đủ. "
            "WER hiện tại chỉ phản ánh "
            "các segment đã được label."
        )


# ============================================================
# QUERY REWRITER
# ============================================================


def _load_query_rewriter_cases(
    project_root: Path,
) -> list[dict]:
    """
    Load prediction thật của QueryRewriter.

    Expected:
        data/evaluation/query_rewriter_predictions.json
    """
    path = (
        project_root
        / "data"
        / "evaluation"
        / "query_rewriter_predictions.json"
    )

    if not path.exists():
        print(
            "[WARN] Không tìm thấy "
            "QueryRewriter predictions:",
            path,
        )
        return []

    payload = _load(path)

    cases = payload.get(
        "cases",
        [],
    )

    valid_cases: list[dict] = []

    for case in cases:
        rewritten_query = str(
            case.get(
                "rewritten_query",
                "",
            )
        ).strip()

        if not rewritten_query:
            continue

        valid_cases.append(
            {
                "case_id": (
                    case.get("case_id")
                ),
                "history": (
                    case.get(
                        "history",
                        "",
                    )
                ),
                "message": (
                    case.get(
                        "message",
                        "",
                    )
                ),
                "required_entities": (
                    case.get(
                        "required_entities",
                        [],
                    )
                ),
                "rewritten_query": (
                    rewritten_query
                ),
            }
        )

    print(
        "[QueryRewriter] Loaded "
        f"{len(valid_cases)} "
        "evaluation cases"
    )

    return valid_cases


# ============================================================
# CHAT RAG
# ============================================================


def _load_chat_rag_cases(
    project_root: Path,
) -> list[dict]:
    """
    Load prediction thật của ChatRAG.

    Expected:
        data/evaluation/chat_rag_predictions.json
    """
    path = (
        project_root
        / "data"
        / "evaluation"
        / "chat_rag_predictions.json"
    )

    if not path.exists():
        print(
            "[WARN] Không tìm thấy "
            "ChatRAG predictions:",
            path,
        )
        return []

    payload = _load(path)

    cases = payload.get(
        "cases",
        [],
    )

    valid_cases: list[dict] = []

    for case in cases:
        answer = str(
            case.get(
                "answer",
                "",
            )
        ).strip()

        if not answer:
            continue

        valid_cases.append(
            {
                "case_id": (
                    case.get("case_id")
                ),
                "question": (
                    case.get(
                        "question",
                        "",
                    )
                ),
                "facts_text": (
                    case.get(
                        "facts_text",
                        "",
                    )
                ),
                "allowed_fact_ids": (
                    case.get(
                        "allowed_fact_ids",
                        [],
                    )
                ),
                "answer": answer,
            }
        )

    print(
        "[ChatRAG] Loaded "
        f"{len(valid_cases)} "
        "evaluation cases"
    )

    return valid_cases


# ============================================================
# HIGHLIGHTER HUMAN LABELS
# ============================================================


def _load_highlighter_labels(
    project_root: Path,
    stem: str,
) -> dict[int, bool]:
    """
    Load human labels cho Highlighter.

    Expected:
        data/evaluation/highlighter_labels.json

    Format:
    {
      "cases": [
        {
          "meeting": "meeting_real_001",
          "highlight_index": 0,
          "human_semantically_complete": true
        }
      ]
    }
    """
    path = (
        project_root
        / "data"
        / "evaluation"
        / "highlighter_labels.json"
    )

    if not path.exists():
        print(
            "[WARN] Không tìm thấy "
            "Highlighter labels:",
            path,
        )
        return {}

    payload = _load(path)

    labels: dict[int, bool] = {}

    for case in payload.get(
        "cases",
        [],
    ):
        meeting = str(
            case.get(
                "meeting",
                "",
            )
        )

        if meeting != stem:
            continue

        index = case.get(
            "highlight_index"
        )

        value = case.get(
            "human_semantically_complete"
        )

        if (
            isinstance(index, int)
            and isinstance(value, bool)
        ):
            labels[index] = value

    print(
        f"[Highlighter] Loaded "
        f"{len(labels)} human labels "
        f"for {stem}"
    )

    return labels


# ============================================================
# MAIN
# ============================================================


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--stem",
        required=True,
        help=(
            "Tên dataset, "
            "ví dụ meeting_real_001"
        ),
    )

    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(
            "data/evaluation/predictions"
        ),
        help="Thư mục prediction",
    )

    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="File strategy JSON đầu ra",
    )

    args = parser.parse_args()

    project_root = (
        Path(__file__)
        .resolve()
        .parents[1]
    )

    # ========================================================
    # 1. LOAD MODEL PREDICTIONS
    # ========================================================

    base = (
        args.directory
        / args.stem
    )

    transcript_path = (
        base.with_suffix(
            ".transcript.json"
        )
    )

    curated_path = (
        base.with_suffix(
            ".curated.json"
        )
    )

    analyst_path = (
        base.with_suffix(
            ".analyst.json"
        )
    )

    facts_path = (
        base.with_suffix(
            ".facts.json"
        )
    )

    highlights_path = (
        base.with_suffix(
            ".highlights.json"
        )
    )

    transcript = _load(
        transcript_path
    )

    curated = _load(
        curated_path
    )

    analyst = _load(
        analyst_path
    )

    facts = _load(
        facts_path
    )

    highlights = _load(
        highlights_path
    )

    # ========================================================
    # 2. EXTRACT RAW / CLEANED SEGMENTS
    # ========================================================

    before = _segments(
        transcript
    )

    after = _segments(
        curated
    )

    normalized_segments = [
        {
            "segment_id": (
                segment["id"]
            ),
            **{
                key: value
                for key, value
                in segment.items()
                if key != "id"
            },
        }
        for segment in after
    ]

    # ========================================================
    # 3. LOAD HUMAN GROUND TRUTH
    # ========================================================

    (
        human_reference,
        labeled_count,
        total_gt_count,
    ) = _load_human_reference(
        project_root=project_root,
        stem=args.stem,
    )

    _validate_ground_truth(
        labeled_count=labeled_count,
        total_count=total_gt_count,
        stem=args.stem,
    )

    # ========================================================
    # 4. LOAD QUERY REWRITER
    # ========================================================

    query_rewriter_cases = (
        _load_query_rewriter_cases(
            project_root
        )
    )

    # ========================================================
    # 5. LOAD CHAT RAG
    # ========================================================

    chat_rag_cases = (
        _load_chat_rag_cases(
            project_root
        )
    )

    # ========================================================
    # 6. LOAD HIGHLIGHTER HUMAN LABELS
    # ========================================================

    highlighter_labels = (
        _load_highlighter_labels(
            project_root,
            args.stem,
        )
    )

    # ========================================================
    # 7. EVIDENCE TIER
    # ========================================================

    evidence_tier = (
        "human_gold"
        if human_reference
        else "model_prediction"
    )

    # ========================================================
    # 8. BUILD FULL TEXT
    # ========================================================

    text_raw = " ".join(
        str(
            item.get(
                "text_raw",
                "",
            )
        ).strip()
        for item in before
        if str(
            item.get(
                "text_raw",
                "",
            )
        ).strip()
    )

    text_cleaned = " ".join(
        str(
            item.get(
                "text_cleaned",
                item.get(
                    "text_raw",
                    "",
                ),
            )
        ).strip()
        for item in after
        if str(
            item.get(
                "text_cleaned",
                item.get(
                    "text_raw",
                    "",
                ),
            )
        ).strip()
    )

    # ========================================================
    # 9. HIGHLIGHT CASES + HUMAN LABEL
    # ========================================================

    raw_highlights = (
        highlights.get(
            "highlights",
            [],
        )
    )

    highlighter_cases: list[dict] = []

    for index, item in enumerate(
        raw_highlights
    ):
        case = {
            "start_ms": int(
                item["start_ms"]
            ),
            "end_ms": int(
                item["end_ms"]
            ),
        }

        if index in highlighter_labels:
            case[
                "human_semantically_complete"
            ] = highlighter_labels[
                index
            ]

        highlighter_cases.append(
            case
        )

    # ========================================================
    # 10. BUILD EVALUATION PAYLOAD
    # ========================================================

    payload = {
        "evidence_tier": (
            evidence_tier
        ),

        "dataset": {
            "stem": (
                args.stem
            ),

            "ground_truth_segment_count": (
                total_gt_count
            ),

            "ground_truth_labeled_count": (
                labeled_count
            ),

            "ground_truth_coverage": (
                labeled_count
                / total_gt_count
                if total_gt_count
                else 0.0
            ),

            "query_rewriter_case_count": (
                len(
                    query_rewriter_cases
                )
            ),

            "chat_rag_case_count": (
                len(
                    chat_rag_cases
                )
            ),

            "highlighter_case_count": (
                len(
                    highlighter_cases
                )
            ),

            "highlighter_human_label_count": (
                len(
                    highlighter_labels
                )
            ),
        },

        # ----------------------------------------------------
        # PHOWHISPER + CURATOR
        # ----------------------------------------------------
        "phowhisper_curator": {
            "audio_files": [
                (
                    "data/evaluation/stt/"
                    "audio/"
                    f"{args.stem}.mp3"
                )
            ],

            "human_reference": (
                human_reference
            ),

            "text_raw": (
                text_raw
            ),

            "text_cleaned": (
                text_cleaned
            ),

            "segments_before": [
                {
                    "segment_id": (
                        item["id"]
                    ),
                    "start_ms": (
                        item["start_ms"]
                    ),
                    "end_ms": (
                        item["end_ms"]
                    ),
                }
                for item in before
            ],

            "segments_after": (
                normalized_segments
            ),

            "ground_truth_labeled_segments": (
                labeled_count
            ),

            "ground_truth_total_segments": (
                total_gt_count
            ),
        },

        # ----------------------------------------------------
        # TRANSCRIPT
        # ----------------------------------------------------
        "segments": (
            normalized_segments
        ),

        # ----------------------------------------------------
        # ANALYST
        # ----------------------------------------------------
        "analyst_cases": (
            _evidence_cases(
                analyst.get(
                    "summary",
                    {},
                ).get(
                    "items",
                    [],
                )
            )
        ),

        # ----------------------------------------------------
        # CRITIC
        # ----------------------------------------------------
        "critic_cases": [],

        # ----------------------------------------------------
        # FACT EXTRACTOR
        # ----------------------------------------------------
        "fact_extractor_cases": (
            _evidence_cases(
                facts.get(
                    "facts",
                    [],
                )
            )
        ),

        # ----------------------------------------------------
        # FIELD MAPPER
        # benchmark riêng
        # ----------------------------------------------------
        "field_mapper_cases": [],

        # ----------------------------------------------------
        # TEMPLATE FIELD PARSER
        # benchmark riêng
        # ----------------------------------------------------
        "template_parser_cases": [],

        # ----------------------------------------------------
        # HIGHLIGHTER
        # ----------------------------------------------------
        "highlighter": {
            "source_duration_ms": (
                int(
                    curated.get(
                        "total_duration_sec",
                        0,
                    )
                )
                * 1000
            ),

            "cases": (
                highlighter_cases
            ),
        },

        # ----------------------------------------------------
        # QUERY REWRITER
        # ----------------------------------------------------
        "query_rewriter_cases": (
            query_rewriter_cases
        ),

        # ----------------------------------------------------
        # CHAT RAG
        # ----------------------------------------------------
        "rag_cases": (
            chat_rag_cases
        ),
    }

    # ========================================================
    # 11. WRITE OUTPUT
    # ========================================================

    args.output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    args.output.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # ========================================================
    # 12. TERMINAL SUMMARY
    # ========================================================

    print()
    print(
        "[OK] Strategy case generated:"
    )

    print(
        args.output
    )

    print()

    print(
        "[INFO] evidence_tier:",
        evidence_tier,
    )

    print(
        "[INFO] QueryRewriter cases:",
        len(
            query_rewriter_cases
        ),
    )

    print(
        "[INFO] ChatRAG cases:",
        len(
            chat_rag_cases
        ),
    )

    print(
        "[INFO] Highlighter cases:",
        len(
            highlighter_cases
        ),
    )

    print(
        "[INFO] Highlighter human labels:",
        len(
            highlighter_labels
        ),
    )

    if human_reference:
        print(
            "[INFO] Human reference characters:",
            len(
                human_reference
            ),
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(
        main()
    )