"""Benchmark-only orchestration for the production Fact RAG components.

This module does not install hooks or change API behavior. It composes the same production
components while recording the intermediate state required for reproducible evaluation.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import subprocess
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.agents.formatting import ms_to_mmss
from src.agents.nodes.query_rewriter import rewrite_query_compare
from src.agents.nodes.rag_answer import generate_rag_answer
from src.config import get_settings
from src.db.models import Fact
from src.evaluation.metrics import retrieval_metrics
from src.evaluation.rag_citations import parse_stable_citations, stable_citation_metrics
from src.evaluation.rag_golden import RagGoldenCase
from src.evaluation.ragas_gemini import (
    RESUMABLE_EXTERNAL_QUOTA_BLOCKER,
    GeminiKeyPool,
    MetricCheckpointCallback,
    SafeEventCallback,
    judge_rag_case_safe,
)
from src.security.prompt_guard import sanitize_llm_output
from src.services import chat_service
from src.services.memory_profile import ghep_khoi_ho_so, lay_ho_so
from src.services.memory_rerank import LAY_TRUOC_RERANK, RERANK_MODEL, rerank_facts
from src.services.memory_router import (
    can_lay_episodic,
    ghep_khoi_episodic,
    lay_cua_so_segment,
    lay_tom_tat_episodic,
    phan_loai_ngu_canh,
)
from src.services.retrieval import FINAL_K, RetrievedFact

FAILURE_LABELS = (
    "retrieval_miss",
    "correct_context_wrong_answer",
    "hallucination",
    "incomplete_answer",
    "wrong_citation",
    "missing_citation",
    "query_rewriter_degradation",
    "scope_acl_failure",
    "followup_context_failure",
    "false_answer_on_negative",
    "reranker_degradation",
    "dense_unavailable",
)


@dataclass(frozen=True)
class BenchmarkVariant:
    name: str
    use_rewriter: bool
    use_reranker: bool
    alias_of: str | None = None


VARIANTS: dict[str, BenchmarkVariant] = {
    # A/B isolate QueryRewriter while keeping the rest of current production behavior.
    "no_rewrite": BenchmarkVariant("no_rewrite", False, True),
    "production_rewriter": BenchmarkVariant("production_rewriter", True, True),
    # C/D isolate the current reranker. D is intentionally the explicit name of B's same
    # control cell; the manifest records alias_of rather than pretending it is another run.
    "hybrid_rrf_no_reranker": BenchmarkVariant(
        "hybrid_rrf_no_reranker", True, False
    ),
    "hybrid_rrf_current_reranker": BenchmarkVariant(
        "hybrid_rrf_current_reranker", True, True, alias_of="production_rewriter"
    ),
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def current_git_commit(project_root: Path) -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=project_root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def corpus_checksum(db: Session, cases: Sequence[RagGoldenCase]) -> str:
    """Hash the production Fact rows referenced by Golden, independent of row order."""

    ids = sorted({fact_id for case in cases for fact_id in case.gold_fact_ids}, key=str)
    facts = list(db.scalars(select(Fact).where(Fact.id.in_(ids))).all()) if ids else []
    rows = [
        {
            "id": str(fact.id),
            "type": fact.type.value if hasattr(fact.type, "value") else str(fact.type),
            "content": fact.content,
            "owner_user_id": str(fact.owner_user_id) if fact.owner_user_id else None,
            "due_date": fact.due_date.isoformat() if fact.due_date else None,
            "source_type": fact.source_type,
            "source_id": str(fact.source_id),
            "conversation_id": str(fact.conversation_id) if fact.conversation_id else None,
            "needs_review": fact.needs_review,
        }
        for fact in sorted(facts, key=lambda value: str(value.id))
    ]
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def append_result(path: Path, record: dict[str, Any]) -> None:
    """Append and fsync one isolated result so interruption loses at most the active case."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def load_completed_keys(path: Path) -> set[tuple[str, str]]:
    """Only fully successful rows are checkpoints; partial judge rows remain resumable."""

    if not path.exists():
        return set()
    completed: set[tuple[str, str]] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        ragas_status = row.get("metrics", {}).get("ragas", {}).get("status")
        if row.get("status") == "ok" and ragas_status in (None, "ok", "skipped"):
            completed.add((str(row.get("case_id")), str(row.get("variant"))))
    return completed


