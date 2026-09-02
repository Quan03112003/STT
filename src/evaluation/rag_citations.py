"""Stable citation parsing and scoring for RAG benchmark output.

Displayed labels such as ``[F1]`` are request-local ordinals.  Every parsed citation is
therefore resolved through the retrieved order before any score is computed.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

_CITATION_RE = re.compile(r"\[([FM])(\d+)\]")


@dataclass(frozen=True)
class StableCitation:
    displayed_ordinal: str
    kind: str
    position: int
    stable_fact_id: str | None
    stable_source_id: str | None
    resolution_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _stable_id(item: Any) -> str:
    value = getattr(item, "id", item)
    if isinstance(item, dict):
        value = item.get("id")
    return str(value)


def parse_stable_citations(
    answer: str,
    retrieved_facts: Sequence[Any],
    *,
    message_source_ids: Sequence[str | uuid.UUID] = (),
) -> list[StableCitation]:
    """Map every ``[F#]``/``[M#]`` occurrence to a stable database UUID when possible."""

    out: list[StableCitation] = []
    for match in _CITATION_RE.finditer(answer or ""):
        kind, raw_position = match.groups()
        position = int(raw_position)
        ordinal = match.group(0)
        if position < 1:
            out.append(StableCitation(ordinal, kind, position, None, None, "position_out_of_range"))
            continue
        if kind == "F":
            if position > len(retrieved_facts):
                out.append(StableCitation(ordinal, kind, position, None, None, "position_out_of_range"))
            else:
                out.append(
                    StableCitation(
                        ordinal,
                        kind,
                        position,
                        _stable_id(retrieved_facts[position - 1]),
                        None,
                    )
                )
            continue
        if position > len(message_source_ids):
            out.append(StableCitation(ordinal, kind, position, None, None, "source_not_exposed"))
        else:
            out.append(
                StableCitation(
                    ordinal,
                    kind,
                    position,
                    None,
                    str(message_source_ids[position - 1]),
                )
            )
    return out


def stable_citation_metrics(
    *,
    answer: str,
    parsed_citations: Sequence[StableCitation],
    expected_fact_ids: Iterable[str | uuid.UUID],
    expected_evidence_source_ids: Iterable[str | uuid.UUID] = (),
    claim_support_labels: Sequence[bool] | None = None,
) -> dict[str, Any]:
    """Deterministic citation metrics over stable IDs.

    ``unsupported_claim_rate`` is deliberately ``None`` without explicit human/judge claim
    support labels. Citation validity is not a semantic entailment judgement.
    """

    expected_facts = {str(value) for value in expected_fact_ids}
    expected_sources = {str(value) for value in expected_evidence_source_ids}
    cited_stable = [
        citation.stable_fact_id or citation.stable_source_id
        for citation in parsed_citations
        if citation.stable_fact_id or citation.stable_source_id
    ]
    allowed_targets = expected_facts | expected_sources
    # Fact and evidence IDs describe alternative citation layers for the same claims. The
    # current answer contract emits F ordinals when facts exist, so requiring both layers
    # would cap recall below 1.0 even for a perfect answer.
    recall_targets = expected_facts or expected_sources
    valid_count = sum(value in allowed_targets for value in cited_stable)
    total_citations = len(parsed_citations)
    cited_expected = {value for value in cited_stable if value in recall_targets}

    statements = [
        item.strip()
        for item in re.split(r"(?<=[.!?])\s+|\n+", answer or "")
        if item.strip()
    ]
    cited_statement_count = sum(bool(_CITATION_RE.search(statement)) for statement in statements)
    unsupported = None
    if claim_support_labels is not None:
        unsupported = (
            sum(not supported for supported in claim_support_labels) / len(claim_support_labels)
            if claim_support_labels
            else 0.0
        )

    return {
        "citation_precision": valid_count / total_citations if total_citations else 0.0,
        "citation_recall": (
            len(cited_expected) / len(recall_targets) if recall_targets else None
        ),
        "citation_coverage": (
            cited_statement_count / len(statements) if statements else 0.0
        ),
        "unsupported_claim_rate": unsupported,
        "citation_count": total_citations,
        "resolved_citation_count": len(cited_stable),
        "expected_citation_target_count": len(recall_targets),
    }
