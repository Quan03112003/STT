"""Canonical, line-delimited Golden contract for the VinaVoice Fact RAG benchmark.

The production request shape is kept under ``request``.  Human/evaluation-only data lives
under ``gold`` and ``evaluation`` so benchmark annotations can never be confused with API
input.  Candidate rows intentionally allow ``None`` for fields that require human review;
``human_gold`` rows are strict and cannot be promoted accidentally.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RAG_GOLDEN_SCHEMA_VERSION = "rag_golden_v1"


class RagGoldenError(ValueError):
    """Invalid or unreadable RAG Golden input."""


class _FrozenContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RagAuth(_FrozenContract):
    user_id: uuid.UUID | None


class RagHistoryTurn(_FrozenContract):
    role: Literal["user", "ai"]
    content: str = Field(min_length=1, max_length=4000)


class RagRequest(_FrozenContract):
    message: str = Field(min_length=1, max_length=5000)
    history: list[RagHistoryTurn]
    conversation_id: uuid.UUID | None
    job_id: uuid.UUID | None
    meeting_id: uuid.UUID | None

    @model_validator(mode="after")
    def validate_scope_xor(self) -> RagRequest:
        active = sum(
            value is not None
            for value in (self.conversation_id, self.job_id, self.meeting_id)
        )
        if active > 1:
            raise ValueError(
                "at most one of request.conversation_id, request.job_id, "
                "request.meeting_id may be set"
            )
        return self


class RagGoldenFact(_FrozenContract):
    """Snapshot of production ``facts``. Candidate rows may initially contain only ``id``."""

    id: uuid.UUID
    type: Literal["decision", "commitment", "open_question", "risk", "info"] | None = None
    content: str | None = None
    owner_user_id: uuid.UUID | None = None
    due_date: date | None = None
    confidence: float | None = None
    needs_review: bool | None = None
    source_type: Literal["audio_job", "message", "meeting"] | None = None
    source_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None


class RagGoldenEvidence(_FrozenContract):
    """Stable transcript/message evidence, traceable to the original source record."""

    source_type: Literal["transcript_segment", "message"]
    source_id: uuid.UUID
    quote: str | None = None
    text_raw: str | None = None
    text_cleaned: str | None = None
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    supports_fact_ids: list[uuid.UUID]

    @model_validator(mode="after")
    def validate_timestamps(self) -> RagGoldenEvidence:
        if self.start_ms is not None and self.end_ms is not None and self.end_ms < self.start_ms:
            raise ValueError("evidence.end_ms must be greater than or equal to start_ms")
        return self


class RagExpectedCitation(_FrozenContract):
    claim_key: str = Field(min_length=1)
    claim: str = Field(min_length=1)
    fact_ids: list[uuid.UUID]
    evidence_source_ids: list[uuid.UUID]


class RagAclExpectation(_FrozenContract):
    allowed_source_ids: list[uuid.UUID]
    forbidden_source_ids: list[uuid.UUID]


class RagGold(_FrozenContract):
    answerable: bool | None
    facts: list[RagGoldenFact]
    evidence: list[RagGoldenEvidence]
    expected_citations: list[RagExpectedCitation]
    acl_expectation: RagAclExpectation


class RagEvaluation(_FrozenContract):
    question_type: str | None
    is_followup: bool
    is_cross_segment: bool | None
    difficulty: Literal["easy", "medium", "hard"] | None
    split: Literal["train", "validation", "test"] | None
    human_reviewed: bool
    needs_rewrite: bool | None = None


class RagGoldenCase(_FrozenContract):
    schema_version: Literal["rag_golden_v1"]
    case_id: str = Field(min_length=1)
    evidence_tier: Literal["candidate", "human_gold"]
    auth: RagAuth
    request: RagRequest
    reference_answer: str | None
    gold: RagGold
    evaluation: RagEvaluation
    pending_annotation: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def prevent_false_human_gold(self) -> RagGoldenCase:
        if self.evidence_tier == "candidate":
            if self.evaluation.human_reviewed:
                raise ValueError("candidate rows cannot set evaluation.human_reviewed=true")
            return self

        missing: list[str] = []
        if self.auth.user_id is None:
            missing.append("auth.user_id")
        if not (self.reference_answer or "").strip():
            missing.append("reference_answer")
        if self.gold.answerable is None:
            missing.append("gold.answerable")
        if not self.evaluation.human_reviewed:
            missing.append("evaluation.human_reviewed")
        if not (self.evaluation.question_type or "").strip():
            missing.append("evaluation.question_type")
        if self.evaluation.is_cross_segment is None:
            missing.append("evaluation.is_cross_segment")
        if self.evaluation.difficulty is None:
            missing.append("evaluation.difficulty")
        if self.evaluation.split is None:
            missing.append("evaluation.split")
        if self.pending_annotation:
            missing.append("pending_annotation")
        if self.gold.answerable:
            if not self.gold.evidence:
                missing.append("gold.evidence")
            if not self.gold.expected_citations:
                missing.append("gold.expected_citations")
        if missing:
            raise ValueError("human_gold row is incomplete: " + ", ".join(missing))
        return self

    @property
    def gold_fact_ids(self) -> list[uuid.UUID]:
        return [fact.id for fact in self.gold.facts]


def load_rag_golden_jsonl(path: Path, *, require_human_gold: bool = True) -> list[RagGoldenCase]:
    """Load one canonical QA case per non-empty JSONL line with line-aware errors."""

    if not path.exists():
        raise RagGoldenError(f"RAG Golden file not found: {path}")
    cases: list[RagGoldenCase] = []
    seen: set[str] = set()
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
            case = RagGoldenCase.model_validate(payload)
        except Exception as exc:
            raise RagGoldenError(f"{path}:{line_number}: {exc}") from exc
        if require_human_gold and case.evidence_tier != "human_gold":
            raise RagGoldenError(
                f"{path}:{line_number}: evidence_tier must be human_gold for benchmark execution"
            )
        if case.case_id in seen:
            raise RagGoldenError(f"{path}:{line_number}: duplicate case_id={case.case_id}")
        seen.add(case.case_id)
        cases.append(case)
    if not cases:
        raise RagGoldenError(f"RAG Golden file is empty: {path}")
    return cases


def load_legacy_retrieval_cases(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read the frozen 61-case JSONL and the old wrapper format.

    The committed legacy JSONL predates per-row ``evidence_tier``. Its human-labelled status
    is frozen by the adjacent Golden V2 manifest. This compatibility loader validates the
    fields actually needed by the old retrieval runner without pretending the rows satisfy
    the richer ``rag_golden_v1`` contract.
    """

    if not path.exists():
        raise RagGoldenError(f"Golden Retrieval file not found: {path}")
    text = path.read_text(encoding="utf-8")
    defaults: dict[str, Any] = {}
    if path.suffix.casefold() == ".jsonl":
        rows: list[dict[str, Any]] = []
        for line_number, raw in enumerate(text.splitlines(), start=1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RagGoldenError(f"{path}:{line_number}: {exc}") from exc
            rows.append(row)
    else:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RagGoldenError(f"{path}: {exc}") from exc
        if str(payload.get("evidence_tier", "")).strip() != "human_gold":
            raise RagGoldenError("legacy JSON wrapper requires evidence_tier=human_gold")
        rows = list(payload.get("cases") or [])
        defaults = dict(payload.get("defaults") or {})

    if not rows:
        raise RagGoldenError(f"Golden Retrieval file is empty: {path}")
    seen: set[str] = set()
    for index, row in enumerate(rows, start=1):
        case_id = str(row.get("case_id") or "").strip()
        if not case_id or not str(row.get("original_query") or "").strip():
            raise RagGoldenError(f"{path}: row {index} is missing case_id/original_query")
        if not row.get("gold_relevant_ids"):
            raise RagGoldenError(f"{path}: row {index} has empty gold_relevant_ids")
        if case_id in seen:
            raise RagGoldenError(f"{path}: duplicate case_id={case_id}")
        seen.add(case_id)
    return rows, defaults