def load_latest_results(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Load the last durable record for each case/variant pair."""

    latest: dict[tuple[str, str], dict[str, Any]] = {}
    if not path.exists():
        return latest
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        latest[(str(row.get("case_id")), str(row.get("variant")))] = row
    return latest


def load_metric_checkpoints(
    path: Path, *, run_id: str
) -> dict[tuple[str, str], dict[str, float]]:
    """Load successful per-metric checkpoints belonging to the frozen run only."""

    completed: dict[tuple[str, str], dict[str, float]] = {}
    if not path.exists():
        return completed
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if row.get("run_id") != run_id or row.get("status") != "success":
            continue
        metric = str(row.get("metric") or "")
        value = row.get("value")
        if not metric or not isinstance(value, int | float) or isinstance(value, bool):
            continue
        key = (str(row.get("case_id")), str(row.get("variant")))
        completed.setdefault(key, {})[metric] = float(value)
    return completed


async def run_case_with_retry(
    executor: RagBenchmarkExecutor,
    case: RagGoldenCase,
    variant: BenchmarkVariant,
    *,
    max_attempts: int = 1,
    base_delay_seconds: float = 1.0,
    sleep=asyncio.sleep,
    completed_ragas_metrics: dict[str, float] | None = None,
    quota_calls_paused: bool = False,
    ragas_checkpoint: MetricCheckpointCallback | None = None,
) -> tuple[dict[str, Any], int]:
    """Retry hook for transient case failures; final failure remains isolated by the CLI."""

    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await executor.run_case(
                case,
                variant,
                completed_ragas_metrics=completed_ragas_metrics,
                quota_calls_paused=quota_calls_paused,
                ragas_checkpoint=ragas_checkpoint,
            ), attempt
        except Exception as exc:
            last_error = exc
            if attempt < max_attempts:
                await sleep(base_delay_seconds * (2 ** (attempt - 1)))
    assert last_error is not None
    raise last_error


def classify_failures(
    *,
    case: RagGoldenCase,
    selected_fact_ids: Sequence[str],
    selected_source_ids: Sequence[str],
    pre_rerank_ids: Sequence[str],
    post_rerank_ids: Sequence[str],
    dense_available: bool | None,
    answer: str,
    citation_metrics: dict[str, Any],
    answer_correct: bool | None = None,
) -> list[str]:
    labels: list[str] = []
    gold = {str(value) for value in case.gold_fact_ids}
    selected = set(selected_fact_ids)
    retrieval_hit = bool(gold & selected) if gold else case.gold.answerable is False
    if case.gold.answerable and not retrieval_hit:
        labels.append("retrieval_miss")
        if case.evaluation.is_followup:
            labels.append("followup_context_failure")
    if case.gold.answerable and retrieval_hit and answer_correct is False:
        labels.append("correct_context_wrong_answer")
    if citation_metrics.get("citation_precision", 1.0) < 1.0:
        labels.append("wrong_citation")
    if case.gold.answerable and citation_metrics.get("citation_coverage", 1.0) < 1.0:
        labels.append("missing_citation")
    if citation_metrics.get("unsupported_claim_rate") not in (None, 0, 0.0):
        labels.append("hallucination")
    if case.gold.answerable is False and answer_correct is False:
        labels.append("false_answer_on_negative")
    allowed = {str(value) for value in case.gold.acl_expectation.allowed_source_ids}
    forbidden = {str(value) for value in case.gold.acl_expectation.forbidden_source_ids}
    selected_sources = set(selected_source_ids)
    if selected_sources & forbidden or (allowed and selected_sources - allowed):
        labels.append("scope_acl_failure")
    pre_rank = next((i for i, value in enumerate(pre_rerank_ids, 1) if value in gold), None)
    post_rank = next((i for i, value in enumerate(post_rerank_ids, 1) if value in gold), None)
    if pre_rank is not None and (post_rank is None or post_rank > pre_rank):
        labels.append("reranker_degradation")
    if dense_available is False:
        labels.append("dense_unavailable")
    return [label for label in FAILURE_LABELS if label in labels]


def _history_text(case: RagGoldenCase) -> str:
    return "\n".join(f"{turn.role}: {turn.content.strip()}" for turn in case.request.history)


def _fact_snapshot(hit: RetrievedFact) -> dict[str, Any]:
    return {
        "id": str(hit.id),
        "type": hit.type,
        "content": hit.content,
        "score": hit.score,
        "confidence": hit.confidence,
        "source_type": hit.source_type,
        "source_id": str(hit.source_id),
        "conversation_id": str(hit.conversation_id) if hit.conversation_id else None,
        "owner_user_id": str(hit.owner_user_id) if hit.owner_user_id else None,
        "due_date": hit.due_date.isoformat() if hit.due_date else None,
    }


class RagBenchmarkExecutor:
    """Sequential executor; diagnostic embedding interception is safe only in this CLI."""

    def __init__(
        self,
        db: Session,
        *,
        enable_ragas: bool = False,
        gemini_key_pool: GeminiKeyPool | None = None,
        ragas_event_callback: SafeEventCallback | None = None,
    ) -> None:
        self.db = db
        self.enable_ragas = enable_ragas
        self.gemini_key_pool = gemini_key_pool
        self.ragas_event_callback = ragas_event_callback

    def _validate_scope(self, case: RagGoldenCase) -> str:
        user_id = case.auth.user_id
        if user_id is None:
            raise ValueError("auth.user_id is required")
        request = case.request
        if request.meeting_id is not None:
            return chat_service._noi_dung_cuoc_hop(self.db, user_id, request.meeting_id)
        if request.job_id is not None:
            chat_service.lay_audio_job_trong_hoi_thoai(self.db, user_id, request.job_id)
            return chat_service._noi_dung_voice_theo_job(self.db, request.job_id)
        if request.conversation_id is not None:
            chat_service._get_conversation_for_user(self.db, user_id, request.conversation_id)
            return chat_service._noi_dung_hoi_thoai(self.db, request.conversation_id)
        return ""

    def _retrieve(
        self, case: RagGoldenCase, query: str
    ) -> tuple[list[RetrievedFact], bool | None, str]:
        if case.request.meeting_id is not None:
            return [], False, "meeting_scope_bypasses_fact_retrieval"
        if case.request.job_id is not None:
            hits = chat_service.retrieve_facts(
                self.db,
                case.auth.user_id,
                query,
                job_id=case.request.job_id,
                limit=LAY_TRUOC_RERANK,
            )
            return hits, False, "job_scope_bypasses_hybrid_retrieval"

        # retrieve_facts does not expose whether query embedding succeeded. Intercept its
        # module-level dependency for this sequential benchmark call and restore it always.
        from src.services import retrieval as retrieval_module

        original_embed = retrieval_module.embed_query
        observed: dict[str, bool] = {}

        def observed_embed(text: str):
            vector = original_embed(text)
            observed["dense_available"] = vector is not None
            return vector

        retrieval_module.embed_query = observed_embed
        try:
            hits = retrieval_module.retrieve_facts(
                self.db,
                case.auth.user_id,
                query,
                conversation_id=case.request.conversation_id,
                limit=LAY_TRUOC_RERANK,
            )
        finally:
            retrieval_module.embed_query = original_embed
        return hits, observed.get("dense_available"), "production_embed_query_observed"

    def _memory_context(self, case: RagGoldenCase, query: str, base_context: str) -> str:
        if case.request.meeting_id is not None:
            return base_context
        kind = phan_loai_ngu_canh(
            query,
            job_id=case.request.job_id,
            conversation_id=case.request.conversation_id if case.request.job_id is None else None,
        )
        context = base_context
        if can_lay_episodic(kind):
            episodic = ghep_khoi_episodic(
                lay_tom_tat_episodic(self.db, case.auth.user_id, job_id=case.request.job_id),
                lay_cua_so_segment(
                    self.db,
                    case.auth.user_id,
                    job_id=case.request.job_id,
                    query=query,
                ),
            )
            if episodic:
                context = f"{context}\n\n{episodic}" if context else episodic
        profile = ghep_khoi_ho_so(lay_ho_so(self.db, case.auth.user_id))
        if profile:
            context = f"{context}\n\n{profile}" if context else profile
        return context

    async def resume_judge(
        self,
        case: RagGoldenCase,
        record: dict[str, Any],
        *,
        quota_calls_paused: bool = False,
        completed_ragas_metrics: dict[str, float] | None = None,
        ragas_checkpoint: MetricCheckpointCallback | None = None,
    ) -> dict[str, Any]:
        """Resume only incomplete judge metrics from a durable generated-answer record."""

        resumed = copy.deepcopy(record)
        previous_ragas = resumed.get("metrics", {}).get("ragas", {})
        completed_metrics = dict(previous_ragas.get("metrics") or {})
        completed_metrics.update(completed_ragas_metrics or {})
        selected_context = resumed.get("selected_context", {})
        contexts = [
            str(fact.get("content") or "")
            for fact in selected_context.get("facts", [])
            if str(fact.get("content") or "").strip()
        ]
        conversation_context = str(selected_context.get("conversation_context") or "").strip()
        if conversation_context:
            contexts.append(conversation_context)
        ragas = await judge_rag_case_safe(
            question=case.request.message,
            answer=str(resumed.get("generated_answer") or ""),
            contexts=contexts,
            reference=case.reference_answer or "",
            enabled=self.enable_ragas,
            completed_metrics=completed_metrics,
            quota_calls_paused=quota_calls_paused,
            key_pool=self.gemini_key_pool,
            event_callback=self.ragas_event_callback,
            checkpoint_callback=ragas_checkpoint,
            case_id=case.case_id,
            variant=str(resumed.get("variant") or ""),
        )
        resumed.setdefault("metrics", {})["ragas"] = ragas
        resumed.setdefault("latency_ms", {})["judge"] = ragas.get("latency_ms", 0.0)
        resumed.setdefault("token_usage", {})["judge"] = ragas.get("token_usage")
        resumed.setdefault("estimated_cost_usd", {})["judge"] = ragas.get("estimated_cost_usd")
        resumed["status"] = {
            RESUMABLE_EXTERNAL_QUOTA_BLOCKER: "resumable_external_quota_blocker",
            "error": "judge_error",
        }.get(ragas.get("status"), "ok")
        resumed["judge_resume_count"] = int(resumed.get("judge_resume_count", 0)) + 1
        return resumed

    async def run_case(
        self,
        case: RagGoldenCase,
        variant: BenchmarkVariant,
        *,
        completed_ragas_metrics: dict[str, float] | None = None,
        quota_calls_paused: bool = False,
        ragas_checkpoint: MetricCheckpointCallback | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        scope_started = time.perf_counter()
        base_context = self._validate_scope(case)
        scope_ms = (time.perf_counter() - scope_started) * 1000.0

        history = _history_text(case)
        rewrite_started = time.perf_counter()
        rewrite_records: list[dict[str, Any]] = []
        if variant.use_rewriter:
            query, rewrite_variants = await rewrite_query_compare(case.request.message, history)
            rewrite_records = [asdict(value) for value in rewrite_variants]
        else:
            query = case.request.message
        rewrite_ms = (time.perf_counter() - rewrite_started) * 1000.0

        retrieval_started = time.perf_counter()
        candidates, dense_available, dense_reason = self._retrieve(case, query)
        retrieval_ms = (time.perf_counter() - retrieval_started) * 1000.0
        pre_ids = [str(hit.id) for hit in candidates]

        rerank_started = time.perf_counter()
        if variant.use_reranker:
            selected, reranker_backend = rerank_facts(query, candidates, top_k=FINAL_K)
        else:
            selected, reranker_backend = list(candidates[:FINAL_K]), "disabled"
        rerank_ms = (time.perf_counter() - rerank_started) * 1000.0
        post_ids = [str(hit.id) for hit in selected]

        context = self._memory_context(case, query, base_context)
        citation_rows = chat_service._lay_citation_theo_fact(
            self.db, [hit.id for hit in selected]
        )
        evidence_snapshot = [
            {"fact_id": str(fact_id), **citation.model_dump(mode="json")}
            for fact_id, citations in citation_rows.items()
            for citation in citations
        ]
        audio_marks = chat_service._moc_audio_theo_fact(
            self.db, [hit.id for hit in selected]
        )
        fact_lines: list[str] = []
        for index, hit in enumerate(selected, start=1):
            start_ms, _ = audio_marks.get(hit.id, (None, None))
            mark = f" @{ms_to_mmss(start_ms)}" if start_ms is not None else ""
            fact_lines.append(f"[F{index}] ({hit.type}) {hit.content}{mark}")

        generation_started = time.perf_counter()
        if not selected and not context:
            answer = (
                chat_service.KHONG_CO_FACT_FILE
                if case.request.job_id is not None
                else chat_service.KHONG_CO_FACT
            )
        else:
            answer = sanitize_llm_output(
                await generate_rag_answer(
                    query,
                    "\n".join(fact_lines),
                    chi_mot_file=(
                        case.request.job_id is not None
                        or case.request.meeting_id is not None
                    ),
                    conversation_context=context,
                    chi_mot_hoi_thoai=(
                        case.request.conversation_id is not None
                        and case.request.job_id is None
                    ),
                )
            )
        generation_ms = (time.perf_counter() - generation_started) * 1000.0

        parsed = parse_stable_citations(answer, selected)
        expected_fact_ids = {
            str(value)
            for expected in case.gold.expected_citations
            for value in expected.fact_ids
        }
        expected_source_ids = {
            str(value)
            for expected in case.gold.expected_citations
            for value in expected.evidence_source_ids
        }
        citation_scores = stable_citation_metrics(
            answer=answer,
            parsed_citations=parsed,
            expected_fact_ids=expected_fact_ids,
            expected_evidence_source_ids=(expected_source_ids if not expected_fact_ids else ()),
        )
        retrieval_scores = retrieval_metrics(case.gold_fact_ids, post_ids)

        contexts = [hit.content for hit in selected]
        if context:
            contexts.append(context)
        ragas = await judge_rag_case_safe(
            question=case.request.message,
            answer=answer,
            contexts=contexts,
            reference=case.reference_answer or "",
            enabled=self.enable_ragas,
            completed_metrics=completed_ragas_metrics,
            quota_calls_paused=quota_calls_paused,
            key_pool=self.gemini_key_pool,
            event_callback=self.ragas_event_callback,
            checkpoint_callback=ragas_checkpoint,
            case_id=case.case_id,
            variant=variant.name,
        )
        answer_correct = None
        if ragas.get("status") == "ok":
            accuracy = ragas.get("metrics", {}).get("ragas_answer_accuracy")
            answer_correct = bool(accuracy is not None and float(accuracy) >= 0.5)

        source_ids = [str(hit.source_id) for hit in selected]
        failures = classify_failures(
            case=case,
            selected_fact_ids=post_ids,
            selected_source_ids=source_ids,
            pre_rerank_ids=pre_ids,
            post_rerank_ids=post_ids,
            dense_available=(
                dense_available
                if dense_reason == "production_embed_query_observed"
                else None
            ),
            answer=answer,
            citation_metrics=citation_scores,
            answer_correct=answer_correct,
        )
        settings = get_settings()
        return {
            "status": {
                RESUMABLE_EXTERNAL_QUOTA_BLOCKER: "resumable_external_quota_blocker",
                "error": "judge_error",
            }.get(ragas.get("status"), "ok"),
            "case_id": case.case_id,
            "variant": variant.name,
            "variant_alias_of": variant.alias_of,
            "scope": {
                "user_id": str(case.auth.user_id),
                "conversation_id": str(case.request.conversation_id) if case.request.conversation_id else None,
                "job_id": str(case.request.job_id) if case.request.job_id else None,
                "meeting_id": str(case.request.meeting_id) if case.request.meeting_id else None,
            },
            "original_query": case.request.message,
            "rewritten_query": query,
            "rewrite_backend": settings.query_rewriter_backend if variant.use_rewriter else "disabled",
            "rewrite_variants": rewrite_records,
            "rewrite_error": next((row["error"] for row in rewrite_records if row.get("error")), None),
            "rewrite_fallback": next(
                (
                    row["backend"]
                    for row in rewrite_records
                    if row.get("used") and row.get("backend") != settings.query_rewriter_backend
                ),
                None,
            ),
            "embedding_backend": settings.embedding_backend,
            "embedding_model": "AITeamVN/Vietnamese_Embedding",
            "dense_available": dense_available,
            "dense_availability_reason": dense_reason,
            "keyword_retriever": "postgresql_full_text_ts_rank",
            "retrieval_candidates": [_fact_snapshot(hit) for hit in candidates],
            "retrieval_candidate_ids": pre_ids,
            "pre_rerank_order": pre_ids,
            "post_rerank_order": post_ids,
            "reranker_backend": reranker_backend,
            "reranker_model": RERANK_MODEL if variant.use_reranker else None,
            "selected_context": {
                "facts": [_fact_snapshot(hit) for hit in selected],
                "evidence": evidence_snapshot,
                "conversation_context": context,
            },
            "answer_provider": settings.llm_provider,
            "answer_model": settings.model_name,
            "generated_answer": answer,
            "parsed_citations": [value.to_dict() for value in parsed],
            "stable_cited_fact_ids": [
                value.stable_fact_id for value in parsed if value.stable_fact_id
            ],
            "metrics": {
                "retrieval": retrieval_scores,
                "citation": citation_scores,
                "ragas": ragas,
            },
            "failure_labels": failures,
            "latency_ms": {
                "scope_acl": scope_ms,
                "rewrite": rewrite_ms,
                "retrieval": retrieval_ms,
                "rerank": rerank_ms,
                "generation": generation_ms,
                "judge": ragas.get("latency_ms", 0.0),
                "total": (time.perf_counter() - started) * 1000.0,
            },
            "token_usage": {"answer": None, "judge": ragas.get("token_usage")},
            "estimated_cost_usd": {"answer": None, "judge": ragas.get("estimated_cost_usd")},
        }


def aggregate_result_file(path: Path) -> dict[str, Any]:
    rows = [
        json.loads(raw)
        for raw in path.read_text(encoding="utf-8").splitlines()
        if raw.strip()
    ] if path.exists() else []
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        latest[(str(row.get("case_id")), str(row.get("variant")))] = row
    final_rows = list(latest.values())
    by_variant: dict[str, dict[str, Any]] = {}
    for variant in sorted({str(row.get("variant")) for row in final_rows}):
        subset = [row for row in final_rows if row.get("variant") == variant]
        ok = [row for row in subset if row.get("status") == "ok"]
        quota_blocked = [
            row
            for row in subset
            if row.get("metrics", {}).get("ragas", {}).get("status")
            == RESUMABLE_EXTERNAL_QUOTA_BLOCKER
        ]
        by_variant[variant] = {
            "case_count": len(subset),
            "ok_count": len(ok),
            "error_count": len(subset) - len(ok),
            "resumable_external_quota_blocker_count": len(quota_blocked),
            "failure_label_counts": {
                label: sum(label in row.get("failure_labels", []) for row in ok)
                for label in FAILURE_LABELS
            },
        }
    by_key = {
        (str(row.get("case_id")), str(row.get("variant"))): row for row in final_rows
    }
    rewrite_degradation: list[str] = []
    case_ids = sorted({key[0] for key in by_key})
    for case_id in case_ids:
        baseline = by_key.get((case_id, "no_rewrite"))
        treatment = by_key.get((case_id, "production_rewriter"))
        if not baseline or not treatment:
            continue
        baseline_rank = baseline.get("metrics", {}).get("retrieval", {}).get("first_relevant_rank")
        treatment_rank = treatment.get("metrics", {}).get("retrieval", {}).get("first_relevant_rank")
        if baseline_rank and (not treatment_rank or treatment_rank > baseline_rank):
            rewrite_degradation.append(case_id)
    return {
        "row_count": len(rows),
        "latest_result_count": len(final_rows),
        "variants": by_variant,
        "paired_failures": {
            "query_rewriter_degradation": rewrite_degradation,
            "query_rewriter_degradation_count": len(rewrite_degradation),
        },
    }
